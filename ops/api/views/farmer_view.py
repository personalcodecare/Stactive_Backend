from rest_framework.pagination import PageNumberPagination
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from django_filters import rest_framework as filters

from ops.models import Farmer, Stack, Upload
from ops.api.serializers import FarmerSerializer, StackListSerializer
from django.db.models import Q, Count, Exists, OuterRef
from rest_framework import viewsets, permissions, decorators, response

# ---------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------
class PageSizeQueryParamPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


# ---------------------------------------------------------------------
# Custom comma-separated numeric filter
# ---------------------------------------------------------------------
class CommaNumberFilter(filters.CharFilter):
    def filter(self, qs, value):
        if not value:
            return qs
        values = [v.strip() for v in value.split(",") if v.strip()]
        if not values:
            return qs
        q_objects = Q()
        for val in values:
            q_objects |= Q(**{f"{self.field_name}__startswith": f"{val}:"})
        return qs.filter(q_objects)


# ---------------------------------------------------------------------
# FarmerFilter
# ---------------------------------------------------------------------
class FarmerFilter(filters.FilterSet):
    # Remove status from filtering - it will only be used for stack count calculation
    class Meta:
        model = Farmer
        fields = ["region", "is_active", "initials", "key"]


# ---------------------------------------------------------------------
# Farmer ViewSet
# ---------------------------------------------------------------------
class FarmerViewSet(viewsets.ModelViewSet):
    queryset = Farmer.objects.all()
    serializer_class = FarmerSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    pagination_class = PageSizeQueryParamPagination

    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_class = FarmerFilter
    search_fields = ["name", "initials", "key", "phone", "email", "address", "notes"]
    ordering_fields = ["name", "initials", "region", "is_active"]
    ordering = ["name"]

    def get_queryset(self):
        # Base queryset — allow filtering on related stacks
        return super().get_queryset().distinct()

    def filter_queryset(self, queryset):
        # Apply filters first
        queryset = super().filter_queryset(queryset)
        
        # Get status parameter for stack count calculation
        status_param = self.request.query_params.get('status', '').strip()
        status_values = []
        if status_param:
            status_values = [v.strip() for v in status_param.split(",") if v.strip()]
        
        # Create filter for stack count based on status
        stack_filter = Q()
        if status_values:
            for val in status_values:
                stack_filter |= Q(stacks__status__startswith=f"{val}:")
        
        # Add annotations after filtering
        # stacks_count will be calculated based on status filter if provided
        if status_values:
            return queryset.annotate(
                stacks_count=Count(
                    "stacks",
                    filter=stack_filter,
                    distinct=True,
                ),
                stacks_available_count=Count(
                    "stacks",
                    filter=~Q(stacks__status="4:Completed"),
                    distinct=True,
                ),
            ).distinct()
        else:
            # No status filter - count all stacks
            return queryset.annotate(
                stacks_count=Count("stacks", distinct=True),
                stacks_available_count=Count(
                    "stacks",
                    filter=~Q(stacks__status="4:Completed"),
                    distinct=True,
                ),
            ).distinct()

    @decorators.action(detail=False, methods=["get"], url_path="autocomplete")
    def autocomplete(self, request):
        q = (request.query_params.get("q") or "").strip()
        limit = int(request.query_params.get("limit") or 10)
        limit = max(1, min(limit, 50))
        qs = self.filter_queryset(self.get_queryset())
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(initials__icontains=q))
        qs = qs.order_by("name")[:limit]
        data = [
            {
                "id": f.id,
                "label": f"{f.initials} · {f.name}",
                "region": f.region,
                "initials": f.initials,
            }
            for f in qs
        ]
        return response.Response(data)

    @decorators.action(detail=True, methods=["get"], url_path="stacks")
    def stacks(self, request, pk=None):
        farmer_id = pk
        search = (request.query_params.get("search") or "").strip()
        ordering = request.query_params.get("ordering") or "-id"
        status_param = request.query_params.get("status", "").strip()

        qs = (
            Stack.objects.select_related("product", "farmer")
            .filter(farmer_id=farmer_id)
            .annotate(
                images_count=Count(
                    "uploads", filter=Q(uploads__role="image"), distinct=True
                ),
                has_test_pdf=Exists(
                    Upload.objects.filter(role="test_pdf", stack__pk=OuterRef("pk"))
                ),
            )
        )

        if status_param:
            status_values = [v.strip() for v in status_param.split(",") if v.strip()]
            if status_values:
                q_objects = Q()
                for val in status_values:
                    q_objects |= Q(status__startswith=f"{val}:")
                qs = qs.filter(q_objects)

        if search:
            qs = qs.filter(
                Q(stack_number__icontains=search)
                | Q(field_name__icontains=search)
                | Q(grade__icontains=search)
                | Q(product_key__icontains=search)
            )

        allowed_ordering = {
            "id", "-id", "stack_number", "-stack_number",
            "grade", "-grade", "bale_count", "-bale_count",
            "price", "-price", "stack_freight", "-stack_freight",
        }
        if ordering not in allowed_ordering:
            ordering = "-id"
        qs = qs.order_by(ordering)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request)
        ser = StackListSerializer(page, many=True, context=self.get_serializer_context())
        return paginator.get_paginated_response(ser.data)
