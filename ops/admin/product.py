# ops/admin/product.py
from django.contrib import admin
from ops.models import Product


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("initials", "name", "key", "is_active")
    list_filter = ("is_active",)
    search_fields = ("key", "name", "initials")
    ordering = ("name",)
