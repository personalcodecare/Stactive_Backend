# ops\api\views\container_view.py
from django.db.models import Q
from rest_framework import viewsets, permissions, decorators, response
from ops.models import Container
from ops.api.serializers import ContainerSerializer


class ContainerViewSet(viewsets.ModelViewSet):
    """
    /api/containers/           GET list, POST create
    /api/containers/{id}/      GET retrieve, PUT/PATCH update, DELETE destroy
    /api/containers/autocomplete/?q=abc&limit=10  -> [{id, label}]
    """

    queryset = Container.objects.all()
    serializer_class = ContainerSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    # If you have django-filter configured, you can uncomment and set:
    # filterset_fields = ["status", "is_active"]  # adjust to your model
    # ordering_fields = ["id"]                    # adjust to your model
    # ordering = ["id"]

    def get_queryset(self):
        qs = super().get_queryset()

        # Lightweight generic search via ?search=
        q = (self.request.query_params.get("search") or "").strip()
        if not q:
            return qs

        # Try to build a dynamic search across likely fields that exist
        model_fields = {f.name for f in Container._meta.get_fields()}
        candidates = ["name", "key", "code", "number", "identifier", "label"]
        filters = Q()
        for field in candidates:
            if field in model_fields:
                filters |= Q(**{f"{field}__icontains": q})
        # Fallback: if no known fields, return unfiltered queryset
        return qs.filter(filters) if filters else qs

    @decorators.action(detail=False, methods=["get"], url_path="autocomplete")
    def autocomplete(self, request):
        """
        Returns simple id/label pairs for selects.
        Tries common label fields; falls back to str(instance).
        """
        q = (request.query_params.get("q") or "").strip()
        limit = int(request.query_params.get("limit") or 10)
        limit = max(1, min(limit, 50))

        qs = self.get_queryset()
        if q:
            # Reuse the same search logic as get_queryset via ?search=
            request.GET._mutable = True  # type: ignore[attr-defined]
            request.GET["search"] = q
            request.GET._mutable = False  # type: ignore[attr-defined]
            qs = self.get_queryset()

        qs = qs.order_by("id")[:limit]

        # Prefer readable label fields if present
        field_names = {f.name for f in Container._meta.get_fields()}
        label_field = next(
            (f for f in ["label", "name", "code", "number", "key"] if f in field_names),
            None,
        )

        data = [
            {
                "id": obj.id,
                "label": getattr(obj, label_field) if label_field else str(obj),
            }
            for obj in qs
        ]
        return response.Response(data)
