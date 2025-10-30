# ops\api\serializers\farmer_serializer.py
from rest_framework import serializers
from ops.models import Farmer
import uuid


class FarmerSerializer(serializers.ModelSerializer):
    stacks_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Farmer
        fields = [
            "id",
            "key",
            "initials",
            "name",
            "region",
            "phone",
            "email",
            "address",
            "notes",
            "spare_2",
            "is_active",
            "stacks_count",
        ]
        read_only_fields = ["id", "key"]

    def create(self, validated_data):
        """Auto-generate key field if not provided"""
        if not validated_data.get('key'):
            # Generate a shorter key like a1c23dfa (8 characters)
            validated_data['key'] = uuid.uuid4().hex[:8]
        return super().create(validated_data)
