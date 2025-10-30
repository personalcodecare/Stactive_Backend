# ops/api/serializers/order_serializer.py
from rest_framework import serializers
from ops.models import Order


class OrderSerializer(serializers.ModelSerializer):
    sale_number = serializers.CharField(source='sale.sale_number', read_only=True)
    stack_number = serializers.CharField(source='stack.stack_number', read_only=True)
    
    class Meta:
        model = Order
        fields = [
            'id',
            'orders_key',
            'sale',
            'sale_number',
            'stack',
            'stack_number',
            'container_count',
            'tons',
        ]
        read_only_fields = ['id', 'orders_key', 'sale_number', 'stack_number']


class OrderDetailSerializer(OrderSerializer):
    """Extended serializer with more detailed information"""
    
    class Meta(OrderSerializer.Meta):
        fields = OrderSerializer.Meta.fields + [
            # Add any additional fields if needed
        ]
