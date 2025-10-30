python manage.py import_stack_links ./assets/stacks.csv

python manage.py sync_stack_drive_to_s3 --stack-id 123
python manage.py sync_stack_drive_to_s3 --all

Usage

Backfill only missing:
python manage.py backfill_upload_urls --only-missing

Force recompute everything:
python manage.py backfill_upload_urls

Dry run:
python manage.py backfill_upload_urls --dry-run

