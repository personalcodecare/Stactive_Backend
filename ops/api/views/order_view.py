# ops/api/views/order_view.py
from rest_framework import viewsets, permissions
from rest_framework.pagination import PageNumberPagination
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from django_filters import rest_framework as filters

from ops.models import Order
from ops.api.serializers import OrderSerializer, OrderDetailSerializer


class OrderPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


class OrderFilterSet(filters.FilterSet):
    class Meta:
        model = Order
        fields = {
            "sale": ["exact"],
            "stack": ["exact"],
            "container_count": ["gte", "lte"],
        }


class OrderViewSet(viewsets.ModelViewSet):
    """
    /api/orders/        GET list (paginated), POST create
    /api/orders/{id}/   GET retrieve, PUT/PATCH update, DELETE destroy
    
    Filters:
      ?sale=<id>
      ?stack=<id>
      ?container_count_min=1&container_count_max=10
    """
    
    queryset = Order.objects.select_related("sale", "stack").all()
    serializer_class = OrderSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    pagination_class = OrderPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = OrderFilterSet
    
    ordering_fields = ["id", "container_count", "tons"]
    ordering = ["-id"]
    
    def get_serializer_class(self):
        """Use OrderDetailSerializer for retrieve action"""
        if self.action == 'retrieve':
            return OrderDetailSerializer
        return OrderSerializer

