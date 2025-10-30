from rest_framework import serializers
from ops.models import Sale


class SaleDetailSerializer(serializers.ModelSerializer):
    from .order_serializer import OrderSerializer
    
    customer_name = serializers.CharField(source="customer.company", read_only=True)
    stack_number = serializers.CharField(source="stack.stack_number", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    stack_orders_count = serializers.ReadOnlyField()
    related_containers = serializers.ReadOnlyField()
    containers_shipped_calculated = serializers.ReadOnlyField()
    orders = OrderSerializer(source="orders.all", many=True, read_only=True)
    
    class Meta:
        model = Sale
        fields = [
            "id",
            "sale_key",
            "sale_number",
            "sale_date",
            "customer",
            "customer_name",
            "stack",
            "stack_number",
            "product",
            "product_name",
            "type_grade",
            "purchase_price",
            "sale_price",
            "containers",
            "tons",
            "price_structure",
            "margin",
            "notes",
            "shipped",
            "containers_left",
            "sale_status",
            "status_date",
            "stack_orders_count",
            "related_containers",
            "containers_shipped_calculated",
            "orders",
        ]
        read_only_fields = ["id", "stack_orders_count", "related_containers", "containers_shipped_calculated", "orders"]

class SaleSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.company", read_only=True)
    stack_number = serializers.CharField(source="stack.stack_number", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    stack_orders_count = serializers.SerializerMethodField()
    
    def get_stack_orders_count(self, obj):
        """Count orders for this sale"""
        return obj.orders.count()

    class Meta:
        model = Sale
        fields = [
            "id",
            "sale_key",
            "sale_number",
            "sale_date",
            "customer",
            "customer_name",
            "stack",
            "stack_number",
            "product",
            "product_name",
            "type_grade",
            "purchase_price",
            "sale_price",
            "containers",
            "tons",
            "price_structure",
            "margin",
            "notes",
            "shipped",
            "containers_left",
            "sale_status",
            "status_date",
            "stack_orders_count",
        ]
        read_only_fields = ["id"]
