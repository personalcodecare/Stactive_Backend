from django.contrib import admin
from ops.models import (
    Stack,
)


@admin.register(Stack)
class StackAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "stack_number",
        "status",
        "grade",
        "bale_count",
        "est_abw",
        "price",
        "short_location",
        "purchase_date",
    )
    list_filter = (
        "status",
        "grade",
        "cut_year",
        "cutting",
        "bale_type",
        "tarp_details",
        "gmo_seed",
        "purchase_date",
    )
    search_fields = (
        "stack_key",
        "stack_number",
        "field_name",
        "buyers",
        "contract",
        "contract_remarks",
        "stack_notes",
    )
    readonly_fields = ("maps_link",)
    ordering = ("-purchase_date", "stack_number")

    fieldsets = (
        (
            "Identity",
            {
                "fields": (
                    "stack_key",
                    "status",
                    "stack_number",
                    "farmer_key",
                    "field_name",
                )
            },
        ),
        (
            "Classification",
            {
                "fields": (
                    "grade",
                    "cut_year",
                    "cutting",
                    "bale_type",
                    "tarp_details",
                )
            },
        ),
        (
            "Counts / Weights / Price",
            {"fields": ("bale_count", "est_abw", "price", "stack_freight")},
        ),
        ("Location", {"fields": ("lat", "lon", "maps_link", "map_link")}),
        (
            "Docs & Links",
            {"fields": ("test_document", "gmo_seed", "file_link", "image_paths")},
        ),
        (
            "Contracts",
            {
                "fields": (
                    "contract",
                    "contract_remarks",
                    "contract_build_date",
                    "purchase_date",
                )
            },
        ),
        (
            "Notes / Meta",
            {
                "fields": (
                    "stack_notes",
                    "buyers",
                    "trigger",
                    "date_stamp",
                    "count_up",
                    "stem",
                    "color",
                    "leaf",
                    "texture",
                )
            },
        ),
    )

    def short_location(self, obj: Stack):
        if obj.lat is None or obj.lon is None:
            return "—"
        return f"{obj.lat:.6f}, {obj.lon:.6f}"

    short_location.short_description = "Lat, Lon"

    def maps_link(self, obj: Stack):
        url = obj.google_maps_url
        if not url:
            return "—"
        return admin.utils.format_html(
            '<a href="{}" target="_blank">Open in Maps</a>', url
        )

    maps_link.short_description = "Google Maps"
