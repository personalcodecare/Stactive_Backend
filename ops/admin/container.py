# ops\admin\container.py

from django.contrib import admin
from ops.models import (
    Container,
)


@admin.register(Container)
class ContainerAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "container_id",
        "reference_no",
        "booking",
        "customer",
        "commodity",
        "press_date",
        "cutoff",
        "container_no",
        "net_weight",
        "bale_count",
        "average_bale_weight",
        "completed",
    )
    list_filter = (
        "completed",
        "commodity",
        "press_date",
        "cutoff",
    )
    search_fields = (
        "container_id",
        "reference_no",
        "container_no",
        "delivery_port",
        "empty_port",
        "seal_no",
    )
    autocomplete_fields = ("customer", "booking", "commodity")
    readonly_fields = ("net_weight", "average_bale_weight")
    fieldsets = (
        ("Identity", {"fields": ("container_id", "reference_no")}),
        ("Booking", {"fields": ("booking_ref", "booking", "bkg_notes")}),
        ("Scheduling", {"fields": ("doc_cut", "cutoff", "erd")}),
        (
            "Ops Timestamps",
            {
                "fields": (
                    "hay_in",
                    "press_date",
                    "driver_in",
                    "date_in",
                    "driver_out",
                    "date_out",
                    "empty_dispatch",
                )
            },
        ),
        (
            "Routing",
            {
                "fields": (
                    "shipping_line",
                    "vessel",
                    "country",
                    "delivery_port",
                    "empty_port",
                )
            },
        ),
        (
            "Customer / Packaging",
            {"fields": ("customer", "commodity", "press", "logo", "packaging")},
        ),
        ("Stacks", {"fields": ("stack_ordered", "stack_assigned")}),
        (
            "Weights",
            {
                "fields": (
                    "gross_weight",
                    "tare_weight",
                    "net_weight",
                    "bale_count",
                    "average_bale_weight",
                )
            },
        ),
        ("Identifiers", {"fields": ("container_no", "seal_no")}),
        (
            "Status / Notes",
            {"fields": ("completed", "dispatch_notes", "spare", "trigger")},
        ),
    )
    ordering = ("-press_date", "reference_no")
