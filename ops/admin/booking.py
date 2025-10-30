from django.contrib import admin
from ops.models import (
    Booking,
)


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "reference_no",
        "booking_number",
        "customer",
        "container_count",
        "vessel",
        "voyage",
        "departing_port",
        "destination_port",
        "status",
        "etd",
        "eta",
    )
    list_filter = ("status", "billing_units", "needs_fumigation", "etd", "eta")
    search_fields = (
        "booking_id",
        "reference_no",
        "booking_number",
        "vessel",
        "voyage",
        "departing_port",
        "destination_port",
        "terminal",
    )
    autocomplete_fields = ("customer",)
    date_hierarchy = "etd"
    ordering = ("-etd", "reference_no")
