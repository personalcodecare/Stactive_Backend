# ops/models/stack.py
from __future__ import annotations
from django.core.validators import MinValueValidator, URLValidator
from django.contrib.postgres.fields import ArrayField
from django.db import models
from decimal import Decimal, ROUND_FLOOR
from django.contrib.contenttypes.fields import GenericRelation
from django.conf import settings
from ops.models.uploads import _get_s3_client  # reuse cached S3 client

STATUS_CHOICES = [
    ("1:New", "1:New"),
    ("2:Pending", "2:Pending"),
    ("3:In Process", "3:In Process"),
    ("4:Completed", "4:Completed"),
]

GMO_CHOICES = [
    ("Yes", "Yes"),
    ("No", "No"),
    ("Do Not Know", "Do Not Know"),
]

BALE_TYPE_CHOICES = [
    ("2 Tie", "2 Tie"),
    ("3 Tie", "3 Tie"),
    ("3 X 4", "3 X 4"),
    ("4 X 4", "4 X 4"),
]

TARP_CHOICES = [
    ("No Tarp", "No Tarp"),
    ("Top Tarp", "Top Tarp"),
    ("Complete Wrap", "Complete Wrap"),
    ("Barn", "Barn"),
]

GRADE_CHOICES = [
    ("Export", "Export"),
    ("Dairy", "Dairy"),
    ("Feeder", "Feeder"),
    ("Supreme", "Supreme"),
    ("Premium", "Premium"),
    ("Low Premium", "Low Premium"),
    ("Standard", "Standard"),
    ("Economy", "Economy"),
    ("#1", "#1"),
]

CUTTING_CHOICES = [
    ("1st", "1st"),
    ("2nd", "2nd"),
    ("3rd", "3rd"),
    ("4th", "4th"),
    ("5th", "5th"),
]

CONTAINER_TON_CAPACITY = getattr(settings, "CONTAINER_TON_CAPACITY", Decimal("28"))
LB_PER_TON = Decimal("2000")


class Stack(models.Model):
    # --- Keys / IDs ---
    id = models.BigAutoField(primary_key=True)
    stack_key = models.CharField(max_length=32, unique=True, null=True)

    # --- Status & descriptors ---
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="1:New")
    farmer_key = models.CharField(max_length=64, blank=True)

    farmer = models.ForeignKey(
        "ops.Farmer",
        on_delete=models.PROTECT,
        related_name="stacks",
        null=True,
        blank=True,
        help_text="Owning farmer (PROTECT on delete).",
    )

    field_name = models.CharField(max_length=128, blank=True)
    stack_number = models.CharField(max_length=64, blank=True)
    grade = models.CharField(
        max_length=64,
        choices=GRADE_CHOICES,
        blank=True,
        help_text="Select a grade or leave blank.",
    )
    product_key = models.CharField(max_length=64, blank=True)
    product = models.ForeignKey(
        "ops.Product",
        on_delete=models.PROTECT,
        related_name="stacks",
        null=True,
        blank=True,
        help_text="Product for this stack (PROTECT on delete).",
    )
    cut_year = models.CharField(max_length=8, blank=True)
    cutting = models.CharField(
        max_length=16,
        choices=CUTTING_CHOICES,
        blank=True,
        help_text="Hay cutting number.",
    )
    bale_type = models.CharField(max_length=32, choices=BALE_TYPE_CHOICES, blank=True)
    tarp_details = models.CharField(max_length=32, choices=TARP_CHOICES, blank=True)

    # --- Counts / weights / prices ---
    bale_count = models.PositiveIntegerField(default=0, validators=[MinValueValidator(0)])
    est_abw = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(0)],
    )
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    stack_freight = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )

    # --- Location ---
    lat = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    lon = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)

    # --- Contract & dates ---
    contract = models.CharField(max_length=128, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    contract_remarks = models.TextField(blank=True)
    contract_build_date = models.DateField(null=True, blank=True)

    # --- Docs / links ---
    test_document = models.CharField(max_length=128, blank=True)
    gmo_seed = models.CharField(max_length=16, choices=GMO_CHOICES, blank=True, default="")
    file_link = models.URLField(max_length=600, blank=True)
    map_link = models.URLField(max_length=600, blank=True)

    # --- Images ---
    image_paths = ArrayField(
        base_field=models.CharField(max_length=600, validators=[URLValidator()], blank=True),
        default=list,
        blank=True,
        help_text="List of image URLs/paths for this stack.",
    )

    # --- Notes / meta ---
    stack_notes = models.TextField(blank=True)
    buyers = models.CharField(max_length=256, blank=True)
    trigger = models.BooleanField(default=False)
    date_stamp = models.DateField(null=True, blank=True)
    count_up = models.PositiveIntegerField(default=0, validators=[MinValueValidator(0)])

    # --- Qualitative attributes ---
    stem = models.CharField(max_length=64, blank=True)
    color = models.CharField(max_length=64, blank=True)
    leaf = models.CharField(max_length=64, blank=True)
    texture = models.CharField(max_length=64, blank=True)

    # --- Uploads relation (images, PDFs, etc.) ---
    uploads = GenericRelation(
        "ops.Upload",
        content_type_field="owner_ct",
        object_id_field="owner_id",
        related_query_name="stack",
    )

    contracts = models.ManyToManyField(
        "ops.Contract",
        through="ops.ContractLine",
        related_name="stacks",
    )

    class Meta:
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["stack_number"]),
            models.Index(fields=["grade"]),
            models.Index(fields=["cut_year"]),
        ]
        verbose_name = "Stack"
        verbose_name_plural = "Stacks"

    def __str__(self) -> str:
        return f"{self.stack_number or self.stack_key} · {self.status}"

    # -------- Helpers --------
    @property
    def google_maps_url(self) -> str | None:
        if self.lat is None or self.lon is None:
            return None
        return f"https://www.google.com/maps/?q={self.lat},{self.lon}"

    # --- Upload accessors ---
    @property
    def images(self):
        """All uploads with role=image"""
        return self.uploads.filter(role="image")

    @property
    def pdfs(self):
        """All uploads with role=test_pdf"""
        return self.uploads.filter(role="test_pdf")

    @property
    def test_pdf(self):
        """First test PDF (main one shown in StackPdfPage)"""
        return self.uploads.filter(role="test_pdf").first()

    # --- Coordinates parsing ---
    def set_latlon_from_string(self, s: str | None):
        if not s:
            return
        try:
            parts = [p.strip() for p in s.split(",")]
            if len(parts) == 2:
                self.lat = Decimal(parts[0])
                self.lon = Decimal(parts[1])
        except Exception:
            pass

    # --- Computed tonnage & containers ---
    @property
    def tons_sold(self) -> Decimal:
        """Calculate tons sold from related orders"""
        from ops.models import Order
        total_tons = Order.objects.filter(stack=self).aggregate(
            total=models.Sum('tons')
        )['total'] or Decimal("0")
        return total_tons

    @property
    def bale_weight_tons(self) -> Decimal:
        bc = Decimal(self.bale_count or 0)
        abw = self.est_abw or Decimal("0")
        tons = (bc * abw) / LB_PER_TON
        return tons.quantize(Decimal("0.01"))

    @property
    def stack_tonnage(self) -> Decimal:
        tons = self.bale_weight_tons - (self.tons_sold or Decimal("0"))
        if tons < 0:
            tons = Decimal("0")
        return tons.quantize(Decimal("0.01"))

    @property
    def containers(self) -> Decimal:
        cap = CONTAINER_TON_CAPACITY or Decimal("28")
        if cap <= 0:
            return Decimal("0.0")
        ratio = (self.stack_tonnage / cap)
        half_steps = (ratio * 2).to_integral_value(rounding=ROUND_FLOOR)
        val = (half_steps / Decimal("2"))
        return val.quantize(Decimal("0.0"))

    @property
    def containers_ceil_half(self) -> Decimal:
        from decimal import ROUND_CEILING
        cap = CONTAINER_TON_CAPACITY or Decimal("28")
        if cap <= 0:
            return Decimal("0.0")
        ratio = (self.stack_tonnage / cap)
        half_steps = (ratio * 2).to_integral_value(rounding=ROUND_CEILING)
        val = (half_steps / Decimal("2"))
        return val.quantize(Decimal("0.0"))

    @property
    def containers_sold(self) -> Decimal:
        """Calculate containers sold from related orders"""
        from ops.models import Order
        total_containers = Order.objects.filter(stack=self).aggregate(
            total=models.Sum('container_count')
        )['total'] or Decimal("0")
        return Decimal(total_containers)

    @property
    def containers_left(self) -> Decimal:
        """Calculate containers left: [Containers] - [Containers Sold]"""
        return self.containers - self.containers_sold

    @property
    def year(self) -> str:
        """Extract year from date_stamp as YY format"""
        if self.date_stamp:
            return str(self.date_stamp.year)[-2:]  # Last 2 digits of year
        return ""

    @property
    def cut_number(self) -> int:
        """Convert cutting text to number (1st=1, 2nd=2, etc.)"""
        cutting_map = {
            "1st": 1,
            "2nd": 2, 
            "3rd": 3,
            "4th": 4,
            "5th": 5
        }
        return cutting_map.get(self.cutting, 0)

    @property
    def stack_coordinates(self) -> str:
        """Get stack coordinates as string"""
        if self.lat is not None and self.lon is not None:
            return f"{self.lat},{self.lon}"
        return ""

    @property
    def related_orders(self):
        """Get related orders for this stack"""
        from ops.models import Order
        return Order.objects.filter(stack=self)

    @property
    def related_sales(self):
        """Get related sales for this stack"""
        from ops.models import Sale
        return Sale.objects.filter(stack=self)

    @property
    def coordinates(self) -> str:
        """Alias for stack_coordinates"""
        return self.stack_coordinates

    @property
    def google_link(self) -> str:
        """Generate Google Maps link from coordinates"""
        if self.stack_coordinates:
            # Remove spaces and create Google Maps URL
            coords = self.stack_coordinates.replace(" ", "")
            return f"https://www.google.com/maps/?q={coords}"
        return ""

    @property
    def containers_remaining(self) -> Decimal:
        """Calculate containers remaining with special logic for small differences"""
        diff = abs(self.containers - self.containers_sold)
        if diff <= Decimal("0.5"):
            return Decimal("0")
        return self.containers - self.containers_sold

    # --- Auto-numbering ---
    def save(self, *args, **kwargs):
        """Automatically generate stack_number if not set (ST-000001, ST-000002, …)"""
        if not self.stack_number:
            last_stack = Stack.objects.aggregate(models.Max("id"))["id__max"] or 0
            next_id = last_stack + 1
            self.stack_number = f"ST-{next_id:06d}"
        super().save(*args, **kwargs)

    # --- Delete handling ---
    def delete(self, *args, **kwargs):
        """Delete S3 objects and related uploads before removing the Stack."""
        from ops.models.uploads import Upload

        uploads = list(self.uploads.all())

        # Delete S3 objects
        for upload in uploads:
            try:
                client = _get_s3_client(upload.region)
                client.delete_object(Bucket=upload.bucket, Key=upload.key)
            except Exception as e:
                print(f"⚠️ Failed to delete S3 object {upload.key}: {e}")

        # Delete upload records
        Upload.objects.filter(id__in=[u.id for u in uploads]).delete()

        # Delete the stack
        super().delete(*args, **kwargs)
