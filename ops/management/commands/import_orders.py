# ops/management/commands/import_orders.py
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


def to_decimal(s: Optional[str], default: float = 0.0) -> float:
    try:
        return float((s or "").strip())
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
        "Import Orders from a CSV. Trims all cells before processing. "
        "By default this will TRUNCATE the orders table, reset identity/sequence, "
        "enforce autocommit, and bulk-insert rows.\n\n"
        "Duplicate handling:\n"
        "- Skips rows with missing orders_key\n"
        "- Skips rows whose orders_key duplicates another row in the CSV\n"
        "- Skips rows whose orders_key already exists in DB\n"
        "- Skips rows when sale_key or stack_key cannot be resolved"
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
            help="Do NOT truncate orders before import.",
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
            "--require-sale",
            action="store_true",
            help="Skip rows when sale_key cannot be resolved.",
        )
        parser.add_argument(
            "--require-stack",
            action="store_true",
            help="Skip rows when stack_key cannot be resolved.",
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
        require_sale: bool = opts["require_sale"]
        require_stack: bool = opts["require_stack"]
        empty_as_null: bool = opts["empty_as_null"]

        Order = apps.get_model("ops", "Order")
        Sale = apps.get_model("ops", "Sale")
        Stack = apps.get_model("ops", "Stack")

        order_table = Order._meta.db_table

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
            self.stdout.write(self.style.WARNING(f"Truncating {order_table} …"))
            vendor_truncate(order_table)
            self.stdout.write(self.style.SUCCESS(f"Truncated {order_table}."))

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

        # 4) Header mapping
        HEADER_MAP = {
            "orders_key": ["Orders_Key", "orders_key", "Order Key", "OrderKey"],
            "sale_key": ["Sale Number", "sale_number", "sale_key", "Sale_Key"],
            "stack_key": ["Stack Number", "stack_number", "stack_key", "Stack_Key"],
            "container_count": ["Container Count", "container_count", "containers"],
            "tons": ["Tons", "tons", "tonnage"],
        }

        def get_val(row: Dict[str, str], keys: List[str]) -> Optional[str]:
            for k in keys:
                if k in row and row[k] is not None:
                    return row[k]
            return None

        # 5) Preload existing orders_keys to detect duplicates
        existing_keys = {
            (k or "").strip().lower()
            for k in Order.objects.values_list("orders_key", flat=True)
            if k is not None
        }
        seen_csv_keys: set[str] = set()

        # 6) Build Order objects
        to_create = []
        skipped = 0

        for lineno, r in enumerate(rows, start=2):  # line 1 is the header
            data: Dict[str, Any] = {}

            raw_orders_key = get_val(r, HEADER_MAP["orders_key"])
            orders_key = norm(raw_orders_key)
            if not orders_key:
                self.stdout.write(
                    self.style.WARNING(f"[line {lineno}] Skipped: missing 'orders_key'.")
                )
                skipped += 1
                continue

            key_norm = orders_key.lower()
            if key_norm in seen_csv_keys:
                self.stdout.write(
                    self.style.WARNING(
                        f"[line {lineno}] Skipped: duplicate 'orders_key' in CSV -> {orders_key!r}."
                    )
                )
                skipped += 1
                continue
            if key_norm in existing_keys:
                self.stdout.write(
                    self.style.WARNING(
                        f"[line {lineno}] Skipped: 'orders_key' already exists in DB -> {orders_key!r}."
                    )
                )
                skipped += 1
                continue
            seen_csv_keys.add(key_norm)

            # Map fields
            sale_key = get_val(r, HEADER_MAP["sale_key"])
            stack_key = get_val(r, HEADER_MAP["stack_key"])
            container_count = get_val(r, HEADER_MAP["container_count"])
            tons = get_val(r, HEADER_MAP["tons"])

            # Resolve Sale FK by sale_key
            sale_obj = None
            if sale_key:
                sale_obj = (
                    Sale.objects.only("id", "sale_key")
                    .filter(sale_key=norm(sale_key))
                    .first()
                )
            if sale_key and not sale_obj:
                msg = f"[line {lineno}] Sale not found for sale_key {sale_key!r}; leaving NULL."
                if require_sale:
                    self.stdout.write(
                        self.style.WARNING(f"{msg} Skipping row (require-sale).")
                    )
                    skipped += 1
                    continue
                else:
                    self.stdout.write(self.style.NOTICE(msg))

            # Resolve Stack FK by stack_key
            stack_obj = None
            if stack_key:
                stack_obj = (
                    Stack.objects.only("id", "stack_key")
                    .filter(stack_key=norm(stack_key))
                    .first()
                )
            if stack_key and not stack_obj:
                msg = f"[line {lineno}] Stack not found for stack_key {stack_key!r}; leaving NULL."
                if require_stack:
                    self.stdout.write(
                        self.style.WARNING(f"{msg} Skipping row (require-stack).")
                    )
                    skipped += 1
                    continue
                else:
                    self.stdout.write(self.style.NOTICE(msg))

            # Skip if we don't have both sale and stack
            if not sale_obj or not stack_obj:
                self.stdout.write(
                    self.style.WARNING(
                        f"[line {lineno}] Skipped: missing sale or stack reference."
                    )
                )
                skipped += 1
                continue

            # Build Order data
            data["orders_key"] = orders_key
            data["sale"] = sale_obj
            data["stack"] = stack_obj
            
            if container_count is not None:
                data["container_count"] = to_int(container_count, 0)
            else:
                data["container_count"] = 0
                
            if tons is not None:
                data["tons"] = to_decimal(tons, 0.0)
            else:
                data["tons"] = None

            to_create.append(Order(**data))

        self.stdout.write(
            f"Prepared {len(to_create)} order rows. Skipped {skipped} due to duplicates/missing or unresolved FKs."
        )

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry run complete. No changes made."))
            return

        # 7) Bulk create
        created_total = 0
        for i in range(0, len(to_create), batch_size):
            chunk = to_create[i : i + batch_size]
            Order.objects.bulk_create(chunk, batch_size=batch_size)
            created_total += len(chunk)
            self.stdout.write(f"Inserted {created_total}/{len(to_create)}...")

        self.stdout.write(
            self.style.SUCCESS(f"Import complete. Created {created_total} orders.")
        )
