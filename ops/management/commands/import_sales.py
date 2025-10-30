# ops/management/commands/import_sales.py
import csv
from decimal import Decimal, InvalidOperation
from typing import Optional, Dict, Any, List, Iterable
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.apps import apps
from django.db.models import Q

# ------------------------------- Helpers ------------------------------------


def vendor_truncate(table: str):
    vendor = connection.vendor
    sqls: List[str] = []
    if vendor == "postgresql":
        sqls = [f'TRUNCATE TABLE "{table}" RESTART IDENTITY CASCADE;']
    elif vendor == "mysql":
        sqls = [f"TRUNCATE TABLE `{table}`;"]
    elif vendor == "sqlite":
        sqls = [
            f'DELETE FROM "{table}";',
            f"DELETE FROM sqlite_sequence WHERE name='{table}';",
        ]
    else:
        sqls = [f'DELETE FROM "{table}";']
    with connection.cursor() as cur:
        for sql in sqls:
            cur.execute(sql)


def ensure_autocommit(on: bool = True):
    transaction.set_autocommit(on)
    if connection.vendor == "mysql":
        with connection.cursor() as cur:
            cur.execute("SET autocommit = %s;", [1 if on else 0])


def norm(s: Optional[str]) -> str:
    return (s or "").strip()


def to_int(s: Optional[str], default: int = 0) -> int:
    try:
        return int((s or "").strip())
    except Exception:
        return default


def to_decimal(s: Optional[str]) -> Optional[Decimal]:
    """
    Accepts '1,234.50', '1234.50', '1 234,50', '$1,234.50', etc.
    Returns Decimal or None if empty/invalid.
    """
    if s is None:
        return None
    raw = s.strip()
    if raw == "":
        return None
    # strip currency and spaces
    cleaned = raw.replace("$", "").replace("€", "").replace("£", "").replace(" ", "")
    # handle comma as thousands sep (US) or decimal (EU). Heuristic:
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")  # assume US 1,234.56
    elif "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")  # assume EU 1234,56
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


_DATE_FORMATS: Iterable[str] = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%b %d %Y",
    "%b %d, %Y",
    "%a %b %d %Y",  # e.g., Mon Jul 28 2025 (if ever used)
)


def to_date(s: Optional[str]) -> Optional[datetime.date]:
    if not s:
        return None
    raw = s.strip()
    if raw == "":
        return None
    # Try ISO first
    try:
        return datetime.fromisoformat(raw).date()
    except Exception:
        pass
    # Try known formats
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except Exception:
            continue
    # Last chance: parse YYYYMMDD
    if raw.isdigit() and len(raw) == 8:
        try:
            return datetime.strptime(raw, "%Y%m%d").date()
        except Exception:
            return None
    return None


def trim_row(row: Dict[str, Any], empty_as_null: bool = False) -> Dict[str, Any]:
    """
    Return a new dict with whitespace-trimmed keys and values.
    Optionally convert empty strings to None.
    """
    out: Dict[str, Any] = {}
    for k, v in row.items():
        nk = (k or "").strip()
        if isinstance(v, str):
            nv = v.strip()
            if empty_as_null and nv == "":
                nv = None
        else:
            nv = v
        out[nk] = nv
    return out


# ------------------------------- Command ------------------------------------


class Command(BaseCommand):
    help = (
        "Import Sales from a CSV. Trims all cells before processing.\n"
        "By default this will UPSERT (update existing or insert new); pass --truncate to clear table first.\n\n"
        "Supported headers (case/space tolerant):\n"
        "  Sales_Key | Sale Number | Sale Date | Customer | Product | Type / Grade | Stack |\n"
        "  Purchase Price | Sale Price | Containers | Tons | Price Structure | Margin |\n"
        "  Notes | Shipped | Containers Left | Sale Status\n"
        "\n"
        "Duplicate handling:\n"
        "- Skips rows with missing sale_number\n"
        "- Skips rows whose sale_number duplicates another row in the CSV\n"
        "- Updates existing sales with same sale_number (upsert behavior)\n"
        "- If Sales_Key exists, also ensures uniqueness on that\n"
        "- completed_at is automatically set when Sale Status is 'Completed'\n"
    )

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to CSV file.")
        parser.add_argument(
            "--batch-size",
            type=int,
            default=500,
            help="bulk_create batch size (default 500).",
        )
        parser.add_argument(
            "--truncate",
            action="store_true",
            help="TRUNCATE the sales table before import.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and validate, but don't write to DB.",
        )
        parser.add_argument(
            "--no-autocommit",
            action="store_true",
            help="Don't force autocommit=1 (MySQL).",
        )
        parser.add_argument(
            "--customer-lookup",
            choices=["key", "initials", "name"],
            default="initials",
            help="How to resolve Customer (default initials).",
        )
        parser.add_argument(
            "--product-lookup",
            choices=["key", "initials", "name"],
            default="initials",
            help="How to resolve Product (default initials).",
        )
        parser.add_argument(
            "--stack-lookup",
            choices=["key", "number"],
            default="number",
            help="How to resolve Stack (default number).",
        )
        parser.add_argument(
            "--require-customer",
            action="store_true",
            help="Skip rows when customer token cannot be resolved.",
        )
        parser.add_argument(
            "--require-product",
            action="store_true",
            help="Skip rows when product token cannot be resolved.",
        )
        parser.add_argument(
            "--require-stack",
            action="store_true",
            help="Skip rows when stack token cannot be resolved.",
        )
        parser.add_argument(
            "--empty-as-null",
            action="store_true",
            help="Treat empty strings in CSV as NULL before processing.",
        )

    def handle(self, *args, **opts):
        csv_path: str = opts["csv_path"]
        batch_size: int = opts["batch_size"]
        do_truncate: bool = opts["truncate"]
        dry_run: bool = opts["dry_run"]
        force_autocommit: bool = not opts["no_autocommit"]
        empty_as_null: bool = opts["empty_as_null"]

        customer_lookup = opts["customer_lookup"]
        product_lookup = opts["product_lookup"]
        stack_lookup = opts["stack_lookup"]
        require_customer: bool = opts["require_customer"]
        require_product: bool = opts["require_product"]
        require_stack: bool = opts["require_stack"]

        Sale = apps.get_model("ops", "Sale")
        Customer = apps.get_model("ops", "Customer")
        Product = apps.get_model("ops", "Product")
        Stack = apps.get_model("ops", "Stack")

        sale_table = Sale._meta.db_table

        # 1) Autocommit
        if force_autocommit:
            self.stdout.write(
                self.style.HTTP_INFO(
                    "Enabling autocommit (and SET autocommit=1 for MySQL)…"
                )
            )
            ensure_autocommit(True)

        # 2) Optional TRUNCATE
        if do_truncate and not dry_run:
            self.stdout.write(self.style.WARNING(f"Truncating {sale_table} …"))
            vendor_truncate(sale_table)
            self.stdout.write(self.style.SUCCESS(f"Truncated {sale_table}."))

        # 3) Read + trim CSV
        try:
            with open(csv_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f, skipinitialspace=True)
                raw_rows = list(reader)
        except FileNotFoundError:
            raise CommandError(f"File not found: {csv_path}")
        except Exception as e:
            raise CommandError(f"Failed to read CSV: {e}")

        rows = [trim_row(r, empty_as_null=empty_as_null) for r in raw_rows]
        if not rows:
            self.stdout.write(
                self.style.WARNING("No rows found in CSV. Nothing to do.")
            )
            return

        # 4) Header mapping (be liberal in what we accept)
        HEADER_MAP = {
            "sale_key": ["Sales_Key", "Sale_Key", "sale_key", "Sales Key", "Sale Key"],
            "sale_number": [
                "Sale Number",
                "sale_number",
                "SaleNumber",
                "Sale #",
                "Sale",
            ],
            "sale_date": ["Sale Date", "sale_date", "Date"],
            "customer_lookup": [
                "Customer",
                "Customer Key",
                "Customer Initials",
                "customer",
                "customer_key",
                "customer_initials",
            ],
            "product_lookup": [
                "Product",
                "Product Key",
                "Product Initials",
                "product",
                "product_key",
                "product_initials",
            ],
            "type_grade": ["Type / Grade", "Type-Grade", "Type_Grade", "type_grade"],
            "stack_lookup": [
                "Stack",
                "Stack Number",
                "stack_number",
                "stack",
                "Stack Key",
                "stack_key",
            ],
            "purchase_price": ["Purchase Price", "purchase_price", "Buy Price"],
            "sale_price": ["Sale Price", "sale_price", "Sell Price"],
            "containers": ["Containers", "containers"],
            "tons": ["Tons", "tons"],
            "price_structure": ["Price Structure", "price_structure"],
            "margin": ["Margin", "margin"],
            "notes": ["Notes", "notes"],
            "shipped": ["Shipped", "shipped"],
            "containers_left": ["Containers Left", "containers_left", "Left"],
            "sale_status": ["Sale Status", "sale_status", "Status"],
        }

        def get_val(row: Dict[str, str], keys: List[str]) -> Optional[str]:
            for k in keys:
                if k in row and row[k] is not None:
                    return row[k]
            return None

        # 5) Track CSV duplicates (still need to prevent duplicates within CSV)
        seen_csv_numbers: set[str] = set()
        seen_csv_keys: set[str] = set()

        # 6) Choice normalization
        PRICE_CHOICES = {"MT CNF", "MT CY"}
        STATUS_CHOICES = {"Draft", "Active", "Completed", "Canceled"}
        # Allow flexible casing for type_grade; store exactly if matches your model choices
        TYPE_GRADE_CHOICES = {
            "Export",
            "Feeder",
            "Dairy",
            "Supreme",
            "Premium",
            "Low Premium",
            "Standard",
            "Economy",
            "#1",
        }

        def normalize_choice(val: Optional[str], allowed: set[str]) -> Optional[str]:
            if not val:
                return None
            raw = val.strip()
            # exact match first
            if raw in allowed:
                return raw
            # case-insensitive match
            for a in allowed:
                if a.lower() == raw.lower():
                    return a
            return None

        # 7) Build objects for upsert
        to_upsert: List[Dict[str, Any]] = []
        skipped = 0

        # FK resolvers (configurable)
        def resolve_customer(token: Optional[str]):
            if not token:
                return None
            t = norm(token)
            return Customer.objects.only("id", "buyer_key").filter(buyer_key=t).first()

        def resolve_product(token: Optional[str]):
            if not token:
                return None
            t = norm(token)
            return Product.objects.only("id", "key").filter(key=t).first()

        def resolve_stack(token: Optional[str]):
            if not token:
                return None
            t = norm(token)
            return (
                Stack.objects.only("id", "stack_key").filter(stack_key=t).first()
            )

        for lineno, r in enumerate(rows, start=2):  # header is line 1
            data: Dict[str, Any] = {}

            sale_number = norm(get_val(r, HEADER_MAP["sale_number"]))
            if not sale_number:
                print(f"[line {lineno}] Skipped: missing 'Sale Number'.")
                skipped += 1
                continue

            sn_norm = sale_number.lower()
            if sn_norm in seen_csv_numbers:
                print(
                    f"[line {lineno}] Skipped: duplicate 'Sale Number' in CSV -> {sale_number!r}."
                )
                skipped += 1
                continue
            seen_csv_numbers.add(sn_norm)
            data["sale_number"] = sale_number

            # Optional unique sale_key
            raw_sale_key = get_val(r, HEADER_MAP["sale_key"])
            if raw_sale_key:
                sale_key = norm(raw_sale_key)
                sk_norm = sale_key.lower()
                if sk_norm in seen_csv_keys:
                    print(
                        f"[line {lineno}] Skipped: duplicate 'Sales_Key' in CSV -> {sale_key!r}."
                    )
                    skipped += 1
                    continue
                seen_csv_keys.add(sk_norm)
                data["sale_key"] = sale_key

            # Dates
            sale_date = to_date(get_val(r, HEADER_MAP["sale_date"]))
            if sale_date:
                data["sale_date"] = sale_date

            # FK: Customer
            customer_token = get_val(r, HEADER_MAP["customer_lookup"])
            customer_obj = resolve_customer(customer_token)
            if customer_token and not customer_obj:
                msg = (
                    f"[line {lineno}] Customer not found for token {customer_token!r}."
                )
                if require_customer:
                    print(f"{msg} Skipping row (require-customer).")
                    skipped += 1
                    continue
                else:
                    print(msg)
            data["customer"] = customer_obj
            if customer_obj:
                data["customer_key"] = getattr(customer_obj, "buyer_key", "") or ""

            # FK: Product
            product_token = get_val(r, HEADER_MAP["product_lookup"])
            product_obj = resolve_product(product_token)
            if product_token and not product_obj:
                msg = f"[line {lineno}] Product not found for token {product_token!r}."
                if require_product:
                    print(f"{msg} Skipping row (require-product).")
                    skipped += 1
                    continue
                else:
                    print(msg)
            data["product"] = product_obj
            if product_obj:
                data["product_key"] = getattr(product_obj, "key", "") or ""

            # FK: Stack (optional in your model; will be SET_NULL)
            stack_token = get_val(r, HEADER_MAP["stack_lookup"])
            stack_obj = resolve_stack(stack_token)
            if stack_token and not stack_obj:
                msg = f"[line {lineno}] Stack not found for token {stack_token!r}."
                if require_stack:
                    print(f"{msg} Skipping row (require-stack).")
                    skipped += 1
                    continue
                else:
                    print(msg)
            data["stack"] = stack_obj
            if stack_obj:
                data["stack_key"] = getattr(stack_obj, "stack_key", "") or ""

            # Choices
            type_grade = normalize_choice(
                get_val(r, HEADER_MAP["type_grade"]), TYPE_GRADE_CHOICES
            )
            if type_grade:
                data["type_grade"] = type_grade

            price_structure = normalize_choice(
                get_val(r, HEADER_MAP["price_structure"]), PRICE_CHOICES
            )
            if price_structure:
                data["price_structure"] = price_structure

            sale_status = normalize_choice(
                get_val(r, HEADER_MAP["sale_status"]), STATUS_CHOICES
            )
            if sale_status:
                data["sale_status"] = sale_status

            # Numerics
            purchase_price = to_decimal(get_val(r, HEADER_MAP["purchase_price"]))
            if purchase_price is not None:
                data["purchase_price"] = purchase_price

            sale_price = to_decimal(get_val(r, HEADER_MAP["sale_price"]))
            if sale_price is not None:
                data["sale_price"] = sale_price

            margin = to_decimal(get_val(r, HEADER_MAP["margin"]))
            if margin is not None:
                data["margin"] = margin

            containers = get_val(r, HEADER_MAP["containers"])
            if containers is not None:
                data["containers"] = max(0, to_int(containers, 0))

            shipped = get_val(r, HEADER_MAP["shipped"])
            if shipped is not None:
                data["shipped"] = max(0, to_int(shipped, 0))

            containers_left = get_val(r, HEADER_MAP["containers_left"])
            if containers_left is not None:
                data["containers_left"] = max(0, to_int(containers_left, 0))

            tons = get_val(r, HEADER_MAP["tons"])
            if tons is not None:
                tval = to_decimal(tons)
                if tval is not None:
                    data["tons"] = tval

            # Text
            notes = get_val(r, HEADER_MAP["notes"])
            if notes is not None:
                data["notes"] = norm(notes)

            to_upsert.append(data)

        self.stdout.write(
            f"Prepared {len(to_upsert)} sale rows. Skipped {skipped} due to duplicates/missing or unresolved FKs."
        )

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry run complete. No changes made."))
            return

        # 8) Upsert (update existing or insert new)
        from django.utils import timezone
        
        created_total = 0
        updated_total = 0
        
        for i, data in enumerate(to_upsert):
            sale_number = data.get('sale_number')
            if not sale_number:
                continue
                
            # Try to find existing sale by sale_number
            try:
                existing_sale = Sale.objects.get(sale_number=sale_number)
                # Update existing sale
                for key, value in data.items():
                    if key != 'sale_number':  # Don't update the lookup field
                        setattr(existing_sale, key, value)
                
                # Handle completed_at logic
                if existing_sale.sale_status == "Completed" and not existing_sale.completed_at:
                    existing_sale.completed_at = timezone.now()
                elif existing_sale.sale_status != "Completed" and existing_sale.completed_at:
                    existing_sale.completed_at = None
                    
                existing_sale.save()
                updated_total += 1
                
            except Sale.DoesNotExist:
                # Create new sale
                sale = Sale(**data)
                
                # Handle completed_at logic for new sales
                if sale.sale_status == "Completed" and not sale.completed_at:
                    sale.completed_at = timezone.now()
                    
                sale.save()
                created_total += 1
            
            # Progress reporting
            if (i + 1) % batch_size == 0 or (i + 1) == len(to_upsert):
                self.stdout.write(f"Processed {i + 1}/{len(to_upsert)}...")

        self.stdout.write(
            self.style.SUCCESS(f"Import complete. Created {created_total} sales, updated {updated_total} sales.")
        )
