# ops/management/commands/import_stack_links.py
import csv
from urllib.parse import urlparse
from typing import Dict, Any, List, Optional

from django.core.management.base import BaseCommand, CommandError
from django.apps import apps
from django.db import transaction
from typing import Any

def norm(s: Optional[str]) -> str:
    return (s or "").strip()

def trim_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in row.items():
        nk = (k or "").strip()
        if isinstance(v, str):
            out[nk] = v.strip()
        else:
            out[nk] = v
    return out

def looks_like_url(s: str) -> bool:
    try:
        u = urlparse(s)
        return u.scheme in {"http", "https"} and bool(u.netloc)
    except Exception:
        return False

class Command(BaseCommand):
    help = (
        "Import stack file links: reads a CSV with columns [stack_key, File Link] "
        "and updates a single URL field on existing Stack rows. "
        "Rows with unknown stack_key are skipped."
    )

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Path to CSV file.")
        parser.add_argument(
            "--field",
            default="file_link",
            help="Name of Stack model field to set (default: file_link).",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=500,
            help="bulk_update batch size (default 500).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Parse and show what would change, but do not write.",
        )

    def handle(self, *args, **opts):
        csv_path: str = opts["csv_path"]
        field_name: str = opts["field"]
        batch_size: int = opts["batch_size"]
        dry_run: bool = opts["dry_run"]

        Stack = apps.get_model("ops", "Stack")

        # Validate field exists on model
        if not hasattr(Stack, field_name):
            raise CommandError(
                f"Stack field {field_name!r} does not exist. "
                "Use --field to target a valid CharField/TextField on Stack."
            )

        # Read CSV
        try:
            with open(csv_path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f, skipinitialspace=True)
                rows = [trim_row(r) for r in reader]
        except FileNotFoundError:
            raise CommandError(f"File not found: {csv_path}")
        except Exception as e:
            raise CommandError(f"Failed to read CSV: {e}")

        if not rows:
            self.stdout.write(self.style.WARNING("No rows found in CSV. Nothing to do."))
            return

        # Header mapping (case/spacing tolerant)
        HEADER_MAP = {
            "stack_key": ["stack_key", "Stack_Key", "Stack Key", "StackKey", "stack"],
            "file_link": ["File Link", "file_link", "Image Link", "Images Link", "Images"],
        }

        def get_val(row: Dict[str, str], keys: List[str]) -> Optional[str]:
            for k in keys:
                if k in row and row[k] is not None:
                    return row[k]
            return None

        # Collect all target stack_keys from CSV (normalized for lookup)
        cargo: Dict[str, str] = {}  # stack_key -> file_link
        raw_count = 0
        skipped_no_key = 0
        skipped_no_link = 0
        skipped_bad_url = 0

        for r in rows:
            raw_count += 1
            sk = norm(get_val(r, HEADER_MAP["stack_key"]))
            link = norm(get_val(r, HEADER_MAP["file_link"]))
            if not sk:
                skipped_no_key += 1
                continue
            if not link:
                skipped_no_link += 1
                continue
            if not looks_like_url(link):
                skipped_bad_url += 1
                continue
            # last one wins if duplicates for same key
            cargo[sk] = link

        if not cargo:
            self.stdout.write(self.style.WARNING("No valid (stack_key, url) pairs found. Nothing to do."))
            return

        self.stdout.write(f"Parsed rows: {raw_count}")
        self.stdout.write(f"Valid pairs: {len(cargo)}")
        if skipped_no_key:   self.stdout.write(self.style.WARNING(f"Skipped (no stack_key): {skipped_no_key}"))
        if skipped_no_link:  self.stdout.write(self.style.WARNING(f"Skipped (no File Link): {skipped_no_link}"))
        if skipped_bad_url:  self.stdout.write(self.style.WARNING(f"Skipped (invalid URL): {skipped_bad_url}"))

        # Fetch existing stacks by stack_key
        qs = Stack.objects.only("id", "stack_key", field_name).filter(stack_key__in=list(cargo.keys()))
        existing_by_key = {s.stack_key: s for s in qs}

        not_found = sorted(set(cargo.keys()) - set(existing_by_key.keys()))
        if not_found:
            self.stdout.write(self.style.WARNING(f"Stacks not found (skipped): {len(not_found)}"))

        # Prepare updates
        to_update: List[Any] = []
        unchanged = 0
        for sk, url in cargo.items():
            s = existing_by_key.get(sk)
            if not s:
                continue
            current = getattr(s, field_name, None) or ""
            if current.strip() == url:
                unchanged += 1
                continue
            setattr(s, field_name, url)
            to_update.append(s)

        self.stdout.write(f"Matched stacks: {len(existing_by_key)}")
        self.stdout.write(f"To update {field_name!r}: {len(to_update)} (unchanged: {unchanged})")

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry run complete. No changes written."))
            return

        if not to_update:
            self.stdout.write(self.style.SUCCESS("Nothing to update. Done."))
            return

        # Save
        with transaction.atomic():
            for i in range(0, len(to_update), batch_size):
                chunk = to_update[i : i + batch_size]
                Stack.objects.bulk_update(chunk, fields=[field_name], batch_size=batch_size)

        self.stdout.write(self.style.SUCCESS(f"Updated {len(to_update)} stacks. Done."))
