# ops/models/order.py

from __future__ import annotations
from django.core.validators import MinValueValidator
from django.db import models
from decimal import Decimal


class Order(models.Model):
    # Keys
    id = models.BigAutoField(primary_key=True)
    orders_key = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        help_text="Unique key for the order"
    )

    # Foreign Keys
    sale = models.ForeignKey(
        "ops.Sale",
        on_delete=models.CASCADE,
        related_name="orders",
        help_text="Related sale"
    )
    
    stack = models.ForeignKey(
        "ops.Stack",
        on_delete=models.CASCADE,
        related_name="orders",
        help_text="Related stack"
    )

    # Order details
    container_count = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0)],
        help_text="Number of containers for this order"
    )
    
    tons = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Tons for this order"
    )

    class Meta:
        indexes = [
            models.Index(fields=["orders_key"]),
            models.Index(fields=["sale"]),
            models.Index(fields=["stack"]),
            models.Index(fields=["container_count"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(container_count__gte=0), 
                name="order_container_count_nonneg"
            ),
            models.CheckConstraint(
                check=models.Q(tons__gte=0), 
                name="order_tons_nonneg"
            ),
        ]
        verbose_name = "Order"
        verbose_name_plural = "Orders"

    def __str__(self) -> str:
        return f"Order {self.orders_key or self.id} - {self.sale.sale_number}"

    def clean(self):
        from django.core.exceptions import ValidationError
        
        if self.tons is not None and self.tons < 0:
            raise ValidationError({"tons": "Tons cannot be negative."})
        
        if self.container_count < 0:
            raise ValidationError({"container_count": "Container count cannot be negative."})
