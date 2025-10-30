from rest_framework import viewsets, permissions
from rest_framework.pagination import PageNumberPagination
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters import rest_framework as filters

from ops.models import Customer
from ops.api.serializers import CustomerSerializer


class DefaultPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


class CustomerFilterSet(filters.FilterSet):
    """Filter customers by completed sales"""
    completed_sales_only = filters.BooleanFilter(method='filter_completed_sales_only')
    exclude_completed_only = filters.BooleanFilter(method='filter_exclude_completed_only')
    
    def filter_completed_sales_only(self, queryset, name, value):
        """Filter to only customers that have completed sales"""
        if value is True:
            return queryset.filter(sale__completed_at__isnull=False).distinct()
        return queryset
    
    def filter_exclude_completed_only(self, queryset, name, value):
        """Exclude customers who only have completed sales (no non-completed sales)"""
        if value is True:
            # Include customers who have at least one non-completed sale
            return queryset.filter(sale__completed_at__isnull=True).distinct()
        return queryset

    class Meta:
        model = Customer
        fields = ["country"]


class CustomerViewSet(viewsets.ModelViewSet):
    """
    CRUD for customers.
    GET /api/customers/
    POST /api/customers/
    GET /api/customers/{id}/
    PUT /api/customers/{id}/
    PATCH /api/customers/{id}/
    DELETE /api/customers/{id}/
    """

    queryset = Customer.objects.all().order_by("company")
    serializer_class = CustomerSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = DefaultPagination

    # Search across common fields; filter exact on country; orderable by fields below
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = CustomerFilterSet
    search_fields = ["buyer_key", "company", "contact_person", "email", "initials"]
    ordering_fields = ["company", "country", "id"]  # /api/customers/?ordering=-company
