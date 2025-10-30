# ops/models/farmer.py
from __future__ import annotations
from django.db import models


class Farmer(models.Model):
    # sheet: Farmer_Key
    class Region(models.TextChoices):
        BASIN = "Basin", "Basin"
        BURNS = "Burns", "Burns"
        CHRISTMAS_VALLEY = "Christmas Valley", "Christmas Valley"
        MADRAS = "Madras", "Madras"
        LAGRAND = "Lagrand", "Lagrand"  # keeping your exact spelling
        SOUTH_IDAHO = "South Idaho", "South Idaho"
        YAKIMA_VALLEY = "Yakima Valley", "Yakima Valley"

    key = models.CharField(
        "Farmer Key",
        max_length=32,
        unique=True,
        help_text="External key from sheet (e.g., 5a9b0b27).",
    )

    # sheet: Farmer Initials
    initials = models.CharField(
        "Farmer Initials",
        max_length=10,
        help_text="Short code (e.g., BRF, TD).",
    )

    # sheet: Name
    name = models.CharField(max_length=200)

    # sheet: Region
    region = models.CharField(
        max_length=120,
        choices=Region.choices,
        blank=True,
        null=True,
    )
    
    # sheet: Phone #
    phone = models.CharField("Phone #", max_length=40, blank=True, null=True)

    # sheet: Email
    email = models.EmailField(blank=True, null=True)

    # sheet: Address
    address = models.TextField(blank=True, null=True)

    # sheet: Notes
    notes = models.TextField(blank=True, null=True)

    # sheet: Spare 2
    spare_2 = models.TextField(blank=True, null=True)

    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)
        indexes = [
            models.Index(fields=["name"]),
            models.Index(fields=["region"]),
            models.Index(fields=["is_active"]),
        ]

    def __str__(self) -> str:
        return f"{self.initials} · {self.name}"
