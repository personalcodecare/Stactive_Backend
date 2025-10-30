# ops/services/booking_setup.py
from django.db import transaction
from django.utils.crypto import get_random_string
from ops.models import Booking, BookingOrder, Container

def _gen_booking_code(): return get_random_string(16).lower()
def _gen_container_id(): return get_random_string(32).lower()

@transaction.atomic
def setup_booking_and_containers(order: BookingOrder, *, reset_existing: bool = False) -> None:
    # 1) ensure 1:1 Booking exists
    if order.booking_local_id is None:
        order.booking_local = Booking.objects.create(booking_id=_gen_booking_code())
        order.save(update_fields=["booking_local"])

    desired = int(getattr(order, "container_count", 0) or 0)

    # 2) sync containers for THIS booking (not per order)
    qs = Container.objects.filter(booking=order.booking_local)

    if reset_existing:
        qs.delete()

    existing = set(qs.values_list("sequence_no", flat=True))
    to_create = [
        Container(
            booking=order.booking_local,
            sequence_no=seq,
            container_id=_gen_container_id(),
            booking_ref=order.booking_ref or "",
            reference_no=getattr(order, "reference_no", ""),
        )
        for seq in range(1, desired + 1) if seq not in existing
    ]
    if to_create:
        Container.objects.bulk_create(to_create)

    if not reset_existing and len(existing) > desired:
        qs.filter(sequence_no__gt=desired).delete()
