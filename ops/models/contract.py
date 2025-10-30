# ops/models/contract.py

from __future__ import annotations
import uuid
from decimal import Decimal
from django.db import models, IntegrityError, transaction
from django.utils import timezone
from django.contrib.contenttypes.fields import GenericRelation

def make_contract_key() -> str:
    # 32-char lowercase hex (matches your max_length=32)
    return uuid.uuid4().hex

from ops.models import (
    Stack,
    Farmer,
    Product,
)  # adjust imports if your app layout differs


class Contract(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("sent", "Sent"),
        ("signed", "Signed"),
        ("cancelled", "Cancelled"),
    ]

    id = models.BigAutoField(primary_key=True)

    contract_key = models.CharField(
        max_length=32,
        unique=True,
        null=True,
    )

    # Logical “owner” of the stacks in this contract
    farmer = models.ForeignKey(
        Farmer,
        on_delete=models.PROTECT,
        related_name="contracts",
        help_text="Seller (must match stacks' farmer).",
    )

    # Snapshot of farmer info (copied at creation time)
    seller_name = models.CharField(max_length=255, blank=True)
    address = models.CharField(max_length=255, blank=True)
    phone_number = models.CharField(max_length=64, blank=True)

    # Admin / workflow
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="draft")
    remarks = models.TextField(blank=True)
    date = models.DateField(default=timezone.now)

    # Optional cached totals for fast listing (recalc on save)
    total_bales = models.PositiveIntegerField(default=0)
    total_approx_tons = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )

    # File uploads: reuse your GenericRelation pattern; store one upload with role='contract_pdf'
    uploads = GenericRelation(
        "ops.Upload",
        content_type_field="owner_ct",
        object_id_field="owner_id",
        related_query_name="contract",
    )

    class Meta:
        indexes = [
            models.Index(fields=["contract_key"]),
            models.Index(fields=["status"]),
            models.Index(fields=["date"]),
        ]

    def __str__(self) -> str:
        return f"Contract {self.contract_key} · {self.farmer} · {self.status}"

    def save(self, *args, **kwargs):
        # If not set (e.g., during fixture load), generate one
        if not self.contract_key:
            self.contract_key = make_contract_key()

        # Rare race: if unique collision happens, retry with a new key
        for _ in range(3):
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError as e:
                if "contract_key" in str(e).lower():
                    self.contract_key = make_contract_key()
                    continue
                raise

    # ---------- Convenience
    @property
    def contract_pdf(self):
        """Return the first upload for this contract with role='contract_pdf' (your Upload model should allow this role)."""
        return self.uploads.filter(role="contract_pdf").first()

    @property
    def stack_numbers_csv(self) -> str:
        """For list views, show 'TD-1, TD-2, …' without denormalizing."""
        nums = self.lines.values_list("stack_number", flat=True)
        return ", ".join(nums)

    def recalc_totals(self, save: bool = True):
        agg = self.lines.aggregate(
            bales=models.Sum("bale_count"),
            tons=models.Sum("approximate_tons"),
        )
        self.total_bales = agg.get("bales") or 0
        self.total_approx_tons = agg.get("tons") or Decimal("0.00")
        if save:
            self.save(update_fields=["total_bales", "total_approx_tons"])


class ContractLine(models.Model):
    """
    One line per stack. We snapshot key fields from the Stack so the contract remains immutable
    even if the Stack changes later.
    """

    id = models.BigAutoField(primary_key=True)
    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, related_name="lines"
    )
    stack = models.ForeignKey(
        Stack, on_delete=models.PROTECT, related_name="contract_lines"
    )

    stack_number = models.CharField(max_length=64, blank=True)
    commodity = models.CharField(max_length=128, blank=True)
    product = models.ForeignKey(
        Product,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contract_lines",
    )

    bale_count = models.PositiveIntegerField(default=0)
    cutting = models.CharField(max_length=16, blank=True)
    bale_type = models.CharField(max_length=32, blank=True)
    stack_cover = models.CharField(max_length=32, blank=True)
    approximate_tons = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    field = models.CharField(max_length=128, blank=True)
    price_per_ton = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    freight = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        unique_together = [
            ("contract", "stack")
        ]  # don’t duplicate the same stack in the same contract
        indexes = [
            models.Index(fields=["contract"]),
            models.Index(fields=["stack"]),
            models.Index(fields=["stack_number"]),
        ]

    def __str__(self) -> str:
        return f"{self.contract.contract_key} · {self.stack_number}"
