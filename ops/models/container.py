from __future__ import annotations
from django.core.validators import MinValueValidator, RegexValidator, URLValidator
from django.db import models
from decimal import Decimal
from django.core.validators import RegexValidator
from django.db.models import Q

ISO_CONTAINER_RE = RegexValidator(
    regex=r"^[A-Z]{4}\d{7}$",
    message="Container # must match ISO format: 4 letters + 7 digits (e.g., ABCD1234567).",
)


class Container(models.Model):
    """
    Normalized from 'Master (Containers)' sheet.
    """

    # Identity / references

    id = models.BigAutoField(primary_key=True)

    container_id = models.CharField(
        max_length=32,
        unique=True,
        null=True,
    )

    reference_no = models.CharField(
        max_length=64, blank=True
    )  # 'Reference #', e.g., 'GFIG 15477'

    booking = models.ForeignKey(  # optional local FK for reconciliation
        "ops.Booking",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="containers",
    )

    # Dates / times
    doc_cut = models.DateField(null=True, blank=True)  # 'Doc Cut'
    cutoff = models.DateTimeField(
        null=True, blank=True
    )  # 'Cutoff' (terminal gate cutoff)
    erd = models.DateField(null=True, blank=True)  # 'ERD' (Earliest Return Date)
    hay_in = models.DateTimeField(null=True, blank=True)  # 'Hay In'
    press_date = models.DateField(null=True, blank=True)  # 'Press Date'
    date_in = models.DateTimeField(
        null=True, blank=True
    )  # 'Date In' (Terminal in gate)
    date_out = models.DateTimeField(
        null=True, blank=True
    )  # 'Date Out' (Terminal out gate)
    driver_in = models.DateTimeField(null=True, blank=True)  # 'Driver In'
    driver_out = models.DateTimeField(null=True, blank=True)  # 'Driver Out'
    empty_dispatch = models.DateTimeField(null=True, blank=True)  # 'Empty Dispatch'

    # Lookups / text
    shipping_line = models.CharField(max_length=120, blank=True)  # 'Shipping Line'
    vessel = models.CharField(max_length=120, blank=True)  # 'Vessel'
    commodity = models.ForeignKey(
        "ops.Commodity",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="containers",
    )
    country = models.CharField(max_length=64, blank=True)  # 'Country'
    customer = models.ForeignKey(
        "ops.Customer", on_delete=models.PROTECT, null=True, blank=True
    )
    press = models.CharField(
        max_length=64, blank=True
    )  # 'Press' (free text or make FK later)
    logo = models.CharField(max_length=64, blank=True)  # 'Logo'
    packaging = models.CharField(max_length=64, blank=True)  # 'Packaging'
    delivery_port = models.CharField(max_length=120, blank=True)  # 'Delivery Port'
    empty_port = models.CharField(max_length=120, blank=True)  # 'Empty Port'

    # Quantities
    stack_ordered = models.PositiveIntegerField(
        default=0, validators=[MinValueValidator(0)]
    )
    stack_assigned = models.PositiveIntegerField(
        default=0, validators=[MinValueValidator(0)]
    )

    # Weights / counts
    gross_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    tare_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    # Store net/avg for reporting speed; keep them consistent in save()
    net_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    bale_count = models.PositiveIntegerField(
        default=0, validators=[MinValueValidator(0)]
    )
    average_bale_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0"))],
    )

    # Status / IDs / notes
    container_no = models.CharField(
        "Container #", max_length=11, blank=True, validators=[ISO_CONTAINER_RE]
    )
    completed = models.BooleanField(default=False)  # 'Completed?'
    bkg_notes = models.TextField(blank=True)  # 'Bkg notes'
    dispatch_notes = models.TextField(blank=True)  # 'Dispatch Notes'
    seal_no = models.CharField("Seal #", max_length=64, blank=True)
    spare = models.CharField(max_length=128, blank=True)
    trigger = models.BooleanField(default=False)
    sequence_no = models.PositiveIntegerField()

    class Meta:
        indexes = [
            models.Index(fields=["reference_no"]),
            models.Index(fields=["container_no"]),
            models.Index(fields=["commodity"]),
            models.Index(fields=["customer"]),
            models.Index(fields=["press_date"]),
            models.Index(fields=["cutoff"]),
        ]
        verbose_name = "Container"
        verbose_name_plural = "Containers"
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "sequence_no"],
                name="uniq_container_seq_per_booking",
                condition=Q(booking__isnull=False),
            )
        ]
        ordering = ("booking_id", "sequence_no")

    def __str__(self) -> str:
        label = self.reference_no or (self.booking_ref or self.container_no)
        return f"{label or self.container_id}"

    # Keep derived fields consistent
    def save(self, *args, **kwargs):
        # Derive net = max(gross - tare, 0)
        computed_net = (self.gross_weight or 0) - (self.tare_weight or 0)
        if computed_net < 0:
            computed_net = Decimal("0.000")
        self.net_weight = computed_net

        # Derive average bale weight if bale_count > 0
        if self.bale_count and self.bale_count > 0:
            self.average_bale_weight = (self.net_weight or 0) / Decimal(self.bale_count)
        else:
            self.average_bale_weight = Decimal("0.000")

        super().save(*args, **kwargs)
