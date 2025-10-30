# ops\admin\customer.py

from django.contrib import admin
from ops.models import (
    Customer,
)


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "company",
        "initials",
        "country",
        "contact_person",
        "phone",
        "email",
    )
    list_filter = ("country",)
    search_fields = ("buyer_key", "company", "contact_person", "email", "initials")
    ordering = ("company",)
    fieldsets = (
        ("Identity", {"fields": ("buyer_key", "company", "initials", "country")}),
        ("Contacts", {"fields": ("contact_person", "phone", "email")}),
        ("Notes", {"fields": ("notes",)}),
    )
