# ops\api\serializers\product_serializer.py
import uuid
from rest_framework import serializers
from ops.models import Product


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ["id", "key", "name", "initials", "is_active"]
        read_only_fields = ["id", "key"]

    def create(self, validated_data):
        """Auto-generate key field if not provided"""
        if not validated_data.get('key'):
            # Generate a shorter key like a1c23dfa (8 characters)
            validated_data['key'] = uuid.uuid4().hex[:8]
        return super().create(validated_data)
