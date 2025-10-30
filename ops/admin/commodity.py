from django.contrib import admin
from ops.models import (
    Commodity,
)


@admin.register(Commodity)
class CommodityAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "is_active")
    list_filter = ("is_active", "category")
    search_fields = ("name",)
    ordering = ("name",)
