# ops/admin/farmer.py
from django.contrib import admin
from ops.models import Farmer


@admin.register(Farmer)
class FarmerAdmin(admin.ModelAdmin):
    list_display = ("initials", "name", "region", "phone", "email", "is_active")
    list_filter = ("is_active", "region")
    search_fields = ("key", "initials", "name", "phone", "email", "address", "notes")
    ordering = ("name",)
