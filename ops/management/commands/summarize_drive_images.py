import csv
import os
import re
from typing import Optional, Dict, List

from django.core.management.base import BaseCommand, CommandError

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.service_account import Credentials as ServiceAccountCredentials

import time

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FOLDER_MIME = "application/vnd.google-apps.folder"

# ---------- helpers ----------
def bytes_to_mb(b: int) -> float:
    return b / (1024.0 * 1024.0)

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

def list_immediate_files(service, folder_id: str, page_size: int = 1000,
                         retries: int = 1, retry_wait: float = 2.0,
                         logger=None) -> List[dict]:
    """
    List only direct children files (no recursion).
    On error, retries limited transient statuses; otherwise logs and returns [].
    """
    q = (
        f"'{folder_id}' in parents and "
        f"mimeType != '{FOLDER_MIME}' and trashed = false"
    )
    fields = "nextPageToken, files(id,name,mimeType,size)"
    page_token = None
    files: List[dict] = []

    while True:
        try:
            resp = (
                service.files()
                .list(
                    q=q,
                    fields=fields,
                    pageSize=page_size,
                    pageToken=page_token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
        except HttpError as e:
            status = getattr(e.resp, "status", None)
            # Retry quota/timeouts/etc once; skip for 4xx like 404/400
            if retries > 0 and status in (403, 429, 500, 503):
                if logger:
                    logger(f"Drive list transient error {status}; retrying in {retry_wait}s…")
                time.sleep(retry_wait)
                retries -= 1
                continue
            if logger:
                logger(f"Drive list error for folder {folder_id}: {e}")
            return []  # ← skip this folder gracefully
        except Exception as e:
            if logger:
                logger(f"Unexpected error for folder {folder_id}: {e}")
            return []

        files.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return files

_img_id_regex = re.compile(r"(?i)\bimage\b[\s_#-]*([0-9]{1,3})")

def extract_image_id_from_name(name: str) -> Optional[int]:
    """
    Matches: Image 1, IMAGE #2, image_3, Image-4, etc.
    Returns int id or None.
    """
    if not name:
        return None
    m = _img_id_regex.search(name)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None

# ---------- command ----------
class Command(BaseCommand):
    help = (
        "For each CSV row (with a 'File Link' Drive folder), list immediate files, "
        "pick those whose name contains 'Image {id}', and summarize sizes. "
        "No recursion."
    )

    def add_arguments(self, parser):
        parser.add_argument("--csv", required=True, help="Input CSV path.")
        parser.add_argument("--out", required=True, help="Output CSV path.")
        parser.add_argument("--max-id", type=int, default=8, help="Max Image {id} to collect (default: 8).")
        parser.add_argument("--allow-pdfs", action="store_true", help="Also accept PDFs.")
        parser.add_argument("--log-each-line", action="store_true", help="Log a one-line summary per row.")

    def handle(self, *args, **opts):
        in_path = opts["csv"]
        out_path = opts["out"]
        max_id = int(opts.get("max_id") or 8)
        allow_pdfs = bool(opts.get("allow_pdfs"))
        log_each = bool(opts.get("log_each_line"))

        if not os.path.exists(in_path):
            raise CommandError(f"CSV not found: {in_path}")

        service = build_drive_service()

        with open(in_path, "r", encoding="utf-8-sig", newline="") as fin:
            reader = csv.DictReader(fin)
            fieldnames_in = reader.fieldnames or []

            if "File Link" not in fieldnames_in:
                raise CommandError("Input CSV must contain a 'File Link' column.")

            # Build output header: keep all input cols, add per Image{id} columns, then totals.
            out_fieldnames = list(fieldnames_in)
            for i in range(1, max_id + 1):
                out_fieldnames += [
                    f"Image {i} Name",
                    f"Image {i} Bytes",
                    f"Image {i} MB",
                    f"Image {i} MimeType",
                    f"Image {i} ViewUrl",
                ]
            out_fieldnames += [
                "Row Total Bytes",
                "Row Total MB",
                "Found Count",
                "Missing Count",
                "Missing IDs",
                "Folder File Count",
            ]

            rows_out: List[dict] = []
            grand_bytes = 0
            found_total = 0
            missing_total = 0

            for idx, row in enumerate(reader, start=1):
                folder_link = row.get("File Link", "")
                folder_id = extract_folder_id(folder_link)

                # Initialize per-id slots
                id_map: Dict[int, dict] = {}  # id -> file meta
                for i in range(1, max_id + 1):
                    row[f"Image {i} Name"] = ""
                    row[f"Image {i} Bytes"] = ""
                    row[f"Image {i} MB"] = ""
                    row[f"Image {i} MimeType"] = ""
                    row[f"Image {i} ViewUrl"] = ""

                folder_files: List[dict] = []
                if folder_id:
                    # per-folder try/catch via logger + internal handling
                    folder_files = list_immediate_files(
                        service,
                        folder_id,
                        logger=lambda msg: self.stderr.write(f"[row {idx}] {msg}")
                    )
                else:
                    self.stderr.write(f"[row {idx}] No folder id in 'File Link'")

                # Filter by mime (images + optional pdfs)
                def is_allowed(mime: str) -> bool:
                    if not mime:
                        return False
                    if mime.startswith("image/"):
                        return True
                    if allow_pdfs and mime == "application/pdf":
                        return True
                    return False

                # Choose the "best" file for a given id if duplicates exist:
                # pick the largest size.
                for f in folder_files:
                    mime = f.get("mimeType", "")
                    if not is_allowed(mime):
                        continue
                    fid = extract_image_id_from_name(f.get("name", ""))
                    if fid is None or not (1 <= fid <= max_id):
                        continue
                    size = int(f.get("size") or 0)
                    prev = id_map.get(fid)
                    if (prev is None) or (size > int(prev.get("size") or 0)):
                        id_map[fid] = f

                row_total = 0
                found_ids: List[int] = []
                missing_ids: List[int] = []

                for i in range(1, max_id + 1):
                    meta = id_map.get(i)
                    if not meta:
                        missing_ids.append(i)
                        continue
                    size = int(meta.get("size") or 0)
                    row[f"Image {i} Name"] = meta.get("name", "")
                    row[f"Image {i} Bytes"] = size
                    row[f"Image {i} MB"] = f"{bytes_to_mb(size):.2f}"
                    row[f"Image {i} MimeType"] = meta.get("mimeType", "")
                    row[f"Image {i} ViewUrl"] = f"https://drive.google.com/file/d/{meta.get('id')}/view"
                    row_total += size
                    found_ids.append(i)

                row["Row Total Bytes"] = row_total
                row["Row Total MB"] = f"{bytes_to_mb(row_total):.2f}"
                row["Found Count"] = len(found_ids)
                row["Missing Count"] = len(missing_ids)
                row["Missing IDs"] = ", ".join(map(str, missing_ids)) if missing_ids else ""
                row["Folder File Count"] = len(folder_files)

                grand_bytes += row_total
                found_total += len(found_ids)
                missing_total += len(missing_ids)

                rows_out.append(row)

                if log_each:
                    self.stdout.write(
                        f"[{idx}] folder_id={folder_id or 'N/A'} "
                        f"files={len(folder_files)} found_ids={found_ids} "
                        f"row_total={row_total} bytes"
                    )

        # Write output CSV (+ summary row)
        with open(out_path, "w", encoding="utf-8", newline="") as fout:
            writer = csv.DictWriter(fout, fieldnames=out_fieldnames)
            writer.writeheader()
            for r in rows_out:
                writer.writerow(r)
            summary = {k: "" for k in out_fieldnames}
            summary[next(iter(out_fieldnames))] = "SUMMARY"
            summary["Row Total Bytes"] = grand_bytes
            summary["Row Total MB"] = f"{bytes_to_mb(grand_bytes):.2f}"
            summary["Found Count"] = found_total
            summary["Missing Count"] = missing_total
            writer.writerow(summary)

        self.stdout.write(self.style.SUCCESS(f"Wrote: {out_path}"))
