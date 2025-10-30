# ops/api/serializers/upload_serializer.py
from rest_framework import serializers
from django.conf import settings
from ops.models import Upload


class UploadSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    public_url = serializers.SerializerMethodField()
    s3_url = serializers.SerializerMethodField()

    class Meta:
        model = Upload
        fields = [
            "id",
            "role",
            "original_filename",
            "content_type",
            "size_bytes",
            "bucket",
            "key",
            "region",
            "is_public",
            "object_url",
            "created_at",
            "url",           # presigned or public (main access URL)
            "public_url",    # canonical or presigned copy
            "s3_url",        # direct S3 URL (not signed)
        ]

    def get_url(self, obj: Upload) -> str | None:
        """
        Returns the primary access URL.
        - If public, returns object_url or s3_url
        - Else, returns presigned S3 URL (cached per request)
        """
        if obj.is_public:
            return obj.object_url or obj.s3_url()

        if self.context.get("no_sign") is True:
            return None

        request = self.context.get("request")
        include_signed = True
        expires = 3600
        bucket_seconds = getattr(settings, "UPLOADS_SIGN_BUCKET_SECONDS", 300)

        if request:
            qp = request.query_params
            include_signed = qp.get("signed", "1").lower() not in {"0", "false", "no"}
            try:
                expires = int(qp.get("expires", str(expires)))
            except ValueError:
                pass
            try:
                bucket_seconds = int(qp.get("sign_bucket", str(bucket_seconds)))
            except ValueError:
                pass

        if not include_signed:
            return None

        req_cache = self.context.setdefault("_signed_cache", {})
        cache_key = (obj.bucket, obj.key, bucket_seconds, expires)
        if cache_key in req_cache:
            return req_cache[cache_key]

        try:
            url = obj.public_url(
                expires=expires,
                bucket_seconds=(
                    bucket_seconds if bucket_seconds and bucket_seconds > 0 else None
                ),
            )
        except Exception:
            url = None

        if url:
            req_cache[cache_key] = url
        return url

    def get_public_url(self, obj: Upload) -> str | None:
        """
        Always returns a stable public or presigned URL (no context needed).
        Used mainly by the frontend for PDFs/images.
        """
        try:
            return obj.public_url()
        except Exception:
            return None

    def get_s3_url(self, obj: Upload) -> str | None:
        """Direct static S3 bucket path (not presigned)."""
        try:
            return obj.s3_url()
        except Exception:
            return None
