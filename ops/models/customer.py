from __future__ import annotations
from django.core.validators import RegexValidator, URLValidator
from django.db import models
from django.core.validators import EmailValidator, RegexValidator

PHONE_VALIDATOR = RegexValidator(
    regex=r"^[0-9+()\-.\s]{6,}$",
    message="Enter a valid phone number (digits, +, (), -, . and spaces).",
)


class Customer(models.Model):
    # Primary key from your sheet (e.g., "2f4b3b7b")

    id = models.BigAutoField(primary_key=True)

    buyer_key = models.CharField(
        max_length=32,
        unique=True,
        null=True,
    )

    # Core fields
    company = models.CharField("Company", max_length=160)
    country = models.CharField("Country", max_length=80, blank=True)
    contact_person = models.CharField("Contact Person", max_length=120, blank=True)
    phone = models.CharField(
        "Phone #", max_length=64, blank=True, validators=[PHONE_VALIDATOR]
    )
    email = models.EmailField(
        "Email", max_length=254, blank=True, validators=[EmailValidator()]
    )
    notes = models.TextField("Notes", blank=True)
    initials = models.CharField(
        "Initials", max_length=8, blank=True
    )  # e.g., KAS, SH, SPO

    class Meta:
        verbose_name = "Customer"
        verbose_name_plural = "Customers"
        indexes = [
            models.Index(fields=["company"]),
            models.Index(fields=["country"]),
            models.Index(fields=["initials"]),
        ]

    def __str__(self) -> str:
        return f"{self.company} ({self.initials})" if self.initials else self.company
