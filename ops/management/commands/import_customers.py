import csv
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from ops.models import Customer


class Command(BaseCommand):
    help = "Import Customers from CSV/TSV (headers must match the sheet)."

    def add_arguments(self, parser):
        parser.add_argument("path", type=str, help="Path to CSV/TSV file")
        parser.add_argument("--tsv", action="store_true", help="Parse as TSV")

    def handle(self, path, tsv=False, *args, **kwargs):
        p = Path(path)
        if not p.exists():
            raise CommandError(f"File not found: {p}")

        dialect = "excel-tab" if tsv else "excel"
        created, updated = 0, 0

        with p.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f, dialect=dialect)
            for row in reader:
                key = (row.get("Buyer_Key") or "").strip()
                if not key:
                    self.stderr.write("Skipping row without Buyer_Key")
                    continue

                obj, is_new = Customer.objects.get_or_create(buyer_key=key)
                obj.company = (row.get("Company") or "").strip()
                obj.country = (row.get("Country") or "").strip()
                obj.contact_person = (row.get("Contact Person") or "").strip()
                obj.phone = (row.get("Phone #") or "").strip()
                obj.email = (row.get("Email") or "").strip()
                obj.notes = (row.get("Notes") or "").strip()
                obj.initials = (row.get("Initials") or "").strip()
                obj.save()

                created += 1 if is_new else 0
                updated += 0 if is_new else 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Customers imported. Created: {created}, Updated: {updated}"
            )
        )
