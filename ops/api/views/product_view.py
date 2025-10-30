# ops/api/views/product_view.py
from django.db.models import Q
from rest_framework import viewsets, permissions, decorators, response
from rest_framework.pagination import PageNumberPagination
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend

from ops.models import Product
from ops.api.serializers import ProductSerializer


class PageSizeQueryParamPagination(PageNumberPagination):
    """
    Supports:
      ?page=1
      ?page_size=25   (up to MAX_PAGE_SIZE)
    """

    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


class ProductViewSet(viewsets.ModelViewSet):
    """
    /api/products/             GET list (paginated), POST create
    /api/products/{id}/        GET retrieve, PUT/PATCH update, DELETE destroy
    Query params:
      ?search=timothy               (name/initials/key)
      ?is_active=true               (exact)
      ?initials=ALF                 (exact)
      ?key=ALFALFA                  (exact)
      ?ordering=name | -name        (name, initials, is_active)
      ?page=1&?page_size=25
    """

    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    pagination_class = PageSizeQueryParamPagination

    # filtering/search/ordering
    filter_backends = (DjangoFilterBackend, SearchFilter, OrderingFilter)
    filterset_fields = ["is_active", "initials", "key"]
    search_fields = ["name", "initials", "key"]
    ordering_fields = ["name", "initials", "is_active"]
    ordering = ["name"]

    @decorators.action(detail=False, methods=["get"], url_path="autocomplete")
    def autocomplete(self, request):
        """
        /api/products/autocomplete/?q=alfa&limit=10&is_active=true
        Returns: [{id, label, initials}]
        Respects the same filter/search backends (e.g., is_active).
        """
        q = (request.query_params.get("q") or "").strip()
        limit = int(request.query_params.get("limit") or 10)
        limit = max(1, min(limit, 50))

        qs = self.filter_queryset(self.get_queryset())
        if q:
            qs = qs.filter(
                Q(name__icontains=q) | Q(initials__icontains=q) | Q(key__icontains=q)
            )

        qs = qs.order_by("name")[:limit]
        data = [
            {"id": p.id, "label": f"{p.initials} · {p.name}", "initials": p.initials}
            for p in qs
        ]
        return response.Response(data)
