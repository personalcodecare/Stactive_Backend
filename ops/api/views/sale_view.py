# ops/api/views/sale_view.py
from django.db.models import Q
from rest_framework import viewsets, permissions, response, decorators
from rest_framework.pagination import PageNumberPagination
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters import rest_framework as filters

from ops.models import Sale
from ops.models.sale import TYPE_GRADE_CHOICES, PRICE_STRUCTURE_CHOICES
from ops.api.serializers import SaleSerializer, SaleDetailSerializer


# --- Pagination --------------------------------------------------------------

class PageSizeQueryParamPagination(PageNumberPagination):
    """
    Supports:
      ?page=1
      ?page_size=25   (up to max_page_size)
    """
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


# --- Filters ----------------------------------------------------------------

class SaleFilterSet(filters.FilterSet):
    """
    Adds date range via ?sale_date_after & ?sale_date_before.
    Also keeps simple field filters through filterset_fields.
    """
    sale_date_after = filters.DateFilter(field_name="sale_date", lookup_expr="gte")
    sale_date_before = filters.DateFilter(field_name="sale_date", lookup_expr="lte")
    completed = filters.BooleanFilter(method='filter_completed')
    
    def filter_completed(self, queryset, name, value):
        """Filter by completed status based on completed_at field"""
        if value is True:
            return queryset.filter(completed_at__isnull=False)
        elif value is False:
            return queryset.filter(completed_at__isnull=True)
        return queryset

    class Meta:
        model = Sale
        fields = {
            "sale_status": ["exact"],
            "customer": ["exact"],        # expects customer id
            "stack": ["exact"],           # expects stack id
            "product": ["exact"],         # product id
            "type_grade": ["exact"],
            "price_structure": ["exact"],
        }


# --- ViewSet ----------------------------------------------------------------

class SaleViewSet(viewsets.ModelViewSet):
    """
    /api/sales/           GET list (paginated), POST create
    /api/sales/{id}/      GET retrieve, PUT/PATCH update, DELETE destroy

    Filters:
      ?sale_status=Active
      ?customer=<id>
      ?stack=<id>
      ?product=<id>
      ?type_grade=Export
      ?price_structure=MT%20CNF
      ?sale_date_after=2025-01-01
      ?sale_date_before=2025-12-31

    Search (substring, case-insensitive):
      ?search=KAIA071224
      Matches: sale_number, product.name/initials/key, customer.company,
               stack.stack_number, type_grade, notes

    Ordering:
      ?ordering=-sale_date
      ?ordering=sale_number
    """

    queryset = (
        Sale.objects
        .select_related("customer", "stack", "product")
        .prefetch_related("orders")
        .all()
    )
    serializer_class = SaleSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    # pagination
    pagination_class = PageSizeQueryParamPagination
    
    def get_serializer_class(self):
        """Use SaleDetailSerializer for retrieve action"""
        if self.action == 'retrieve':
            return SaleDetailSerializer
        return SaleSerializer

    # filtering / search / ordering
    filter_backends = [filters.DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SaleFilterSet

    # DRF SearchFilter supports related lookups via double underscore
    search_fields = [
        "sale_number",
        "type_grade",
        "notes",
        "product__name",
        "product__initials",
        "product_key",          # local text field on Sale
        "customer__company",
        "stack__stack_number",
    ]

    ordering_fields = [
        "sale_date",
        "sale_number",
        "sale_status",
        "containers",
        "shipped",
    ]
    ordering = ["-sale_date"]

    @decorators.action(detail=False, methods=["get"], url_path="field-choices")
    def field_choices(self, request):
        """
        /api/sales/field-choices/
        Returns field choices for select dropdowns.
        """
        return response.Response({
            "type_grade": [choice[0] for choice in TYPE_GRADE_CHOICES],
            "price_structure": [choice[0] for choice in PRICE_STRUCTURE_CHOICES],
        })
