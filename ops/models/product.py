# ops/models/product.py
from __future__ import annotations
from django.db import models


class Product(models.Model):
    # sheet: Product_Key
    key = models.CharField(
        "Product Key",
        max_length=32,
        unique=True,
        db_index=True,
        help_text="External key from sheet (e.g., 1er45).",
    )

    # sheet: Product
    name = models.CharField(
        max_length=200,
        unique=True,
        help_text="Product name (e.g., Alfalfa, Timothy, Bluegrass)",
    )

    # sheet: Initials
    initials = models.CharField(
        "Initials",
        max_length=10,
        help_text="Short code (e.g., A, TM, BG).",
    )

    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)
        indexes = [
            models.Index(fields=["name"]),
            models.Index(fields=["initials"]),
            models.Index(fields=["is_active"]),
        ]

    def __str__(self) -> str:
        return f"{self.initials} · {self.name}"
