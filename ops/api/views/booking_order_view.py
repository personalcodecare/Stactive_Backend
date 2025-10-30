# ops/api/views/booking_order_view.py
from rest_framework import viewsets, permissions
from rest_framework.pagination import PageNumberPagination
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters import rest_framework as filters
from rest_framework.response import Response

from django.core.exceptions import ValidationError
from rest_framework import viewsets, permissions, status

from ops.api.serializers import BookingOrderSerializer, BookingOrderDetailSerializer
from ops.services.booking_order import (
    compose_booking_order_create,
    compose_booking_order_update,
)

from django.db import transaction
from django.db.models.deletion import ProtectedError
from rest_framework import status

from ops.models import BookingOrder, Booking, Container

from django.db.models import Prefetch

# ---- Pagination -------------------------------------------------------------


class PageSizeQueryParamPagination(PageNumberPagination):
    """
    Supports:
      ?page=1
      ?page_size=25   (capped by max_page_size)
    """

    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


# ---- Filters ----------------------------------------------------------------


class BookingOrderFilterSet(filters.FilterSet):
    """
    Adds convenient numeric ranges:
      ?container_count_min= / ?container_count_max=
      ?units_min= / ?units_max=
      ?rate_per_mt_min= / ?rate_per_mt_max=
    Keeps exact filters for the fields you listed.
    """

    container_count_min = filters.NumberFilter(
        field_name="container_count", lookup_expr="gte"
    )
    container_count_max = filters.NumberFilter(
        field_name="container_count", lookup_expr="lte"
    )

    units_min = filters.NumberFilter(field_name="units", lookup_expr="gte")
    units_max = filters.NumberFilter(field_name="units", lookup_expr="lte")

    rate_per_mt_min = filters.NumberFilter(field_name="rate_per_mt", lookup_expr="gte")
    rate_per_mt_max = filters.NumberFilter(field_name="rate_per_mt", lookup_expr="lte")

    class Meta:
        model = BookingOrder
        fields = {
            # exact matches
            "booking": ["exact"],  # FK id
            "customer": ["exact"],  # FK id (if CharField, still exact)
            "product": ["exact"],  # FK or CharField; exact
            "load_style": ["exact"],
            "strap_type": ["exact"],
            "units": ["exact"],  # also has min/max above
        }


# ---- ViewSet ----------------------------------------------------------------


class BookingOrderViewSet(viewsets.ModelViewSet):
    """
    /api/booking-orders/        GET list (paginated), POST create
    /api/booking-orders/{id}/   GET retrieve, PUT/PATCH update, DELETE destroy

    Filtering:
      ?booking=<id>&customer=<id>&product=<id or exact string>
      ?load_style=...&strap_type=...
      ?units=20
      ?container_count_min=2&container_count_max=10
      ?rate_per_mt_min=250&rate_per_mt_max=350
      ?units_min=10&units_max=40

    Search (substring, case-insensitive):
      ?search=REF123
      Matches: orders_id, booking_ref, reference_no, notes, product

    Ordering:
      ?ordering=-id
      ?ordering=container_count
      ?ordering=rate_per_mt
    """

    queryset = BookingOrder.objects.select_related(
        "booking"
    ).all()  # add more .select_related(...) if you have FKs you read often
    serializer_class = BookingOrderSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    # pagination
    pagination_class = PageSizeQueryParamPagination

    # filtering / search / ordering
    filter_backends = [filters.DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = BookingOrderFilterSet

    # keep these to string/char fields that exist; if product/customer are FKs with names,
    # you can add product__name / customer__company here too.
    search_fields = [
        "orders_id",
        "booking_ref",
        "notes",
        "product",
    ]

    ordering_fields = [
        "id",
        "container_count",
        "rate_per_mt",
        "units",
    ]
    ordering = ["-id"]

    def get_queryset(self):
        base = BookingOrder.objects.select_related("booking")
        if getattr(self, "action", None) == "retrieve":
            return base.prefetch_related(
                Prefetch(
                    "booking__containers",  # or "booking__containers" with related_name
                    queryset=Container.objects.order_by("sequence_no", "id"),
                )
            )
        return base

    def get_serializer_class(self):
        # Use the detail serializer for retrieve only
        if self.action == "retrieve":
            return BookingOrderDetailSerializer
        return BookingOrderSerializer

    def create(self, request, *args, **kwargs):
        """
        Create BookingOrder with side-effects (booking + containers [+ sales]).
        Whole operation is atomic; returns 400 with reason on failure.
        """
        # Validate payload with serializer first (without creating booking)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Optional: collect sale ids for assignment
        sale_ids = request.data.get("sale_ids")  # e.g. [1,2,3] if you send them

        try:
            # The service will create the booking and order, and ensure containers
            order = compose_booking_order_create(
                payload=dict(serializer.validated_data),
                sale_ids=sale_ids,
            )
        except ValidationError as ve:
            return Response({"detail": ve.message}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            # Unexpected failure -> rollback already handled by @atomic
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        # Re-serialize the created order to return
        out = self.get_serializer(order)
        headers = self.get_success_headers(out.data)
        return Response(out.data, status=status.HTTP_201_CREATED, headers=headers)

    def update(self, request, *args, **kwargs):
        """
        Update BookingOrder and ensure containers match container_count.
        Uses select_for_update() to avoid concurrent conflicts.
        """
        partial = kwargs.pop("partial", False)
        instance = self.get_object()

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)

        sale_ids = request.data.get("sale_ids")

        try:
            order = compose_booking_order_update(
                order=instance,
                payload=dict(serializer.validated_data),
                sale_ids=sale_ids,
            )
        except ValidationError as ve:
            return Response({"detail": ve.message}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        out = self.get_serializer(order)
        return Response(out.data, status=status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        """
        DELETE /api/booking-orders/{id}/
        Atomically remove:
        - the order,
        - its booking,
        - and all containers for that booking.
        Refuses if the booking is shared by other orders.
        """
        instance = self.get_object()

        try:
            with transaction.atomic():
                # 1) Lock ONLY the order row (no select_related here)
                order = BookingOrder.objects.select_for_update().get(pk=instance.pk)
                booking_id = order.booking_id

                if booking_id is None:
                    # No booking attached — delete order and return
                    order.delete()
                    return Response(status=status.HTTP_204_NO_CONTENT)

                # 2) Lock the booking row separately (again, no joins)
                booking = Booking.objects.select_for_update().get(pk=booking_id)

                # 3) Safety: refuse if other orders share this booking
                shared_exists = (
                    BookingOrder.objects
                    .filter(booking_id=booking_id)
                    .exclude(pk=order.pk)
                    .exists()
                )
                if shared_exists:
                    return Response(
                        {"detail": "Cannot delete: this booking is shared by other orders."},
                        status=status.HTTP_409_CONFLICT,
                    )

                # 4) Delete containers for this booking (do NOT select_for_update() on delete queryset)
                Container.objects.filter(booking_id=booking_id).delete()

                # 5) Delete the order
                order.delete()

                # 6) Delete the booking
                try:
                    booking.delete()
                except ProtectedError:
                    return Response(
                        {"detail": "Cannot delete booking: it is referenced by other protected objects."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            return Response(status=status.HTTP_204_NO_CONTENT)

        except ProtectedError:
            return Response(
                {"detail": "Delete blocked by database protection constraints."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Booking.DoesNotExist:
            # Booking vanished concurrently; still remove the order
            with transaction.atomic():
                order = BookingOrder.objects.select_for_update().get(pk=instance.pk)
                order.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)