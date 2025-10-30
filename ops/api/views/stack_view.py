# ops/api/views/stack_view.py
from django.db.models import Count, Q, Exists, OuterRef, Prefetch
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django_filters.rest_framework import DjangoFilterBackend
from django_filters import rest_framework as filters
from rest_framework.filters import SearchFilter, OrderingFilter

from ops.models import Stack, Upload, Contract
from ops.api.serializers.stack_serializer import (
    StackListSerializer,
    StackDetailSerializer,
    StackImagesSerializer,
)
from ops.services.emailing import (
    send_stack_to_user,
    send_stack_to_office,
    expand_office_recipients,
)
from ops.services.smsing import send_sms_stack, send_sms_stack_coords
from django.conf import settings


class DefaultPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 5000  # Increased to support loading all stacks for dropdowns


# Columns needed by UploadSerializer + ordering keys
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


class CommaNumberFilter(filters.CharFilter):
    """Custom filter that handles status filtering by number prefix (e.g., "3" matches "3:In Process", "3:not purchased")."""
    
    def filter(self, qs, value):
        if not value:
            return qs
        
        # Split comma-separated values and strip whitespace
        values = [v.strip() for v in value.split(',') if v.strip()]
        if not values:
            return qs
        
        # Create Q objects for each number prefix
        q_objects = Q()
        for val in values:
            # Match status fields that start with the number followed by ":"
            q_objects |= Q(**{f"{self.field_name}__startswith": f"{val}:"})
        
        return qs.filter(q_objects)


class StackFilterSet(filters.FilterSet):
    """Custom FilterSet to handle status filtering by number prefix."""
    
    status = CommaNumberFilter()
    
    class Meta:
        model = Stack
        fields = {
            "id": ["exact", "gte", "lte"],  # Allow ID range filtering
            "grade": ["exact"],
            "product": ["exact"],
            "farmer": ["exact"],
            "product_key": ["exact"],
            "farmer_key": ["exact"],
            "cut_year": ["exact"],
            "cutting": ["exact"],
            "bale_type": ["exact"],
            "tarp_details": ["exact"],
            "gmo_seed": ["exact"],
            "purchase_date": ["exact", "gte", "lte"],
            "price": ["gte", "lte"],
            "bale_count": ["gte", "lte"],
            "est_abw": ["gte", "lte"],
            "trigger": ["exact"],
            "date_stamp": ["exact", "gte", "lte"],
        }


class StackViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = DefaultPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = StackFilterSet

    search_fields = [
        "stack_number",
        "field_name",
        "grade",
        "product_key",
        "farmer_key",
        "contract",
        "contract_remarks",
        "buyers",
        "stack_notes",
        "=id",
    ]

    ordering_fields = [
        "id",
        "status",
        "stack_number",
        "grade",
        "purchase_date",
        "date_stamp",
        "bale_count",
        "est_abw",
        "price",
        "stack_freight",
    ]

    def get_serializer_class(self):
        return StackListSerializer if self.action == "list" else StackDetailSerializer

    def get_queryset(self):
        base = Stack.objects.select_related("product", "farmer").order_by("-id")

        if self.action == "list":
            return base.defer("contract_remarks", "stack_notes").annotate(
                images_count=Count(
                    "uploads", filter=Q(uploads__role="image"), distinct=True
                ),
                has_test_pdf=Exists(
                    Upload.objects.filter(role="test_pdf", stack__pk=OuterRef("pk"))
                ),
            )

        # DETAIL: uploads + contracts (no lines)
        upload_qs = (
            Upload.objects.only(*UPLOAD_ONLY_FIELDS)
            .filter(role__in=["image", "test_pdf"])
            .order_by("key", "-created_at")
        )
        contracts_qs = Contract.objects.only(
            "id", "contract_key", "status", "date", "total_bales", "total_approx_tons"
        ).order_by("-date", "-id")

        return base.prefetch_related(
            Prefetch("uploads", queryset=upload_qs, to_attr="prefetched_uploads"),
            Prefetch(
                "contracts", queryset=contracts_qs, to_attr="prefetched_contracts"
            ),
        )

    @action(
        detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated]
    )
    def set_latlon(self, request, pk=None):
        stack = self.get_object()
        latlon = (request.data or {}).get("latlon")
        if not latlon:
            return Response({"detail": "latlon is required"}, status=400)
        stack.set_latlon_from_string(latlon)
        stack.save(update_fields=["lat", "lon"])
        return Response(self.get_serializer(stack).data)

    @action(
        detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated]
    )
    def email_to_buyer(self, request, pk=None):
        stack = self.get_object()
        try:
            send_stack_to_user(stack, request.user, request=request)
        except ValueError as e:
            return Response({"detail": str(e)}, status=400)
        return Response({"detail": "Email sent."}, status=200)

    @action(
        detail=True,
        methods=["get"],
        url_path="images",
        permission_classes=[],
    )
    def images(self, request, pk=None):
        stack = (
            self.get_queryset()
            .prefetch_related(
                Prefetch(
                    "uploads",
                    queryset=Upload.objects.only(*UPLOAD_ONLY_FIELDS)
                    .filter(role__in=["image", "test_pdf"])
                    .order_by("key", "-created_at"),
                )
            )
            .get(pk=pk)
        )
        ser = StackImagesSerializer(stack, context=self.get_serializer_context())
        return Response(ser.data)

    @action(
        detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated]
    )
    def email_to_office(self, request, pk=None):
        """
        POST /api/stacks/{id}/email_to_office/
        Sends to recipients defined by settings.STACK_OFFICE_RECIPIENTS,
        which may include the current user via the {user} token.
        """
        stack = self.get_object()

        user_email = getattr(request.user, "email", None)
        spec = getattr(settings, "STACK_OFFICE_RECIPIENTS", "")
        recipients = expand_office_recipients(spec, user_email)

        if not recipients:
            return Response({"detail": "No recipients configured."}, status=400)

        try:
            send_stack_to_office(stack, recipients, request=request)
        except ValueError as e:
            return Response({"detail": str(e)}, status=400)

        return Response({"detail": "Email sent.", "recipients": recipients}, status=200)

    @action(
        detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated]
    )
    def sms_to_office(self, request, pk=None):
        """
        POST /api/stacks/{id}/sms_to_office/
        Body (optional): {"extra_recipients": ["+15551230003", "+15551230004"]}
        """
        stack = self.get_object()
        extra = (
            request.data.get("extra_recipients")
            if isinstance(request.data, dict)
            else None
        )
        if isinstance(extra, str):
            extra = [p.strip() for p in extra.replace(";", ",").split(",") if p.strip()]
        try:
            sids, failures = send_sms_stack(stack, extra_recipients=extra)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"detail": "SMS sent", "sids": sids, "failures": failures})

    @action(
        detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated]
    )
    def sms_coords_to_office(self, request, pk=None):
        """
        POST /api/stacks/{id}/sms_coords_to_office/
        Body (optional): {"extra_recipients": ["+15551230003", "+15551230004"]}
        Sends:
          Stack # <stack number>
          <Google Link>
        """
        stack = self.get_object()
        extra = None
        if isinstance(request.data, dict):
            extra = request.data.get("extra_recipients")
            if isinstance(extra, str):
                # allow CSV in the body
                extra = [
                    p.strip() for p in extra.replace(";", ",").split(",") if p.strip()
                ]

        try:
            sids, failures = send_sms_stack_coords(stack, extra_recipients=extra)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"detail": "SMS sent", "sids": sids, "failures": failures},
            status=status.HTTP_200_OK,
        )
