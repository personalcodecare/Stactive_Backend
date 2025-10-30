# ops/models/uploads.py
from __future__ import annotations
import time
from typing import Dict, Optional
from django.db import models
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.db.models import Q
from django.core.cache import cache
import boto3
from botocore.config import Config

UPLOAD_ROLE = [
    ("image", "Image"),
    ("test_pdf", "Test / Analysis PDF"),
    ("contract_pdf", "Contract PDF"),
    ("doc", "Document"),
    ("other", "Other"),
]

# ---------- module-level S3 client cache (per-process) ----------
_S3_CLIENTS: Dict[str, "boto3.client"] = {}


def _get_s3_client(region: Optional[str] = None):
    """Reuse a single client per region (thread-safe)."""
    region = region or getattr(settings, "AWS_S3_REGION_NAME", "us-east-2")
    cli = _S3_CLIENTS.get(region)
    if cli is None:
        cfg = Config(max_pool_connections=50, retries={"max_attempts": 3})
        session = boto3.session.Session(region_name=region)
        cli = session.client("s3", config=cfg)
        _S3_CLIENTS[region] = cli
    return cli


class Upload(models.Model):
    id = models.BigAutoField(primary_key=True)
    owner_ct = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    owner_id = models.PositiveBigIntegerField()
    owner = GenericForeignKey("owner_ct", "owner_id")

    role = models.CharField(max_length=24, choices=UPLOAD_ROLE, default="other")

    bucket = models.CharField(max_length=63)
    key = models.CharField(max_length=1024)  # no leading slash
    region = models.CharField(max_length=32, blank=True)
    is_public = models.BooleanField(default=False)

    original_filename = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=127, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    etag = models.CharField(max_length=64, blank=True)

    object_url = models.URLField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["owner_ct", "owner_id"]),
            models.Index(fields=["role"]),
            models.Index(fields=["bucket", "key"]),
            models.Index(
                name="upl_owner_role_key_createdat",
                fields=["owner_ct", "owner_id", "role", "key", "-created_at"],
            ),
            models.Index(
                name="upl_owner_images_key_createdat",
                fields=["owner_ct", "owner_id", "key", "-created_at"],
                condition=Q(role="image"),
            ),
            models.Index(
                name="upl_owner_testpdf",
                fields=["owner_ct", "owner_id"],
                condition=Q(role="test_pdf"),
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["owner_ct", "owner_id", "role"],
                condition=Q(role="test_pdf"),
                name="unique_test_pdf_per_owner",
            ),
            models.CheckConstraint(
                check=~Q(key__startswith="/"),
                name="upload_key_no_leading_slash",
            ),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.role} · {self.original_filename or self.key.rsplit('/', 1)[-1]}"

    # ---------- URL helpers ----------
    def s3_url(self) -> str:
        region = self.region or getattr(settings, "AWS_S3_REGION_NAME", "us-east-2")
        return f"https://{self.bucket}.s3.{region}.amazonaws.com/{self.key}"

    def public_url(
        self,
        expires: int = 3600,
        *,
        bucket_seconds: Optional[int] = None,
        cache_alias: str = "default",
    ) -> str:
        """
        Build a public (or presigned) URL.
        - If object is public -> return canonical URL.
        - If not public -> generate a presigned URL.
        """
        if self.is_public:
            return self.object_url or self.s3_url()

        region = self.region or getattr(settings, "AWS_S3_REGION_NAME", "us-east-2")

        # Cached presigned URL (time-bucketed)
        if bucket_seconds and bucket_seconds > 0:
            now = int(time.time())
            exp_at = ((now // bucket_seconds) + 1) * bucket_seconds
            ttl = max(60, exp_at - now)
            cache_key = f"upl:{self.bucket}:{self.key}:b{bucket_seconds}"
            cached = cache.get(cache_key)
            if cached:
                return cached

            client = _get_s3_client(region)
            url = client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": self.key},
                ExpiresIn=ttl,
            )
            cache.set(cache_key, url, ttl - 5)
            return url

        # Standard presign
        client = _get_s3_client(region)
        return client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": self.key},
            ExpiresIn=expires,
        )

    # ---------- Serializer-safe properties ----------
    @property
    def s3_url_property(self) -> str:
        """Safe property version for serializer use."""
        try:
            return self.s3_url()
        except Exception:
            return ""

    @property
    def public_url_property(self) -> str:
        """Return a public or presigned URL for serialization."""
        try:
            return self.public_url()
        except Exception:
            return ""
