# ops\models\sale.py

from __future__ import annotations
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Sum
from decimal import Decimal

PRICE_STRUCTURE_CHOICES = [
    ("MT CNF", "MT CNF"),
    ("MT CY", "MT CY"),
]

SALE_STATUS_CHOICES = [
    ("Draft", "Draft"),
    ("Active", "Active"),
    ("Completed", "Completed"),
    ("Canceled", "Canceled"),
]

TYPE_GRADE_CHOICES = [
    ("Export", "Export"),
    ("Feeder", "Feeder"),
    ("Dairy", "Dairy"),
    ("Supreme", "Supreme"),
    ("Premium", "Premium"),
    ("Low Premium", "Low Premium"),
    ("Standard", "Standard"),
    ("Economy", "Economy"),
    ("#1", "#1"),
]


class Sale(models.Model):
    # Keys
    id = models.BigAutoField(primary_key=True)

    sale_key = models.CharField(
        max_length=32,
        unique=True,
        null=True,
    )

    sale_number = models.CharField(max_length=64)
    sale_date = models.DateField(null=True, blank=True)

    customer_key = models.CharField(max_length=64, blank=True)
    customer = models.ForeignKey(
        "ops.Customer", on_delete=models.PROTECT, null=True, blank=True
    )

    stack_key = models.CharField(max_length=64, blank=True)
    stack = models.ForeignKey(
        "ops.Stack",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sales",
    )

    product_key = models.CharField(max_length=64, blank=True)  # '1er45'
    product = models.ForeignKey(
        "ops.Product", on_delete=models.PROTECT, null=True, blank=True
    )

    type_grade = models.CharField(max_length=64, choices=TYPE_GRADE_CHOICES, blank=True)

    # Commercials
    purchase_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    sale_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    containers = models.PositiveIntegerField(default=0)
    tons = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    price_structure = models.CharField(
        max_length=16, choices=PRICE_STRUCTURE_CHOICES, blank=True
    )
    margin = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    notes = models.TextField(blank=True)

    # Shipping progress
    shipped = models.PositiveIntegerField(
        default=0
    )  # “Shipped” (count of containers shipped)
    containers_left = models.PositiveIntegerField(default=0)
    sale_status = models.CharField(
        max_length=16, choices=SALE_STATUS_CHOICES, default="Active"
    )

    # Optional: last column in your sample looks like a JS date string; store it here if you want
    status_date = models.DateField(null=True, blank=True)  # from "Mon Jul 28 2025 ..."
    
    # Completion tracking
    completed_at = models.DateTimeField(null=True, blank=True, help_text="When the sale was completed")

    class Meta:
        indexes = [
            models.Index(fields=["sale_number"]),
            models.Index(fields=["sale_date"]),
            models.Index(fields=["sale_status"]),
            models.Index(fields=["product"]),
            models.Index(fields=["type_grade"]),
            models.Index(fields=["completed_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(containers__gte=0), name="sale_containers_nonneg"
            ),
            models.CheckConstraint(
                check=models.Q(shipped__gte=0), name="sale_shipped_nonneg"
            ),
            models.CheckConstraint(
                check=models.Q(containers_left__gte=0),
                name="sale_containersleft_nonneg",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sale_number}"

    def clean(self):
        # Keep shipped/left sane if data entry is manual
        if (
            self.containers_left
            and self.containers
            and self.containers_left > self.containers
        ):
            from django.core.exceptions import ValidationError

            raise ValidationError(
                {"containers_left": "Containers Left cannot exceed total Containers."}
            )

    @property
    def stack_orders_count(self):
        """Count of orders related to this sale"""
        return self.orders.count()
    
    @property
    def related_containers(self):
        """SUM([Stack Orders][Container Count])"""
        return self.orders.aggregate(
            total=Sum('container_count')
        )['total'] or 0
    
    @property
    def related_booking_orders_by_stack(self):
        """Related Booking Orders by Stack #"""
        if not self.stack:
            return []
        from ops.models import BookingOrder
        return BookingOrder.objects.filter(stack_sold_flag=True, stack_sold_qty__gt=0)
    
    @property
    def containers_shipped_calculated(self):
        """Containers shipped calculated from booking orders"""
        total = 0
        for bo in self.booking_orders.all():
            # Get the SaleBookingOrder to get share info
            sale_bo = bo.salebookingorder_set.filter(sale=self).first()
            if sale_bo:
                # This is a simplified calculation - you may need to adjust based on actual business logic
                total += bo.container_count
        return total
    
    def save(self, *args, **kwargs):
        # If containers_left is not set, derive it from containers - shipped (but never negative)
        if (self.containers or self.containers == 0) and (
            self.shipped or self.shipped == 0
        ):
            derive = self.containers - self.shipped
            if derive < 0:
                derive = 0
            # Only auto-fill when empty or clearly inconsistent
            if (
                self.containers_left in (None, 0)
                or self.containers_left > self.containers
            ):
                self.containers_left = derive
        
        # Auto-set completed_at when sale_status is "Completed"
        if self.sale_status == "Completed" and not self.completed_at:
            from django.utils import timezone
            self.completed_at = timezone.now()
        elif self.sale_status != "Completed" and self.completed_at:
            # Clear completed_at if status is no longer "Completed"
            self.completed_at = None
            
        super().save(*args, **kwargs)
