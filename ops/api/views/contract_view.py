# ops/api/views/contract_view.py
from __future__ import annotations
from django.core.exceptions import ValidationError
from rest_framework import viewsets, permissions, decorators, response, status

from ops.models import Contract
from ops.api.serializers.contract_serializer import (
    ContractReadSerializer,
    ContractBuildSerializer,
    ContractListSerializer,
)
from ops.services.contracting import create_contract_from_selection_by_ids
from rest_framework.pagination import PageNumberPagination

from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from django.db.models import Count, Exists, OuterRef, Prefetch

from django.contrib.contenttypes.models import ContentType

from ops.models import Contract, ContractLine, Upload
from ops.api.serializers.contract_serializer import (
    ContractListSerializer,
    ContractReadSerializer,  # detail serializer
)

from django.conf import settings
import uuid
from django.template.loader import render_to_string
import subprocess
import boto3
from botocore.exceptions import ClientError
import datetime as dt
import io


def _norm_slug(value: str) -> str:
    # minimal, ASCII-only, URL-safe
    import re, unicodedata

    value = (
        unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    )
    value = re.sub(r"[^\w.\-]+", "-", value).strip("-")
    return re.sub(r"-{2,}", "-", value) or "file"


class ContractPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


UPLOAD_ONLY_FIELDS = (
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
)


class ContractViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    queryset = Contract.objects.select_related("farmer").prefetch_related(
        "lines", "uploads"
    )
    pagination_class = ContractPagination
    serializer_class = ContractReadSerializer
    lookup_field = "pk"

    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = {
        "status": ["exact"],
        "farmer": ["exact"],
        "date": ["exact", "gte", "lte"],
        "contract_key": ["exact"],
    }
    search_fields = [
        "contract_key",
        "seller_name",
        "remarks",
        "farmer__name",
        "lines__stack_number",
        "lines__commodity",
    ]
    ordering_fields = [
        "id",
        "date",
        "contract_key",
        "total_bales",
        "total_approx_tons",
        "status",
    ]
    ordering = ["-date", "-id"]

    def get_serializer_class(self):
        return (
            ContractListSerializer if self.action == "list" else ContractReadSerializer
        )

    def get_queryset(self):
        base = Contract.objects.select_related("farmer")

        if self.action == "list":
            # Lightweight list: annotate counts, pdf flag, avoid heavy prefetches
            return base.annotate(
                lines_count=Count("lines", distinct=True),
                has_pdf=Exists(
                    Upload.objects.only("id").filter(
                        role="contract_pdf", contract__pk=OuterRef("pk")
                    )
                ),
            ).order_by("-date", "-id")

        # Detail: prefetch lines with their related objects; prefetch uploads needed by your UploadSerializer
        lines_qs = ContractLine.objects.select_related("product", "stack").order_by(
            "id"
        )
        uploads_qs = Upload.objects.only(*UPLOAD_ONLY_FIELDS).order_by(
            "key", "-created_at"
        )
        return base.prefetch_related(
            Prefetch("lines", queryset=lines_qs),
            Prefetch("uploads", queryset=uploads_qs, to_attr="prefetched_uploads"),
        ).order_by("-date", "-id")

    @decorators.action(methods=["post"], detail=False, url_path="build")
    def build(self, request):
        """
        POST /api/contracts/build/
        Body supports either:
          - stack_ids: [int, ...]
          - stacks: [{stack_id, price_per_ton?, freight?, remarks?}, ...]
        Optional:
          farmer_id, default_price_per_ton, default_freight, remarks, date, status, pdf_upload_id
        """
        ser = ContractBuildSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = ser.validated_data

        # Extract IDs and per-line overrides
        if payload.get("stacks"):
            requested = payload["stacks"]
            stack_ids = [it["stack_id"] for it in requested]
            per_line = {
                it["stack_id"]: {
                    "price_per_ton": it.get("price_per_ton"),
                    "freight": it.get("freight"),
                }
                for it in requested
            }
        else:
            stack_ids = payload["stack_ids"]
            per_line = {}

        try:
            contract = create_contract_from_selection_by_ids(
                stack_ids=stack_ids,
                remarks=payload.get("remarks") or "",
                status=payload.get("status") or "draft",
                date=payload.get("date"),
                default_price_per_ton=payload.get("default_price_per_ton"),
                default_freight=payload.get("default_freight"),
                per_line=per_line,
                attach_upload_id=payload.get("pdf_upload_id"),
                stamp_stacks=True,
                forbid_duplicate=False,  # set True to block re-using stacks
                expected_farmer_id=payload.get("farmer_id"),
            )
        except ValidationError as e:
            return response.Response(
                {"detail": e.message}, status=status.HTTP_400_BAD_REQUEST
            )

        out = ContractReadSerializer(contract, context=self.get_serializer_context())
        return response.Response(out.data, status=status.HTTP_201_CREATED)

    @decorators.action(methods=["post"], detail=True, url_path="pdf")
    def generate_pdf(self, request, pk=None):
        """
        Generate (or regenerate) the contract PDF:
          1) Render HTML with contract + lines (pdf/contract_detail.html)
          2) Convert via wkhtmltopdf
          3) Upload to S3 under contracts/<contract_key|id>/...
          4) Delete prior contract_pdf objects from S3 + DB
          5) Create Upload row (role=contract_pdf, owner=Contract via GenericRelation)
          6) Return UploadBase payload (url, filename, size, uploaded_at, metadata)
        """
        # --- fetch contract + lines + uploads
        contract = (
            Contract.objects.select_related("farmer")
            .prefetch_related(
                Prefetch(
                    "lines",
                    queryset=ContractLine.objects.select_related(
                        "product", "stack"
                    ).order_by("id"),
                ),
                Prefetch("uploads", queryset=Upload.objects.only(*UPLOAD_ONLY_FIELDS)),
            )
            .get(pk=pk)
        )
        lines = list(contract.lines.all())

        # --- render HTML
        html = render_to_string(
            "pdf/contract_detail.html",
            {
                "contract": contract,
                "lines": lines,
                "logo_url": getattr(settings, "STACTIVE_EMAIL_LOGO_URL", ""),
                "site_url": getattr(settings, "STACTIVE_SITE_URL", ""),
            },
        )

        # --- run wkhtmltopdf
        wk_cmd = getattr(settings, "WKHTMLTOPDF_CMD", "wkhtmltopdf")
        try:
            proc = subprocess.run(
                [
                    wk_cmd,
                    "--quiet",
                    "--encoding",
                    "utf-8",
                    "--margin-top",
                    "12mm",
                    "--margin-bottom",
                    "12mm",
                    "--margin-left",
                    "10mm",
                    "--margin-right",
                    "10mm",
                    "-",
                    "-",  # stdin → stdout
                ],
                input=html.encode("utf-8"),
                capture_output=True,
                check=False,
            )
        except FileNotFoundError:
            return response.Response(
                {"detail": "wkhtmltopdf not found. Set settings.WKHTMLTOPDF_CMD."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if proc.returncode != 0:
            err = (proc.stderr or b"").decode("utf-8", "ignore")
            return response.Response(
                {"detail": "PDF generation failed", "stderr": err[:600]},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        pdf_bytes = proc.stdout
        if not pdf_bytes:
            return response.Response(
                {"detail": "Empty PDF output from wkhtmltopdf."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        size_bytes = len(pdf_bytes)

        # --- S3 target (mirror your command’s env/setting names)
        bucket = getattr(settings, "AWS_STORAGE_BUCKET_NAME", None) or getattr(
            settings, "AWS_UPLOADS_BUCKET", None
        )
        region = getattr(settings, "AWS_S3_REGION_NAME", None) or getattr(
            settings, "AWS_REGION", "us-east-2"
        )
        if not bucket:
            return response.Response(
                {
                    "detail": "No bucket configured (AWS_STORAGE_BUCKET_NAME/AWS_UPLOADS_BUCKET)."
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        is_public = bool(getattr(settings, "UPLOADS_PUBLIC", False))
        prefix_root = "contracts"
        session = boto3.Session(region_name=region)
        s3 = session.client("s3")

        # Build a stable, human-ish prefix per contract
        token = contract.contract_key or f"id-{contract.id}"
        base_prefix = f"{prefix_root}/{_norm_slug(str(token))}"
        now = dt.datetime.utcnow()
        filename = f"Contract-{token}.pdf"
        key = (
            f"{base_prefix}/{now.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}.pdf"
        )

        extra = {"ContentType": "application/pdf"}
        if is_public:
            extra["ACL"] = "public-read"

        try:
            s3.upload_fileobj(io.BytesIO(pdf_bytes), bucket, key, ExtraArgs=extra)
        except ClientError as e:
            return response.Response(
                {"detail": "Upload to S3 failed", "error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Produce a usable URL
        if is_public:
            object_url = f"https://{bucket}.s3.{region}.amazonaws.com/{key}"
        else:
            # Either persist a short-lived presigned URL OR store the key and sign on-demand elsewhere.
            # Here we persist a 7-day URL for immediate use.
            object_url = s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket, "Key": key},
                ExpiresIn=60 * 60 * 24 * 7,
            )

        # --- delete prior PDFs (S3 + DB)
        contract_ct = ContentType.objects.get_for_model(Contract)
        prior_qs = Upload.objects.filter(
            role="contract_pdf", owner_ct=contract_ct, owner_id=contract.id
        ).only("bucket", "key", "id")

        to_delete = []
        for u in prior_qs:
            # Best-effort S3 delete (only same bucket)
            if u.bucket == bucket and u.key:
                to_delete.append({"Key": u.key})

        # Delete S3 in batches
        for i in range(0, len(to_delete), 1000):
            try:
                s3.delete_objects(
                    Bucket=bucket,
                    Delete={"Objects": to_delete[i : i + 1000], "Quiet": True},
                )
            except ClientError:
                # non-fatal; continue
                pass

        # Remove Upload rows
        prior_qs.delete()

        # --- create Upload row (GenericRelation owner = Contract)
        upload = Upload.objects.create(
            owner_ct=contract_ct,
            owner_id=contract.id,
            role="contract_pdf",
            bucket=bucket,
            key=key,
            region=region,
            is_public=is_public,
            original_filename=filename,
            content_type="application/pdf",
            size_bytes=size_bytes,
            object_url=object_url,  # set if your model persists it; safe if you expose it via serializer
        )

        # --- respond as UploadBase (frontend expects this)
        payload = {
            "id": upload.id,
            "url": upload.object_url,
            "filename": upload.original_filename,
            "content_type": upload.content_type,
            "size": upload.size_bytes,
            "uploaded_at": upload.created_at,
            "metadata": {
                "bucket": upload.bucket,
                "key": upload.key,
                "region": upload.region,
                "is_public": upload.is_public,
                "role": upload.role,
            },
        }
        return response.Response(payload, status=status.HTTP_201_CREATED)
