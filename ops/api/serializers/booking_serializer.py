from rest_framework import serializers
from ops.models import Booking


class BookingSerializer(serializers.ModelSerializer):
    # Example read-only denormalized fields (uncomment if those FKs exist)
    # customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = Booking
        fields = "__all__"
        read_only_fields = ["id"]
