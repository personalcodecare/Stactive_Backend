# ops/management/commands/import_stacks.py
import csv
from typing import Optional, Dict, Any, List

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.apps import apps

# ------------------------------- Helpers ------------------------------------


def vendor_truncate(table: str):
    vendor = connection.vendor
    sqls = []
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
        "Import Stacks from a CSV. Trims all cells before processing. "
        "By default this will TRUNCATE the stacks table, reset identity/sequence, "
        "enforce autocommit, and bulk-insert rows.\n\n"
        "Duplicate handling:\n"
        "- Skips rows with missing stack_key\n"
        "- Skips rows whose stack_key duplicates another row in the CSV\n"
        "- Skips rows whose stack_key already exists in DB"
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
            "--no-truncate",
            action="store_true",
            help="Do NOT truncate stacks before import.",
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
            "--farmer-lookup",
            choices=["key", "initials", "name"],
            default="initials",
            help="How to resolve farmer (default initials).",
        )
        parser.add_argument(
            "--product-lookup",
            choices=["key", "initials", "name"],
            default="initials",
            help="How to resolve product (default initials).",
        )
        parser.add_argument(
            "--require-farmer",
            action="store_true",
            help="Skip rows when farmer token cannot be resolved.",
        )
        parser.add_argument(
            "--require-product",
            action="store_true",
            help="Skip rows when product token cannot be resolved.",
        )
        parser.add_argument(
            "--empty-as-null",
            action="store_true",
            help="Treat empty strings in CSV as NULL before processing.",
        )

    def handle(self, *args, **opts):
        csv_path: str = opts["csv_path"]
        batch_size: int = opts["batch_size"]
        do_truncate = not opts["no_truncate"]
        dry_run = opts["dry_run"]
        force_autocommit = not opts["no_autocommit"]
        require_farmer: bool = opts["require_farmer"]
        require_product: bool = opts["require_product"]
        empty_as_null: bool = opts["empty_as_null"]

        Stack = apps.get_model("ops", "Stack")
        Farmer = apps.get_model("ops", "Farmer")
        Product = apps.get_model("ops", "Product")

        stack_table = Stack._meta.db_table

        # 1) Autocommit
        if force_autocommit:
            self.stdout.write(
                self.style.HTTP_INFO(
                    "Enabling autocommit (and SET autocommit=1 for MySQL)…"
                )
            )
            ensure_autocommit(True)

        # 2) Truncate (optional)
        if do_truncate and not dry_run:
            self.stdout.write(self.style.WARNING(f"Truncating {stack_table} …"))
            vendor_truncate(stack_table)
            self.stdout.write(self.style.SUCCESS(f"Truncated {stack_table}."))

        # 3) Read + trim CSV
        try:
            with open(csv_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(
                    f, skipinitialspace=True
                )  # trims spaces after commas
                raw_rows = list(reader)
        except FileNotFoundError:
            raise CommandError(f"File not found: {csv_path}")
        except Exception as e:
            raise CommandError(f"Failed to read CSV: {e}")

        # Global row trim pass (keys + values)
        rows = [trim_row(r, empty_as_null=empty_as_null) for r in raw_rows]

        if not rows:
            self.stdout.write(
                self.style.WARNING("No rows found in CSV. Nothing to do.")
            )
            return

        # 5) Header mapping
        HEADER_MAP = {
            "stack_key": ["Stack_Key", "stack_key", "Stack Key", "StackKey"],
            "stack_number": ["Stack Number", "stack_number", "stack", "Stack"],
            "status": ["Status", "status"],
            "field_name": ["Field"],
            "bale_count": ["Bale Count", "bale_count", "bales"],
            "est_abw": ["Est. ABW"],
            "bale_type": ["Bale Type", "bale_type"],
            "tarp_details": ["Tarp", "tarp", "tarp_details"],
            "gmo_seed": ["GMO", "gmo", "gmo_seed"],
            "grade": ["Grade", "grade"],
            "cutting": ["Cutting", "cutting"],
            "cut_year": ["Cut Year"],
            "tarp_details": ["Tarp Details"],
            "price": ["Price"],
            "stack_freight": ["Stack Freight"],
            "stack_location": ["Stack Location"],
            "farmer_lookup": [
                "Farmer",
                "Farmer Initials",
                "Farmer_Key",
                "farmer",
                "farmer_initials",
            ],
            "product_lookup": [
                "Product",
                "Product Initials",
                "Product_Key",
                "product",
                "product_initials",
            ],
        }

        def get_val(row: Dict[str, str], keys: List[str]) -> Optional[str]:
            for k in keys:
                if k in row and row[k] is not None:
                    return row[k]
            return None

        # 6) Preload existing stack_keys to detect duplicates
        existing_keys = {
            (k or "").strip().lower()
            for k in Stack.objects.values_list("stack_key", flat=True)
            if k is not None
        }
        seen_csv_keys: set[str] = set()

        # 7) Build Stack objects
        to_create = []
        skipped = 0

        for lineno, r in enumerate(rows, start=2):  # line 1 is the header
            data: Dict[str, Any] = {}

            raw_stack_key = get_val(r, HEADER_MAP["stack_key"])
            stack_key = norm(raw_stack_key)
            if not stack_key:
                self.stdout.write(
                    self.style.WARNING(f"[line {lineno}] Skipped: missing 'stack_key'.")
                )
                skipped += 1
                continue

            key_norm = stack_key.lower()
            if key_norm in seen_csv_keys:
                self.stdout.write(
                    self.style.WARNING(
                        f"[line {lineno}] Skipped: duplicate 'stack_key' in CSV -> {stack_key!r}."
                    )
                )
                skipped += 1
                continue
            if key_norm in existing_keys:
                self.stdout.write(
                    self.style.WARNING(
                        f"[line {lineno}] Skipped: 'stack_key' already exists in DB -> {stack_key!r}."
                    )
                )
                skipped += 1
                continue
            seen_csv_keys.add(key_norm)

            # Map fields
            stack_number = get_val(r, HEADER_MAP["stack_number"])
            status = get_val(r, HEADER_MAP["status"])
            bale_count = get_val(r, HEADER_MAP["bale_count"])
            est_abw = get_val(r, HEADER_MAP["est_abw"])
            bale_type = get_val(r, HEADER_MAP["bale_type"])
            tarp = get_val(r, HEADER_MAP["tarp_details"])
            gmo = get_val(r, HEADER_MAP["gmo_seed"])
            grade = get_val(r, HEADER_MAP["grade"])
            cutting = get_val(r, HEADER_MAP["cutting"])
            cut_year = get_val(r, HEADER_MAP["cut_year"])
            field_name = get_val(r, HEADER_MAP["field_name"])
            tarp_details = get_val(r, HEADER_MAP["tarp_details"])
            price = get_val(r, HEADER_MAP["price"])
            stack_freight = get_val(r, HEADER_MAP["stack_freight"])
            stack_location = get_val(r, HEADER_MAP["stack_location"])

            # Resolve FKs by exact key equality (no lowercasing)
            farmer_token = get_val(r, HEADER_MAP["farmer_lookup"])
            farmer_obj = None
            if farmer_token:
                farmer_obj = (
                    Farmer.objects.only("id", "key")
                    .filter(key=norm(farmer_token))
                    .first()
                )
            if farmer_token and not farmer_obj:
                msg = f"[line {lineno}] Farmer not found for token {farmer_token!r}; leaving NULL."
                if require_farmer:
                    self.stdout.write(
                        self.style.WARNING(f"{msg} Skipping row (require-farmer).")
                    )
                    skipped += 1
                    continue
                else:
                    self.stdout.write(self.style.NOTICE(msg))

            product_token = get_val(r, HEADER_MAP["product_lookup"])
            product_obj = None
            if product_token:
                product_obj = (
                    Product.objects.only("id", "key")
                    .filter(key=norm(product_token))
                    .first()
                )
            if product_token and not product_obj:
                msg = f"[line {lineno}] Product not found for token {product_token!r}; leaving NULL."
                if require_product:
                    self.stdout.write(
                        self.style.WARNING(f"{msg} Skipping row (require-product).")
                    )
                    skipped += 1
                    continue
                else:
                    self.stdout.write(self.style.NOTICE(msg))

            # Farmer (FK + legacy text)
            data["farmer"] = farmer_obj
            if farmer_obj:
                data["farmer_key"] = farmer_obj.key
            elif farmer_token:
                data["farmer_key"] = norm(farmer_token)

            # Product (FK + legacy text)
            data["product"] = product_obj
            if product_obj:
                data["product_key"] = product_obj.key
            elif product_token:
                data["product_key"] = norm(product_token)

            # Build other fields
            data["stack_key"] = stack_key
            if stack_number is not None:
                data["stack_number"] = norm(stack_number)
            if status is not None:
                data["status"] = norm(status)
            if bale_count is not None:
                data["bale_count"] = to_int(bale_count, 0)
            if est_abw is not None:
                data["est_abw"] = norm(est_abw)
            if bale_type is not None:
                data["bale_type"] = norm(bale_type)
            if tarp is not None:
                data["tarp_details"] = norm(tarp)
            if gmo is not None:
                data["gmo_seed"] = norm(gmo)
            if grade is not None:
                data["grade"] = norm(grade)
            if cutting is not None:
                data["cutting"] = norm(cutting)
            if field_name is not None:
                data["field_name"] = norm(field_name)
            if cut_year is not None:
                data["cut_year"] = norm(cut_year)
            if tarp_details is not None:
                data["tarp_details"] = norm(tarp_details)
            if stack_freight is not None:
                data["stack_freight"] = to_int(stack_freight, 0)
            if stack_location:
                try:
                    lat_str, lon_str = stack_location.split(",")
                    data["lat"] = float(lat_str.strip())
                    data["lon"] = float(lon_str.strip())
                except ValueError:
                    # Handle invalid format gracefully
                    print("Invalid stack_location format")
            if price is not None:
                data["price"] = to_int(price, 0)

            to_create.append(Stack(**data))

        self.stdout.write(
            f"Prepared {len(to_create)} stack rows. Skipped {skipped} due to duplicates/missing or unresolved FKs."
        )

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry run complete. No changes made."))
            return

        # 8) Bulk create
        created_total = 0
        for i in range(0, len(to_create), batch_size):
            chunk = to_create[i : i + batch_size]
            Stack.objects.bulk_create(chunk, batch_size=batch_size)
            created_total += len(chunk)
            self.stdout.write(f"Inserted {created_total}/{len(to_create)}...")

        self.stdout.write(
            self.style.SUCCESS(f"Import complete. Created {created_total} stacks.")
        )
