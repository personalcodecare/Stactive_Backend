from __future__ import annotations
from django.db import models


class SaleBookingOrder(models.Model):
    sale = models.ForeignKey("ops.Sale", on_delete=models.CASCADE)
    booking_order = models.ForeignKey("ops.BookingOrder", on_delete=models.CASCADE)
    share_reason = models.TextField(blank=True)

    class Meta:
        unique_together = [("sale", "booking_order")]
        verbose_name = "Sale ↔ Booking Order link"
        verbose_name_plural = "Sale ↔ Booking Order links"
