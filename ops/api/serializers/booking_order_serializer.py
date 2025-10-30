from rest_framework import serializers
from ops.models import BookingOrder
from ops.api.serializers import ContainerSerializer

class BookingOrderSerializer(serializers.ModelSerializer):
    # booking_number = serializers.CharField(source="booking.booking_number", read_only=True)

    class Meta:
        model = BookingOrder
        fields = "__all__"
        read_only_fields = ["id"]

class BookingOrderDetailSerializer(BookingOrderSerializer):
    # If you do NOT have related_name on Container.booking:
    containers = ContainerSerializer(
        many=True, read_only=True, source="booking.containers"
    )
    # If you DID set related_name='containers' on Container.booking, use:
    # containers = ContainerSerializer(many=True, read_only=True, source="booking.containers")

    class Meta(BookingOrderSerializer.Meta):
        # keep "__all__" – we’ll inject the declared field below
        fields = BookingOrderSerializer.Meta.fields

    def get_fields(self):
        # start with the model + declared fields DRF would normally include
        fields = super().get_fields()
        # ensure our declared 'containers' is present even though fields="__all__"
        fields["containers"] = ContainerSerializer(
            many=True, read_only=True, source="booking.containers"
        )
        # If using related_name, swap source to "booking.containers"
        return fields
