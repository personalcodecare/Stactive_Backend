from typing import Iterable, Optional
from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from ops.models import BookingOrder, Booking, Container


def _normalize_container_sequences_and_refs(booking: Booking) -> int:
    """
    Lock all containers for this booking and normalize:
      - sequence_no -> 1..N (no gaps/dupes)
      - reference_no -> booking.reference_no (repair any drift)
    Returns N.
    """
    qs = (
        Container.objects
        .select_for_update()
        .filter(booking=booking)
        .order_by("sequence_no", "id")
    )
    containers = list(qs)
    changed = []
    for idx, c in enumerate(containers, start=1):
        new_seq = idx
        new_ref = booking.reference_no
        needs_update = (c.sequence_no != new_seq) or (c.reference_no != new_ref)
        if needs_update:
            c.sequence_no = new_seq
            c.reference_no = new_ref
            changed.append(c)
    if changed:
        Container.objects.bulk_update(changed, ["sequence_no", "reference_no"])
    return len(containers)


def _ensure_containers_for_booking(booking: Booking, target_count: int) -> None:
    """
    Make sure the booking has exactly target_count containers.

    - If fewer, append new containers with:
        sequence_no = current+1 .. target, reference_no = booking.reference_no
    - If more, remove the last ones (highest sequence_no).
    - Always end normalized to contiguous 1..N and aligned reference_no.
    """
    if target_count < 0:
        raise ValidationError("Container count cannot be negative.")

    # Normalize first so we know where to start / what to remove,
    # and to fix any reference_no drift.
    current = _normalize_container_sequences_and_refs(booking)

    if target_count == current:
        return

    if target_count > current:
        to_create = target_count - current
        base_seq = current
        new_rows = [
            Container(
                booking=booking,
                sequence_no=base_seq + i + 1,
                reference_no=booking.reference_no,
            )
            for i in range(to_create)
        ]
        Container.objects.bulk_create(new_rows)
        # After pure append, we are contiguous already.
        return

    # Shrink: remove the last ones (highest sequence_no)
    to_remove = current - target_count
    last_ids = list(
        Container.objects
        .select_for_update()
        .filter(booking=booking)
        .order_by("-sequence_no", "-id")
        .values_list("id", flat=True)[:to_remove]
    )
    if last_ids:
        Container.objects.filter(pk__in=last_ids).delete()

    # Normalize again to ensure 1..N (and refs are aligned)
    _normalize_container_sequences_and_refs(booking)


def _format_booking_ref(booking_id: int, dt=None) -> str:
    """
    Example: HC-YYYY-000001
    Globally unique because booking_id is unique.
    """
    dt = dt or timezone.now()
    return f"HC-{dt:%Y}-{booking_id:06d}"


@transaction.atomic
def compose_booking_order_create(
    *,
    payload: dict,
    sale_ids: Optional[Iterable[int]] = None
) -> BookingOrder:
    """
    1) Create Booking
       - booking.reference_no: generated (unique)
       - booking.booking_number: incoming booking_ref (external)
    2) Create BookingOrder
       - booking_ref on order: same incoming external number
    3) Ensure containers (sequence + set container.reference_no)
    """
    # Pull the external booking number out of the payload
    incoming_booking_number = (payload.pop("booking_ref", None) or "").strip() or None

    # Create Booking (booking_number = external; reference_no = generated unique)
    booking = Booking.objects.create(booking_number=incoming_booking_number)

    if not booking.reference_no:
        booking.reference_no = _format_booking_ref(booking.id)
        booking.save(update_fields=["reference_no"])

    # Build the order payload (no booking_ref left in payload now)
    container_count = int(payload.get("container_count") or 0)

    order = BookingOrder.objects.create(
        booking=booking,
        booking_ref=incoming_booking_number,  # mirror external number on order
        **payload,
    )

    # Assign sales if M2M exists
    if sale_ids is not None and hasattr(order, "sales"):
        order.sales.set(list(sale_ids))

    # Ensure containers for this booking (will set sequence_no and reference_no)
    _ensure_containers_for_booking(order.booking, container_count)
    return order


@transaction.atomic
def compose_booking_order_update(
    *,
    order: BookingOrder,
    payload: dict,
    sale_ids: Optional[Iterable[int]] = None
) -> BookingOrder:
    """
    Update the order with row-level lock.
    - If booking_ref passed, treat it as EXTERNAL booking number:
        * Booking.booking_number = booking_ref
        * BookingOrder.booking_ref = booking_ref
      (Booking.reference_no remains the generated unique identifier.)
    - Sync sales (if provided).
    - Ensure containers and normalize sequences + container.reference_no.
    """
    # Lock the order row
    order = BookingOrder.objects.select_for_update().get(pk=order.pk)

    # Capture external booking number (if provided)
    if "booking_ref" in payload:
        external = (payload.pop("booking_ref") or "").strip() or None
        # Update both booking.booking_number and order.booking_ref
        if external != order.booking.booking_number:
            order.booking.booking_number = external
            order.booking.save(update_fields=["booking_number"])
        if external != order.booking_ref:
            order.booking_ref = external

    target_count = int(
        payload.get("container_count")
        if "container_count" in payload else (order.container_count or 0)
    )

    # Apply remaining fields to order
    for k, v in payload.items():
        setattr(order, k, v)
    order.full_clean()
    order.save()

    if sale_ids is not None and hasattr(order, "sales"):
        order.sales.set(list(sale_ids))

    _ensure_containers_for_booking(order.booking, target_count)
    return order
