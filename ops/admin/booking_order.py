# ops/admin/booking_order.py
from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html
from django.utils.http import urlencode
from django.db import transaction
from django.utils.html import format_html, format_html_join
from ops.models import BookingOrder, SaleBookingOrder
from ops.services.booking_setup import setup_booking_and_containers


class SaleBookingOrderInline(admin.TabularInline):
    model = SaleBookingOrder
    extra = 1
    autocomplete_fields = ("sale",)


@admin.register(BookingOrder)
class BookingOrderAdmin(admin.ModelAdmin):
    list_display = (
        "id","orders_id","booking_ref","booking","customer",
        "container_count","product","units","rate_per_mt","view_containers_link",
    )
    list_filter = ("units","product")
    search_fields = ("orders_id","booking_ref","notes")
    autocomplete_fields = ("booking","customer","stack")
    inlines = [SaleBookingOrderInline]
    actions = ["action_resync_booking_and_containers"]

    # 🚨 add this so the preview is efficient (no N+1)
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related("booking").prefetch_related("booking__containers")

    # 👇 add this read-only field to show assigned containers
    readonly_fields = ("orders_id","booking","containers_preview")

    fieldsets = (
        (None, {
            "fields": (
                ("orders_id","booking_ref","booking"),
                ("customer","product","units","rate_per_mt","container_count"),
            )
        }),
        ("Assigned Containers", {"fields": ("containers_preview",)}),  # << here
    )

    def containers_preview(self, obj: BookingOrder):
        """HTML table of containers assigned via booking."""
        if not obj.booking_id:
            return "—"
        rows = (
            obj.booking.containers
              .all()
              .order_by("sequence_no", "id")
              .values_list("sequence_no","container_id","container_no","booking_ref","reference_no")
        )
        if not rows:
            return "—"

        header = format_html(
            "<table style='width:100%;border-collapse:collapse'>"
            "<thead><tr>"
            "<th style='text-align:left;padding:4px;border-bottom:1px solid #ddd'>Seq</th>"
            "<th style='text-align:left;padding:4px;border-bottom:1px solid #ddd'>Container ID</th>"
            "<th style='text-align:left;padding:4px;border-bottom:1px solid #ddd'>ISO #</th>"
            "<th style='text-align:left;padding:4px;border-bottom:1px solid #ddd'>Booking #</th>"
            "<th style='text-align:left;padding:4px;border-bottom:1px solid #ddd'>Reference #</th>"
            "</tr></thead><tbody>"
        )
        body = format_html_join(
            "",
            "<tr>"
            "<td style='padding:4px;border-bottom:1px solid #f3f3f3'>{}</td>"
            "<td style='padding:4px;border-bottom:1px solid #f3f3f3'>{}</td>"
            "<td style='padding:4px;border-bottom:1px solid #f3f3f3'>{}</td>"
            "<td style='padding:4px;border-bottom:1px solid #f3f3f3'>{}</td>"
            "<td style='padding:4px;border-bottom:1px solid #f3f3f3'>{}</td>"
            "</tr>",
            rows,
        )
        footer = format_html("</tbody></table>")

        # Optional: link to full list filtered by this booking
        url = (
            reverse("admin:ops_container_changelist")
            + "?"
            + urlencode({"booking__id__exact": obj.booking_id})
        )
        link = format_html(
            "<div style='margin-top:6px'><a href=\"{}\">Open full container list</a></div>", url
        )
        return format_html("{}{}{}{}", header, body, footer, link)

    containers_preview.short_description = "Containers assigned to this order"

    # keep your link in list view
    def view_containers_link(self, obj):
        if not obj.booking_id:
            return "—"
        url = reverse("admin:ops_container_changelist") + "?" + urlencode(
            {"booking__id__exact": obj.booking_id}
        )
        return format_html('<a href="{}">View</a>', url)
    view_containers_link.short_description = "Containers"

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        setup_booking_and_containers(obj, reset_existing=not change)

    @admin.action(description="Resync booking & containers")
    def action_resync_booking_and_containers(self, request, queryset):
        for order in queryset:
            setup_booking_and_containers(order, reset_existing=False)
        self.message_user(request, "Resynced selected booking orders.", level=messages.SUCCESS)
