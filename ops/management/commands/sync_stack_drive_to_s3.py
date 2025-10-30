import os
import re
import io
import time
import unicodedata
from typing import Optional, Dict, List, Tuple

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.conf import settings
from django.contrib.contenttypes.models import ContentType

import boto3
from botocore.exceptions import ClientError

# Google Drive
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.service_account import Credentials as ServiceAccountCredentials

from ops.models import Stack, Upload   # adjust if your Upload is in a different module

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FOLDER_MIME = "application/vnd.google-apps.folder"

IMG_ID_RE = re.compile(r"(?i)\bimage\b[\s_#-]*([0-9]{1,3})")

def extract_folder_id(link: str) -> Optional[str]:
    if not link:
        return None
    m = re.search(r"/folders/([a-zA-Z0-9_-]+)", link)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", link)
    if m:
        return m.group(1)
    return None

def norm_slug(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = value.encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^\w.\-]+", "-", value).strip("-")
    value = re.sub(r"-{2,}", "-", value)
    return value or "file"

def looks_like_pdf(mime: str) -> bool:
    return mime == "application/pdf"

def looks_like_image(mime: str) -> bool:
    return mime.startswith("image/")

def extract_image_id_from_name(name: str) -> Optional[int]:
    if not name:
        return None
    m = IMG_ID_RE.search(name)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None

def build_drive_service():
    sa_file = os.getenv("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE")
    if sa_file:
        creds = ServiceAccountCredentials.from_service_account_file(sa_file, scopes=SCOPES)
        imp = os.getenv("GOOGLE_DRIVE_IMPERSONATE_EMAIL")
        if imp:
            creds = creds.with_subject(imp)
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    client_secret = os.getenv("GOOGLE_DRIVE_OAUTH_CLIENT_SECRETS")
    token_path = os.getenv("GOOGLE_DRIVE_TOKEN_JSON", ".gdrive_token.json")
    if not client_secret or not os.path.exists(client_secret):
        raise CommandError("OAuth selected but GOOGLE_DRIVE_OAUTH_CLIENT_SECRETS is missing.")
    creds = None
    if os.path.exists(token_path):
        creds = UserCredentials.from_authorized_user_file(token_path, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(client_secret, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(token_path, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return build("drive", "v3", credentials=creds, cache_discovery=False)

def list_direct_files(service, folder_id: str) -> List[dict]:
    """List only direct children (no recursion)."""
    q = f"'{folder_id}' in parents and trashed = false and mimeType != '{FOLDER_MIME}'"
    fields = "nextPageToken, files(id,name,mimeType,size)"
    page_token = None
    out: List[dict] = []
    while True:
        resp = (
            service.files()
            .list(
                q=q,
                fields=fields,
                pageToken=page_token,
                pageSize=1000,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        out.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return out

def pick_images_and_pdf(files: List[dict], max_images: int = 8) -> Tuple[Dict[int, dict], Optional[dict]]:
    """
    Return (images_by_id, pdf_file). For each Image {1..N}, pick the largest by size.
    For PDF, prefer name containing 'test' then largest.
    """
    by_id: Dict[int, dict] = {}
    pdf_candidates: List[dict] = []

    for f in files:
        mime = f.get("mimeType") or ""
        name = f.get("name") or ""
        size = int(f.get("size") or 0)
        if looks_like_image(mime):
            fid = extract_image_id_from_name(name)
            if fid is None or not (1 <= fid <= max_images):
                continue
            prev = by_id.get(fid)
            if (prev is None) or (size > int(prev.get("size") or 0)):
                by_id[fid] = f
        elif looks_like_pdf(mime):
            pdf_candidates.append(f)

    # choose pdf
    pdf = None
    if pdf_candidates:
        # prefer those with 'test' in name
        with_test = [f for f in pdf_candidates if re.search(r"(?i)\btest\b", f.get("name", ""))]
        pool = with_test or pdf_candidates
        pdf = max(pool, key=lambda x: int(x.get("size") or 0))

    return by_id, pdf

def download_drive_file(service, file_id: str) -> bytes:
    buf = io.BytesIO()
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    downloader = MediaIoBaseDownload(buf, request, chunksize=1024 * 1024)
    done = False
    while not done:
        status, done = downloader.next_chunk()
        # you can print progress if desired: status.progress()
    return buf.getvalue()

class Command(BaseCommand):
    help = (
        "Sync a Stack's Google Drive folder (from stack.file_link) to S3: "
        "pick 'Image {1..N}' files and one test PDF, replace existing S3 uploads and Upload rows."
    )

    def add_arguments(self, parser):
        mx = parser.add_mutually_exclusive_group(required=True)
        mx.add_argument("--stack-id", type=int, help="Process a single Stack by ID.")
        mx.add_argument("--all", action="store_true", help="Process all stacks with a file_link.")
        parser.add_argument("--max-images", type=int, default=8, help="Max image slots to look for (default 8).")
        parser.add_argument("--bucket", default=os.getenv("AWS_STORAGE_BUCKET_NAME", getattr(settings, "AWS_STORAGE_BUCKET_NAME", "")),
                            help="S3 bucket to upload to (defaults to env/settings AWS_STORAGE_BUCKET_NAME).")
        parser.add_argument("--region", default=os.getenv("AWS_S3_REGION_NAME", getattr(settings, "AWS_S3_REGION_NAME", "us-east-2")),
                            help="S3 region (default from env/settings).")
        parser.add_argument("--prefix", default="stacks", help="S3 prefix root (default 'stacks').")
        parser.add_argument("--dry-run", action="store_true", help="Show actions but don't write/delete.")
        parser.add_argument("--keep-existing", action="store_true", help="Do not delete existing uploads; only add new.")
        parser.add_argument("--public", action="store_true", help="Mark as public (NOT recommended if bucket is private).")

    def handle(self, *args, **opts):
        stack_id = opts.get("stack_id")
        do_all = opts.get("all")
        max_images = int(opts["max_images"])
        bucket = opts["bucket"]
        region = opts["region"]
        prefix_root = opts["prefix"].strip("/")
        dry_run = bool(opts["dry_run"])
        keep_existing = bool(opts["keep_existing"])
        mark_public = bool(opts["public"])

        if not bucket:
            raise CommandError("No bucket provided. Use --bucket or set AWS_STORAGE_BUCKET_NAME.")
        if not region:
            raise CommandError("No region provided. Use --region or set AWS_S3_REGION_NAME.")

        # AWS client
        session = boto3.Session(region_name=region)
        s3 = session.client("s3")

        # Google Drive service
        try:
            service = build_drive_service()
        except Exception as e:
            raise CommandError(f"Failed to initialize Google Drive service: {e}")

        # choose stacks
        if stack_id:
            stacks = Stack.objects.filter(id=stack_id)
        else:
            stacks = Stack.objects.exclude(file_link__isnull=True).exclude(file_link__exact="")

        total_processed = 0
        for s in stacks.iterator():
            folder_id = extract_folder_id(s.file_link or "")
            if not folder_id:
                self.stderr.write(self.style.WARNING(f"Stack {s.id} ({s.stack_key}) has no folder id; skipping."))
                continue

            self.stdout.write(self.style.MIGRATE_HEADING(f"▶ Stack {s.id} ({s.stack_key or s.stack_number})"))
            try:
                files = list_direct_files(service, folder_id)
            except HttpError as e:
                self.stderr.write(self.style.ERROR(f"Drive error on folder {folder_id}: {e}"))
                continue

            imgs_by_id, pdf_file = pick_images_and_pdf(files, max_images=max_images)

            # Show plan
            found_ids = sorted(imgs_by_id.keys())
            self.stdout.write(f"  Found images: {found_ids} / {max_images}")
            self.stdout.write(f"  Found PDF: {'yes' if pdf_file else 'no'}")

            # Existing uploads (images + test_pdf)
            existing_qs = s.uploads.filter(role__in=["image", "test_pdf"])
            existing = list(existing_qs)

            if existing and not keep_existing:
                # delete from S3 first
                to_delete = [{"Key": u.key} for u in existing if u.key and u.bucket == bucket]
                if to_delete and not dry_run:
                    # batch delete in chunks of 1000
                    for i in range(0, len(to_delete), 1000):
                        chunk = to_delete[i:i+1000]
                        try:
                            s3.delete_objects(Bucket=bucket, Delete={"Objects": chunk, "Quiet": True})
                        except ClientError as e:
                            self.stderr.write(self.style.WARNING(f"  ! S3 delete failed: {e}"))
                self.stdout.write(self.style.WARNING(f"  Cleared {len(to_delete)} S3 objects (bucket={bucket})."))
                if not dry_run:
                    existing_qs.delete()
                    self.stdout.write(self.style.SUCCESS("  Deleted existing Upload rows."))

            # Upload new images
            created_count = 0
            owner_ct = ContentType.objects.get_for_model(Stack)

            def upload_one(drive_meta: dict, role: str, key: str):
                nonlocal created_count
                name = drive_meta.get("name", "")
                file_id = drive_meta.get("id")
                mime = drive_meta.get("mimeType", "")
                size = int(drive_meta.get("size") or 0)
                # download
                content = download_drive_file(service, file_id) if not dry_run else b""
                # upload to S3
                if not dry_run:
                    extra = {"ContentType": mime}
                    if mark_public:
                        extra["ACL"] = "public-read"
                    s3.upload_fileobj(io.BytesIO(content), bucket, key, ExtraArgs=extra)
                # create Upload row
                if not dry_run:
                    Upload.objects.create(
                        owner_ct=owner_ct,
                        owner_id=s.id,
                        role=role,
                        bucket=bucket,
                        key=key,
                        region=region,
                        is_public=mark_public,
                        original_filename=name,
                        content_type=mime,
                        size_bytes=size or (len(content) if content else None),
                    )
                created_count += 1

            # build base prefix per stack
            stack_token = s.stack_key or (s.stack_number or f"id-{s.id}")
            base_prefix = f"{prefix_root}/{norm_slug(str(stack_token))}"

            # images by id
            for i in range(1, max_images + 1):
                meta = imgs_by_id.get(i)
                if not meta:
                    continue
                ext = ""
                name = meta.get("name") or ""
                if "." in name:
                    ext = "." + name.rsplit(".", 1)[-1].lower()
                key = f"{base_prefix}/images/{i:02d}-{norm_slug(name)}"
                upload_one(meta, "image", key)

            # test pdf
            if pdf_file:
                name = pdf_file.get("name") or "test.pdf"
                if not name.lower().endswith(".pdf"):
                    name = f"{name}.pdf"
                key = f"{base_prefix}/test/{norm_slug(name)}"
                upload_one(pdf_file, "test_pdf", key)

            self.stdout.write(self.style.SUCCESS(f"  Created {created_count} new uploads."))
            total_processed += 1

        self.stdout.write(self.style.SUCCESS(f"\nDone. Processed {total_processed} stack(s)."))
