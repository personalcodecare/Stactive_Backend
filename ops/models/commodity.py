from __future__ import annotations
from django.db import models


class Commodity(models.Model):
    # e.g., "Alfalfa", "Timothy", etc. — keep unique for clean lookups
    name = models.CharField(max_length=120, unique=True)
    # optional fields you may want later:
    category = models.CharField(
        max_length=120, blank=True, null=True
    )  # e.g., "Grass", "Legume"
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, null=True)

    class Meta:
        ordering = ("name",)
        indexes = [models.Index(fields=["name", "is_active"])]

    def __str__(self) -> str:
        return self.name
