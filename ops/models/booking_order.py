# ops\models\booking_order.py

from __future__ import annotations
from django.core.validators import MinValueValidator
from django.db import models
from decimal import Decimal


class BookingOrder(models.Model):
    id = models.BigAutoField(primary_key=True)

    orders_id = models.CharField(
        max_length=32,
        unique=True,
        null=True,
    )

    # External HayCloud booking id as plain text (what your sheet calls "Booking #")
    booking_ref = models.CharField(
        "Booking # (HayCloud)",
        max_length=80,
        blank=True,
        help_text="External HayCloud booking id (leave blank if 'BLANK').",
        unique=True,
    )

    booking = models.OneToOneField(
        "ops.Booking",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order",
        help_text="Local Booking (not the HayCloud id).",
    )

    customer = models.ForeignKey(
        "ops.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="booking_orders",
    )
    stack = models.ForeignKey(
        "ops.Stack",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="booking_orders",
    )

    container_count = models.PositiveIntegerField(
        validators=[MinValueValidator(1)], help_text="Must be > 0"
    )

    product = models.CharField(max_length=64, blank=True)
    sleave_style = models.CharField("Sleeve Style", max_length=32, blank=True)
    load_style = models.CharField(max_length=64, blank=True)
    strap_type = models.CharField(max_length=64, blank=True)

    units = models.CharField(max_length=8, default="MT")
    rate_per_mt = models.DecimalField(
        "Rate/ MT",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )

    notes = models.TextField(blank=True)
    stack_sold_flag = models.BooleanField(default=False)
    stack_sold_qty = models.PositiveIntegerField(default=0)
    spare_3 = models.CharField(max_length=128, blank=True)

    # M2M via junction stays the same
    sales = models.ManyToManyField(
        "ops.Sale", through="ops.SaleBookingOrder", related_name="booking_orders"
    )

    class Meta:
        indexes = [
            models.Index(fields=["booking_ref"]),
            models.Index(fields=["container_count"]),
            models.Index(fields=["product"]),
            models.Index(fields=["units"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(container_count__gt=0), name="bo_container_count_gt_zero"
            ),
            models.CheckConstraint(
                check=models.Q(rate_per_mt__gte=0) | models.Q(rate_per_mt__isnull=True),
                name="bo_rate_nonneg_or_null",
            ),
        ]

    def __str__(self):
        ref = self.booking_ref or "—"
        return f"BO {self.orders_id} (Booking#: {ref}, Cnt: {self.container_count})"

    def clean(self):
        # Normalize literal 'BLANK' → empty
        if (self.booking_ref or "").strip().upper() == "BLANK":
            self.booking_ref = ""
