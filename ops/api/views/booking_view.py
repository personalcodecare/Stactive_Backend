from rest_framework import viewsets, permissions
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from ops.models import Booking
from ops.api.serializers import BookingSerializer


class BookingViewSet(viewsets.ModelViewSet):
    """
    /api/bookings/        GET list, POST create
    /api/bookings/{id}/   GET retrieve, PUT/PATCH update, DELETE destroy
    """

    queryset = Booking.objects.all().select_related("customer")
    serializer_class = BookingSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    # Add/adjust based on your fields
    filterset_fields = [
        "status",
        "customer",
        "ship_line",
        "vessel",
        "voyage",
        "departing_port",
        "destination_port",
    ]
    search_fields = [
        "reference_no",
        "booking_number",
        "consignee",
        "freight_forwarder",
        "vessel",
        "voyage",
        "departing_port",
        "destination_port",
    ]
    ordering_fields = [
        "etd",
        "eta",
        "order_date",
        "inv_date",
        "doc_cut_date",
        "container_count",
        "status",
    ]
    ordering = ["-etd"]
