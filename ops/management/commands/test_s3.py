# ops/api/management/commands/test_s3.py
from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

import os
import uuid
import time
import boto3

from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    NoRegionError,
    EndpointConnectionError,
)

try:
    import requests  # optional, for live HTTP check of the presigned URL
except Exception:  # pragma: no cover
    requests = None


class Command(BaseCommand):
    help = "Smoke-test AWS S3 credentials by listing bucket, uploading a test object, presigning a URL, and (optionally) deleting the object."

    def add_arguments(self, parser):
        parser.add_argument(
            "--bucket",
            default=os.getenv("AWS_STORAGE_BUCKET_NAME", getattr(settings, "AWS_STORAGE_BUCKET_NAME", None)),
            help="S3 bucket name (defaults to env/settings AWS_STORAGE_BUCKET_NAME)",
        )
        parser.add_argument(
            "--region",
            default=os.getenv("AWS_S3_REGION_NAME", os.getenv("AWS_DEFAULT_REGION", None)),
            help="AWS region (defaults to env AWS_S3_REGION_NAME or AWS_DEFAULT_REGION)",
        )
        parser.add_argument(
            "--prefix",
            default="diagnostics",
            help="Key prefix for the test object (default: diagnostics)",
        )
        parser.add_argument(
            "--kms-key-id",
            default=os.getenv("AWS_S3_KMS_KEY_ID", getattr(settings, "AWS_S3_KMS_KEY_ID", "")),
            help="KMS Key ID/ARN to use for SSE-KMS (optional)",
        )
        parser.add_argument(
            "--public",
            action="store_true",
            help="Attempt ACL public-read on upload (NOT recommended; may fail if block public access).",
        )
        parser.add_argument(
            "--keep",
            action="store_true",
            help="Keep the uploaded object (default: delete after test).",
        )
        parser.add_argument(
            "--size",
            type=int,
            default=128,
            help="Size in bytes of the test payload (default: 128).",
        )
        parser.add_argument(
            "--http-check",
            action="store_true",
            help="If requests is installed, GET the presigned URL and print status.",
        )
        parser.add_argument(
            "--expires",
            type=int,
            default=300,
            help="Presigned URL expiry in seconds (default: 300).",
        )

    def handle(self, *args, **opts):
        bucket = opts["bucket"]
        region = opts["region"]
        prefix = opts["prefix"].strip("/")

        if not bucket:
            raise CommandError("Bucket not provided. Use --bucket or set AWS_STORAGE_BUCKET_NAME.")
        if not region:
            raise CommandError("Region not provided. Use --region or set AWS_S3_REGION_NAME / AWS_DEFAULT_REGION.")

        # --- NEW: read credentials from env/settings (optional) ---
        access_key = os.getenv("AWS_ACCESS_KEY_ID", getattr(settings, "AWS_ACCESS_KEY_ID", ""))
        secret_key = os.getenv("AWS_SECRET_ACCESS_KEY", getattr(settings, "AWS_SECRET_ACCESS_KEY", ""))

        self.stdout.write(self.style.MIGRATE_HEADING("▶ S3 credentials test"))
        self.stdout.write(f"  Bucket: {bucket}")
        self.stdout.write(f"  Region: {region}")

        if access_key and secret_key:
            masked = f"{access_key[:4]}…{access_key[-4:]}" if len(access_key) >= 8 else "****"
            self.stdout.write(f"  Using explicit creds from env/settings: {masked}")
            session = boto3.Session(
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name=region,
            )
        else:
            profile = os.getenv("AWS_PROFILE")
            if profile:
                self.stdout.write(f"  Using AWS profile: {profile}")
                session = boto3.Session(profile_name=profile, region_name=region)
            else:
                self.stdout.write("  Using default AWS credential chain (env/profile/SSO/instance role).")
                session = boto3.Session(region_name=region)

        # 1) Verify caller identity
        try:
            sts = session.client("sts")
            ident = sts.get_caller_identity()
            self.stdout.write(
                self.style.SUCCESS(f"  ✓ STS identity: Account={ident.get('Account')} ARN={ident.get('Arn')}")
            )
        except (NoCredentialsError, NoRegionError) as e:
            raise CommandError(f"AWS credentials/region not configured: {e}")
        except ClientError as e:
            raise CommandError(f"STS get_caller_identity failed: {e}")

        # 2) Head the bucket
        try:
            s3 = session.client("s3")
            s3.head_bucket(Bucket=bucket)
            self.stdout.write(self.style.SUCCESS("  ✓ HeadBucket succeeded (bucket exists & you can access it)"))
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            msg = f"HeadBucket failed: {code} - {e}"
            if code in {"403", "AccessDenied"}:
                msg += " (Access denied. Check IAM policy & bucket policy.)"
            elif code in {"404", "NoSuchBucket"}:
                msg += " (Bucket not found in this account/region.)"
            raise CommandError(msg)
        except EndpointConnectionError as e:
            raise CommandError(f"Region/endpoint error: {e}")

        # 3) Upload a tiny test object
        ts = time.strftime("%Y-%m-%d")
        key = f"{prefix}/{ts}/{uuid.uuid4()}.txt"
        body = (f"S3 diagnostics at {time.strftime('%Y-%m-%d %H:%M:%S')}Z\nBucket={bucket}\nKey={key}\n").encode()
        if len(body) < opts["size"]:
            body += b"x" * (opts["size"] - len(body))

        extra = {"ContentType": "text/plain"}
        if opts["kms_key_id"]:
            extra["ServerSideEncryption"] = "aws:kms"
            extra["SSEKMSKeyId"] = opts["kms_key_id"]
        if opts["public"]:
            extra["ACL"] = "public-read"

        self.stdout.write(f"  Uploading s3://{bucket}/{key} …")
        try:
            s3.put_object(Bucket=bucket, Key=key, Body=body, **extra)
            self.stdout.write(self.style.SUCCESS("  ✓ PutObject succeeded"))
        except ClientError as e:
            msg = f"PutObject failed: {e}"
            if "AccessDenied" in str(e):
                msg += " (Check s3:PutObject and kms:Encrypt permissions if using KMS.)"
            raise CommandError(msg)

        # 4) Head the object
        try:
            s3.head_object(Bucket=bucket, Key=key)
            self.stdout.write(self.style.SUCCESS("  ✓ HeadObject succeeded"))
        except ClientError as e:
            raise CommandError(f"HeadObject failed: {e}")

        # 5) Presign a download URL
        try:
            presigned = s3.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=opts["expires"]
            )
            self.stdout.write(self.style.SUCCESS("  ✓ Generated presigned GET URL"))
            self.stdout.write(f"  Presigned URL (valid {opts['expires']}s):\n    {presigned}")
        except ClientError as e:
            raise CommandError(f"generate_presigned_url failed: {e}")

        # Optional HTTP check
        if opts["http_check"]:
            if requests is None:
                self.stdout.write(self.style.WARNING("  (requests not installed; skipping HTTP check)"))
            else:
                self.stdout.write("  Fetching presigned URL …")
                try:
                    r = requests.get(presigned, timeout=15)
                    if r.ok:
                        self.stdout.write(self.style.SUCCESS(f"  ✓ HTTP GET {r.status_code} ({len(r.content)} bytes)"))
                    else:
                        self.stdout.write(self.style.WARNING(f"  ! HTTP GET {r.status_code}"))
                except Exception as e:
                    self.stdout.write(self.style.WARNING(f"  ! HTTP GET failed: {e}"))

        # 6) Clean up
        if not opts["keep"]:
            try:
                s3.delete_object(Bucket=bucket, Key=key)
                self.stdout.write(self.style.SUCCESS("  ✓ Deleted test object"))
            except ClientError as e:
                self.stdout.write(self.style.WARNING(f"  ! DeleteObject failed (you can remove manually): {e}"))
        else:
            self.stdout.write(self.style.WARNING("  (Keeping test object as requested: --keep)"))

        self.stdout.write(self.style.SUCCESS("\nAll done — S3 credentials look good!"))
