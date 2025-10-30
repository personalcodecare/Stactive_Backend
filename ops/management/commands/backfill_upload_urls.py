# ops/management/commands/backfill_upload_urls.py
from django.core.management.base import BaseCommand
from django.db.models import Q
from ops.models import Upload


class Command(BaseCommand):
    help = "Backfill Upload.s3_url_cached and public_url_cached for existing rows."

    def add_arguments(self, parser):
        parser.add_argument(
            "--only-missing",
            action="store_true",
            help="Only update rows with empty cached fields.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="bulk_update batch size (default: 1000).",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Compute but do not write changes."
        )

    def handle(self, *args, **opts):
        only_missing = opts["only_missing"]
        batch_size = opts["batch_size"]
        dry = opts["dry_run"]

        qs = Upload.objects.all()
        if only_missing:
            qs = qs.filter(
                Q(s3_url_cached__isnull=True)
                | Q(s3_url_cached="")
                | Q(is_public=True)
                & (Q(public_url_cached__isnull=True) | Q(public_url_cached=""))
            )

        total = qs.count()
        self.stdout.write(
            f"Scanning {total} uploads... (only_missing={only_missing}, batch={batch_size}, dry_run={dry})"
        )

        to_update = []
        processed = 0
        changed = 0

        for up in qs.iterator(chunk_size=batch_size):
            new_s3 = up.compute_s3_url()
            new_pub = up.compute_public_url() or ""
            if up.s3_url_cached != new_s3 or up.public_url_cached != new_pub:
                up.s3_url_cached = new_s3
                up.public_url_cached = new_pub
                to_update.append(up)
                changed += 1

            processed += 1
            if len(to_update) >= batch_size:
                if not dry:
                    Upload.objects.bulk_update(
                        to_update,
                        ["s3_url_cached", "public_url_cached"],
                        batch_size=batch_size,
                    )
                to_update.clear()
                self.stdout.write(f"Updated {changed}/{processed} so far...")

        if to_update and not dry:
            Upload.objects.bulk_update(
                to_update, ["s3_url_cached", "public_url_cached"], batch_size=batch_size
            )

        self.stdout.write(
            self.style.SUCCESS(f"Done. Processed={processed}, Changed={changed}")
        )
