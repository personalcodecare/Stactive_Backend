# ops/services/contracting.py
from __future__ import annotations
from decimal import Decimal
from typing import Iterable, Mapping, Optional, Dict, Any, List

from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.contrib.contenttypes.models import ContentType

from ops.models import Contract, ContractLine, Stack, Farmer, Upload, Product


def _commodity_from_ids(product_map: Dict[int, Product], product_id: Optional[int], fallback_key: str | None) -> str:
    """
    Compose a commodity string from a product id using either Product.product_name or Product.name,
    falling back to the stack's product_key if needed.
    """
    prod = product_map.get(product_id) if product_id else None
    name = (
        getattr(prod, "product_name", None)
        or getattr(prod, "name", None)
        or (fallback_key or "")
    )
    return str(name)[:128]


@transaction.atomic
def create_contract_from_selection_by_ids(
    stack_ids: Iterable[int],
    *,
    remarks: str = "",
    status: str = "draft",
    date=None,
    default_price_per_ton: Optional[Decimal] = None,
    default_freight: Optional[Decimal] = None,
    per_line: Optional[Mapping[int, Mapping[str, Optional[Decimal]]]] = None,  # {stack_id: {"price_per_ton": D, "freight": D}}
    attach_upload_id: Optional[int] = None,
    stamp_stacks: bool = True,
    forbid_duplicate: bool = False,
    expected_farmer_id: Optional[int] = None,
) -> Contract:
    """
    Build a Contract from stack IDs in a single transaction (full rollback on error).

    - Locks only Stack rows (no joins) with SELECT ... FOR UPDATE
    - Validates all stacks belong to the same farmer (+ optional expected_farmer_id)
    - Loads Farmer/Product via separate queries (avoids outer-join FOR UPDATE error)
    - Snapshots stack fields into ContractLine
    - Caches totals on Contract
    - Optionally stamps stacks with contract metadata
    - Optionally re-assigns an existing Upload as contract PDF
    """
    ids: List[int] = list(dict.fromkeys(stack_ids))  # de-dup while preserving order
    if not ids:
        raise ValidationError("No stacks provided.")

    # Lock stacks during the transaction — IMPORTANT: no select_related() here.
    stacks: List[Stack] = list(
        Stack.objects.filter(id__in=ids).order_by("id").select_for_update()
    )
    if len(stacks) != len(ids):
        raise ValidationError("One or more stacks not found.")

    # Same farmer constraint
    farmer_ids = {s.farmer_id for s in stacks}
    if len(farmer_ids) != 1:
        raise ValidationError("All stacks must belong to the same farmer.")
    farmer_id = next(iter(farmer_ids))

    if expected_farmer_id is not None and expected_farmer_id != farmer_id:
        raise ValidationError("farmer_id does not match stacks' farmer.")

    if forbid_duplicate:
        if ContractLine.objects.filter(stack_id__in=ids).exists():
            raise ValidationError("One or more stacks are already on a contract.")

    # Load related data in separate queries (no joins in the FOR UPDATE query)
    farmer_map: Dict[int, Farmer] = Farmer.objects.in_bulk([farmer_id])
    product_ids = [s.product_id for s in stacks if s.product_id]
    product_map: Dict[int, Product] = Product.objects.in_bulk(product_ids)

    farmer: Farmer = farmer_map.get(farmer_id)  # type: ignore
    if not farmer:
        raise ValidationError("Farmer not found for selected stacks.")

    contract = Contract.objects.create(
        farmer=farmer,
        seller_name=getattr(farmer, "name", "") or "",
        address=getattr(farmer, "address", "") or "",
        phone_number=getattr(farmer, "phone", "")
        or getattr(farmer, "phone_number", "")
        or "",
        remarks=remarks or "",
        status=status or "draft",
        date=date or timezone.now().date(),
    )

    per_line = per_line or {}
    total_bales = 0
    total_tons = Decimal("0.00")

    for s in stacks:
        # Compute approximate tons (use model property if present)
        approx_tons = getattr(s, "stack_tonnage", None)
        if approx_tons is None:
            approx_tons = (Decimal(s.bale_count or 0) * Decimal(s.est_abw or 0)) / Decimal(2000)

        overrides = per_line.get(s.id, {}) or {}
        price_per_ton = overrides.get("price_per_ton", default_price_per_ton)
        freight = overrides.get("freight", default_freight)

        line_kwargs: Dict[str, Any] = dict(
            contract=contract,
            stack=s,
            stack_number=s.stack_number or s.stack_key or f"Stack {s.id}",
            commodity=_commodity_from_ids(product_map, s.product_id, s.product_key),
            product=product_map.get(s.product_id) if s.product_id else None,
            bale_count=s.bale_count or 0,
            cutting=s.cutting or "",
            bale_type=s.bale_type or "",
            stack_cover=s.tarp_details or "",
            approximate_tons=approx_tons,
            field=s.field_name or "",
            price_per_ton=price_per_ton,
            remarks=s.contract_remarks or "",
        )

        # Persist per-line freight if your ContractLine has it
        if hasattr(ContractLine, "freight"):
            line_kwargs["freight"] = freight

        cl = ContractLine.objects.create(**line_kwargs)

        total_bales += cl.bale_count
        total_tons += Decimal(cl.approximate_tons or 0)

    # Cache totals on the contract
    contract.total_bales = total_bales
    contract.total_approx_tons = total_tons
    contract.save(update_fields=["total_bales", "total_approx_tons"])

    # Optionally stamp stacks with contract info
    if stamp_stacks:
        for s in stacks:
            s.contract = contract.contract_key or ""
            s.contract_build_date = timezone.now().date()
            s.save(update_fields=["contract", "contract_build_date"])

    # Optionally re-assign an existing upload as the contract PDF
    if attach_upload_id:
        try:
            u = Upload.objects.select_for_update().get(id=attach_upload_id)
        except Upload.DoesNotExist:
            raise ValidationError("pdf_upload_id does not exist.")
        u.owner_ct = ContentType.objects.get_for_model(Contract)
        u.owner_id = contract.id
        u.role = "contract_pdf"
        u.save(update_fields=["owner_ct", "owner_id", "role"])

    return contract


# Convenience wrappers (optional)
@transaction.atomic
def create_contract_from_selection(
    stacks: Iterable[Stack],
    **kwargs,
) -> Contract:
    return create_contract_from_selection_by_ids([s.id for s in stacks], **kwargs)


@transaction.atomic
def create_contract_from_stacks(
    stacks: Iterable[Stack],
    *,
    remarks: str = "",
    date=None,
    price_overrides: Optional[Mapping[int, Decimal]] = None,
) -> Contract:
    stacks = list(stacks)
    if not stacks:
        raise ValidationError("No stacks provided.")
    # Legacy simpler path: no freight handling, minimal features
    farmer_ids = {s.farmer_id for s in stacks}
    if len(farmer_ids) != 1:
        raise ValidationError("All stacks in a contract must belong to the same farmer.")

    farmer: Farmer = Farmer.objects.get(id=next(iter(farmer_ids)))
    contract = Contract.objects.create(
        farmer=farmer,
        seller_name=getattr(farmer, "name", "") or "",
        address=getattr(farmer, "address", "") or "",
        phone_number=getattr(farmer, "phone", "")
        or getattr(farmer, "phone_number", "")
        or "",
        remarks=remarks or "",
        date=date or timezone.now().date(),
    )

    price_overrides = price_overrides or {}
    product_map: Dict[int, Product] = Product.objects.in_bulk(
        [s.product_id for s in stacks if s.product_id]
    )

    for s in stacks:
        approx_tons = getattr(s, "stack_tonnage", None)
        if approx_tons is None:
            approx_tons = (Decimal(s.bale_count or 0) * Decimal(s.est_abw or 0)) / Decimal(2000)

        ContractLine.objects.create(
            contract=contract,
            stack=s,
            stack_number=s.stack_number or s.stack_key or "",
            commodity=_commodity_from_ids(product_map, s.product_id, s.product_key),
            product=product_map.get(s.product_id) if s.product_id else None,
            bale_count=s.bale_count or 0,
            cutting=s.cutting or "",
            bale_type=s.bale_type or "",
            stack_cover=s.tarp_details or "",
            approximate_tons=approx_tons,
            field=s.field_name or "",
            price_per_ton=price_overrides.get(s.id, s.price),
            remarks=s.contract_remarks or "",
        )

    contract.recalc_totals(save=True)
    return contract
