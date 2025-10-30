# ops/api/serializers/contract_serializer.py
from rest_framework import serializers
from ops.models import Contract, ContractLine


class ContractLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContractLine
        read_only_fields = (
            "id",
            "stack_number",
            "commodity",
            "bale_count",
            "approximate_tons",
            "field",
        )
        fields = [
            "id",
            "stack",
            "stack_number",
            "commodity",
            "bale_count",
            "cutting",
            "bale_type",
            "stack_cover",
            "approximate_tons",
            "field",
            "price_per_ton",
            "remarks",
        ]


class ContractSerializer(serializers.ModelSerializer):
    lines = ContractLineSerializer(many=True, read_only=True)
    stack_numbers_csv = serializers.ReadOnlyField()

    class Meta:
        model = Contract
        fields = [
            "id",
            "contract_key",
            "status",
            "seller_name",
            "address",
            "phone_number",
            "remarks",
            "date",
            "total_bales",
            "total_approx_tons",
            "stack_numbers_csv",
            "lines",
        ]

class ContractLineReadSerializer(serializers.ModelSerializer):
    stack_id = serializers.IntegerField(source="stack.id", read_only=True)
    product = serializers.CharField(source="product.name", read_only=True, allow_null=True)
    class Meta:
        model = ContractLine
        fields = [
            "id",
            "stack_id",
            "stack_number",
            "commodity",
            "product",
            "bale_count",
            "cutting",
            "bale_type",
            "stack_cover",
            "approximate_tons",
            "field",
            "price_per_ton",
            "remarks",
        ]
        read_only_fields = fields

class ContractReadSerializer(serializers.ModelSerializer):
    from ops.api.serializers import FarmerSerializer
    farmer = FarmerSerializer(read_only=True)
    contract_pdf = serializers.SerializerMethodField()
    lines = ContractLineReadSerializer(many=True, read_only=True)

    class Meta:
        model = Contract
        fields = [
            "id",
            "contract_key",
            "status",
            "date",
            "remarks",
            "farmer",
            "total_bales",
            "total_approx_tons",
            "contract_pdf",
            "lines",
        ]
        read_only_fields = fields

    def get_contract_pdf(self, obj: Contract):
        from ops.api.serializers import UploadSerializer
        u = obj.contract_pdf
        if not u:
            return None
        return UploadSerializer(u, context=self.context).data

# ---------- Build payload ----------

class ContractLineCreateItemSerializer(serializers.Serializer):
    stack_id = serializers.IntegerField()
    price_per_ton = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    freight = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True)

class ContractBuildSerializer(serializers.Serializer):
    # Either provide farmer_id or infer from stacks; farmer_id is validated against stacks.
    farmer_id = serializers.IntegerField(required=False)
    # default values applied when per-line values are absent
    default_price_per_ton = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    default_freight = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True)
    date = serializers.DateField(required=False)
    status = serializers.ChoiceField(choices=Contract.STATUS_CHOICES, required=False)
    # optional: attach an existing upload as the contract PDF (role will be forced to 'contract_pdf')
    pdf_upload_id = serializers.IntegerField(required=False)

    # Either a simple list of IDs or detailed line items:
    stack_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, allow_empty=False
    )
    stacks = ContractLineCreateItemSerializer(many=True, required=False)

    def validate(self, data):
        if not data.get("stack_ids") and not data.get("stacks"):
            raise serializers.ValidationError("Provide either stack_ids or stacks.")
        return data

class ContractListSerializer(serializers.ModelSerializer):
    from ops.api.serializers import FarmerSerializer
    farmer = FarmerSerializer(read_only=True)
    lines_count = serializers.IntegerField(read_only=True)
    has_pdf = serializers.BooleanField(read_only=True)

    class Meta:
        model = Contract
        fields = [
            "id",
            "contract_key",
            "status",
            "date",
            "farmer",
            "total_bales",
            "total_approx_tons",
            "lines_count",
            "has_pdf",
        ]
