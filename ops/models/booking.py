from __future__ import annotations
from django.core.validators import MinValueValidator
from django.db import models
from decimal import Decimal

BILLING_UNITS = [
    ("MT", "MT"),
    ("KG", "KG"),
    ("LB", "LB"),
    ("CNT", "CNT"),
    ("BALES", "BALES"),
]
BOOKING_STATUS = [
    ("Draft", "Draft"),
    ("Active", "Active"),
    ("Rolled", "Rolled"),
    ("Canceled", "Canceled"),
    ("Completed", "Completed"),
]


class Booking(models.Model):
    """
    Your Booking sheet:
    Booking_ID | Reference # | Booking # | Customer | Consignee | Freight Forwarder | Container Count
    | Ship Line | Vessel | Voyage | Departing Port | Destination Port | Teminal | Cutoff | ETD | ETA
    | Exporter | Order Date | Ocean Freight | Inv Date | Billing Units | Target Weight | Shipback instructions
    | Inv Terms | Status | Port Frieght | Doc Cut Date | Needs Fumigation | Trigger | Temp | Temp 2 | Temp 3
    """

    id = models.BigAutoField(primary_key=True)

    booking_id = models.CharField(
        max_length=32,
        unique=True,
        null=True,
    )

    reference_no = models.CharField(
        "Reference #", max_length=64, blank=True, unique=True, null=True
    )  # e.g., GFIG 15477
    booking_number = models.CharField(
        "Booking #", max_length=64, blank=True
    )  # e.g., RICFB8555800 (carrier number)

    # Foreign keys if you have these masters; else keep TEXT for now
    customer = models.ForeignKey(
        "ops.Customer", on_delete=models.PROTECT, null=True, blank=True
    )
    consignee = models.CharField(max_length=160, blank=True)
    freight_forwarder = models.CharField(max_length=160, blank=True)

    container_count = models.PositiveIntegerField(default=0)

    ship_line = models.CharField(max_length=120, blank=True)
    vessel = models.CharField(max_length=120, blank=True)
    voyage = models.CharField(max_length=40, blank=True)

    departing_port = models.CharField(max_length=120, blank=True)
    destination_port = models.CharField(max_length=120, blank=True)
    terminal = models.CharField("Terminal", max_length=120, blank=True)

    cutoff = models.DateField(null=True, blank=True)
    etd = models.DateField(null=True, blank=True)
    eta = models.DateField(null=True, blank=True)

    exporter = models.CharField(max_length=160, blank=True)
    order_date = models.DateField(null=True, blank=True)

    ocean_freight = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    inv_date = models.DateField(null=True, blank=True)

    billing_units = models.CharField(max_length=10, choices=BILLING_UNITS, default="MT")
    target_weight = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )

    shipback_instructions = models.TextField(blank=True)
    inv_terms = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=BOOKING_STATUS, default="Active")
    port_freight = models.DecimalField(
        "Port Freight", max_digits=12, decimal_places=2, null=True, blank=True
    )
    doc_cut_date = models.DateField(null=True, blank=True)
    needs_fumigation = models.BooleanField(default=False)
    trigger = models.BooleanField(default=False)

    temp = models.CharField(max_length=120, blank=True)
    temp2 = models.CharField(max_length=120, blank=True)
    temp3 = models.CharField(max_length=120, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["reference_no"]),
            models.Index(fields=["booking_number"]),
            models.Index(fields=["status"]),
            models.Index(fields=["etd"]),
            models.Index(fields=["eta"]),
        ]
        verbose_name = "Booking"
        verbose_name_plural = "Bookings"

    def __str__(self) -> str:
        return f"{self.reference_no or self.booking_number or self.booking_id}"
