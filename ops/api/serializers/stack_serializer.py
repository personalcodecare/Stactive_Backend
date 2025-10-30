# ops/api/serializers/stack_serializer.py
from rest_framework import serializers
from ops.models import Stack, Contract, Farmer, Product
import uuid

# If your Upload model lives in ops.models, import it.
# If it's elsewhere, adjust this import accordingly.
try:
    from ops.models import Upload
except Exception:
    Upload = None  # type: ignore


# ---------- Common mixin: auto-generate stack_key on create ----------
class StackKeyMixin:
    def create(self, validated_data):
        if not validated_data.get("stack_key"):
            validated_data["stack_key"] = uuid.uuid4().hex
        return super().create(validated_data)


# ---------- LIST serializer (lean payload for tables) ----------
class StackListSerializer(StackKeyMixin, serializers.ModelSerializer):
    google_maps_url = serializers.ReadOnlyField()
    stack_key = serializers.CharField(read_only=True)

    # lightweight indicators instead of nested uploads
    images_count = serializers.IntegerField(read_only=True)
    has_test_pdf = serializers.BooleanField(read_only=True)

    class Meta:
        model = Stack
        fields = [
            "id",
            "stack_key",
            "status",
            "product",
            "product_key",
            "field_name",
            "stack_number",
            "grade",
            "cut_year",
            "cutting",
            "bale_type",
            "tarp_details",
            "bale_count",
            "est_abw",
            "price",
            "stack_freight",
            "lat",
            "lon",
            "google_maps_url",
            "purchase_date",
            "date_stamp",
            "trigger",
            "count_up",
            "images_count",
            "has_test_pdf",
            "farmer_id",
        ]
        read_only_fields = [
            "id",
            "stack_key",
            "google_maps_url",
            "images_count",
            "has_test_pdf",
        ]


# ---------- DETAIL serializer (full payload incl. uploads) ----------
class StackDetailSerializer(StackKeyMixin, serializers.ModelSerializer):
    # Keep image_paths explicit and portable
    image_paths = serializers.ListField(
        child=serializers.URLField(max_length=600, allow_blank=False),
        required=False,
        allow_empty=True,
    )
    google_maps_url = serializers.ReadOnlyField()
    stack_key = serializers.CharField(read_only=True)

    images = serializers.SerializerMethodField()
    test_pdf = serializers.SerializerMethodField()

    from ops.api.serializers import FarmerSerializer

    farmer = FarmerSerializer(read_only=True)

    # ✅ Writable relation for create/update
    farmer_id = serializers.PrimaryKeyRelatedField(
        source="farmer",
        queryset=Farmer.objects.all(),
        write_only=True,
        required=True,
    )

    # ✅ Writable product relation
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.all(),
        required=True,
    )
    
    # ✅ Read-only product name
    product_name = serializers.CharField(source="product.name", read_only=True)

    contracts = serializers.SerializerMethodField(read_only=True)
    
    # New calculated fields
    tons_sold = serializers.ReadOnlyField()
    containers_sold = serializers.ReadOnlyField()
    containers_left = serializers.ReadOnlyField()
    year = serializers.ReadOnlyField()
    cut_number = serializers.ReadOnlyField()
    stack_coordinates = serializers.ReadOnlyField()
    coordinates = serializers.ReadOnlyField()
    google_link = serializers.ReadOnlyField()
    containers_remaining = serializers.ReadOnlyField()
    related_orders = serializers.SerializerMethodField(read_only=True)
    related_sales = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Stack
        fields = [
            "id",
            "stack_key",
            "status",
            "farmer_key",
            "farmer_id",
            "field_name",
            "stack_number",
            "grade",
            "product",
            "product_name",
            "cut_year",
            "cutting",
            "bale_type",
            "tarp_details",
            "bale_count",
            "est_abw",
            "price",
            "stack_freight",
            "lat",
            "lon",
            "contract",
            "purchase_date",
            "contract_remarks",
            "contract_build_date",
            "test_document",
            "gmo_seed",
            "file_link",
            "map_link",
            "image_paths",
            "stack_notes",
            "buyers",
            "trigger",
            "date_stamp",
            "count_up",
            "stem",
            "color",
            "leaf",
            "texture",
            "google_maps_url",
            "images",
            "test_pdf",
            "stack_tonnage",
            "containers",
            "farmer",
            "contracts",
            "tons_sold",
            "containers_sold",
            "containers_left",
            "year",
            "cut_number",
            "stack_coordinates",
            "coordinates",
            "google_link",
            "containers_remaining",
            "related_orders",
            "related_sales",
        ]

    # Use prefetched uploads if available (no extra queries); fall back to filtered qs.
    def _uploads_prefetched(self, obj: Stack):
        cache = getattr(obj, "_prefetched_objects_cache", {})
        if "uploads" in cache:
            return cache["uploads"]  # list of Uploads
        return None

    def get_images(self, obj: Stack):
        from ops.api.serializers import UploadSerializer

        if Upload is None:
            return []
        pref = self._uploads_prefetched(obj)
        if pref is not None:
            items = [u for u in pref if getattr(u, "role", None) == "image"]
            items.sort(
                key=lambda u: (
                    getattr(u, "key", ""),
                    (
                        -int(u.created_at.timestamp())
                        if getattr(u, "created_at", None)
                        else 0
                    ),
                )
            )
            return UploadSerializer(items, many=True, context=self.context).data
        qs = obj.uploads.filter(role="image").order_by("key", "-created_at")
        return UploadSerializer(qs, many=True, context=self.context).data

    def get_test_pdf(self, obj: Stack):
        from ops.api.serializers import UploadSerializer

        if Upload is None:
            return None
        pref = self._uploads_prefetched(obj)
        if pref is not None:
            for u in pref:
                if getattr(u, "role", None) == "test_pdf":
                    return UploadSerializer(u, context=self.context).data
            return None
        u = obj.uploads.filter(role="test_pdf").first()
        return UploadSerializer(u, context=self.context).data if u else None

    def get_contracts(self, obj: Stack):
        """
        Return contracts that include this stack, with only this stack's lines
        serialized via your ContractSerializer (includes stack_numbers_csv).
        """

        from ops.api.serializers import ContractSerializer

        qs = (
            Contract.objects.filter(
                lines__stack_id=obj.id
            )  # contracts that reference this stack
            .distinct()  # avoid dupes if the model ever allowed multiple lines per stack/contract
            .order_by("-date", "-id")  # newest first
        )

        # Serialize with your existing contract serializer (includes lines + stack_numbers_csv)
        return ContractSerializer(qs, many=True, context=self.context).data

    def get_related_orders(self, obj: Stack):
        """Return related orders for this stack"""
        from ops.api.serializers import OrderSerializer
        orders = obj.related_orders.all()
        return OrderSerializer(orders, many=True, context=self.context).data

    def get_related_sales(self, obj: Stack):
        """Return related sales for this stack"""
        from ops.api.serializers import SaleSerializer
        sales = obj.related_sales.all()
        return SaleSerializer(sales, many=True, context=self.context).data


class StackImagesSerializer(StackKeyMixin, serializers.ModelSerializer):
    images = serializers.SerializerMethodField()
    test_pdf = serializers.SerializerMethodField()

    class Meta:
        model = Stack
        fields = [
            "id",
            "stack_number",
            "images",
            "test_pdf",
        ]

    # Use prefetched uploads if available (no extra queries); fall back to filtered qs.
    def _uploads_prefetched(self, obj: Stack):
        cache = getattr(obj, "_prefetched_objects_cache", {})
        if "uploads" in cache:
            return cache["uploads"]  # list of Uploads
        return None

    def get_images(self, obj: Stack):
        from ops.api.serializers import UploadSerializer

        if Upload is None:
            return []
        pref = self._uploads_prefetched(obj)
        if pref is not None:
            items = [u for u in pref if getattr(u, "role", None) == "image"]
            items.sort(
                key=lambda u: (
                    getattr(u, "key", ""),
                    (
                        -int(u.created_at.timestamp())
                        if getattr(u, "created_at", None)
                        else 0
                    ),
                )
            )
            return UploadSerializer(items, many=True, context=self.context).data
        qs = obj.uploads.filter(role="image").order_by("key", "-created_at")
        return UploadSerializer(qs, many=True, context=self.context).data

    def get_test_pdf(self, obj: Stack):
        from ops.api.serializers import UploadSerializer

        if Upload is None:
            return None
        pref = self._uploads_prefetched(obj)
        if pref is not None:
            for u in pref:
                if getattr(u, "role", None) == "test_pdf":
                    return UploadSerializer(u, context=self.context).data
            return None
        u = obj.uploads.filter(role="test_pdf").first()
        return UploadSerializer(u, context=self.context).data if u else None
