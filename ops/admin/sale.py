from django.contrib import admin
from ops.models import (
    Sale,
)


@admin.register(Sale)
class SaleAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "sale_number",
        "sale_date",
        "customer",
        "product",
        "type_grade",
        "containers",
        "shipped",
        "containers_left",
        "sale_status",
        "margin",
    )
    list_filter = ("sale_status", "type_grade", "product", "sale_date")
    search_fields = ("sales_key", "sale_number", "notes")
    autocomplete_fields = ("customer", "stack")
    ordering = ("-sale_date", "sale_number")

    fieldsets = (
        ("Identity", {"fields": ("sales_key", "sale_number", "sale_date")}),
        ("Parties / Items", {"fields": ("customer", "stack", "product", "type_grade")}),
        (
            "Commercials",
            {
                "fields": (
                    "purchase_price",
                    "sale_price",
                    "price_structure",
                    "margin",
                    "tons",
                )
            },
        ),
        (
            "Logistics",
            {
                "fields": (
                    "containers",
                    "shipped",
                    "containers_left",
                    "sale_status",
                    "status_date",
                )
            },
        ),
        ("Notes", {"fields": ("notes",)}),
    )
