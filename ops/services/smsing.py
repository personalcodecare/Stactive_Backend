# ops/services/smsing.py
from __future__ import annotations
from decimal import Decimal
from typing import Iterable, List, Tuple, Optional

from django.conf import settings
from twilio.rest import Client
from django.utils.timezone import now
from typing import Iterable, List, Union, Optional

def _sanitize_phone(num: str) -> Optional[str]:
    """Basic E.164-ish sanitizer for US numbers; keep + if provided."""
    if not num:
        return None
    s = "".join(ch for ch in num if ch.isdigit() or ch == "+")
    if s.startswith("+"):
        return s
    # If it's 11 digits and starts with '1', assume +1
    if len(s) == 11 and s.startswith("1"):
        return f"+{s}"
    # If it's 10 digits, assume US +1
    if len(s) == 10:
        return f"+1{s}"
    return None  # refuse odd formats; avoids Twilio errors

def _split_csv(value: Union[str, Iterable[str], None]) -> List[str]:
    """
    Accepts:
      - None
      - a single string like "+1555..., +1555..."
      - an iterable of strings, where each item may also be CSV
    Returns a flat list of trimmed strings.
    """
    if value is None:
        return []
    if isinstance(value, str):
        return [p.strip() for p in value.replace(";", ",").split(",") if p.strip()]

    out: List[str] = []
    for item in value:
        if not item:
            continue
        if isinstance(item, str):
            out.extend([p.strip() for p in item.replace(";", ",").split(",") if p.strip()])
        else:
            out.append(str(item).strip())
    return out

def _resolve_sms_recipients(extra: Union[str, Iterable[str], None] = None) -> List[str]:
    # settings.STACK_SMS_RECIPIENTS can be a list or a CSV string
    base_spec = getattr(settings, "STACK_SMS_RECIPIENTS", [])
    candidates = _split_csv(base_spec) + _split_csv(extra)

    # sanitize -> dedupe (preserve order)
    cleaned: List[str] = []
    for n in candidates:
        sn = _sanitize_phone(n)
        if sn:
            cleaned.append(sn)

    seen, out = set(), []
    for n in cleaned:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out

def _abs_url(path: str) -> Optional[str]:
    base = (getattr(settings, "FRONTEND_BASE_URL", "") or "").rstrip("/")
    if not base:
        return None
    return f"{base}{path}"

def _compute_tonnage(bale_count, est_abw) -> Optional[Decimal]:
    try:
        if bale_count and est_abw:
            return (Decimal(bale_count) * Decimal(est_abw)) / Decimal("2000")
    except Exception:
        pass
    return None

def _test_document_url(stack) -> Optional[str]:
    # Prefer cached URL fields from Upload if present
    u = getattr(stack, "uploads", None)
    if u is not None:
        up = stack.uploads.filter(role="test_pdf").first()
        if up:
            return getattr(up, "public_url_cached", "") or getattr(up, "s3_url_cached", "") or None
    # Fallback: if you store a direct URL in stack.test_document, return it if it looks like a URL
    td = getattr(stack, "test_document", "") or ""
    if td.startswith("http://") or td.startswith("https://"):
        return td
    return None

def render_stack_sms(stack) -> str:
    """
    Compose the SMS body. Keep it concise; Twilio will segment long messages.
    """
    stack_no = stack.stack_number or str(stack.id)
    farmer = getattr(getattr(stack, "farmer", None), "name", None) or stack.farmer_key or "—"
    field = stack.field_name or "—"
    grade = stack.grade or "—"
    product = getattr(getattr(stack, "product", None), "name", None) or stack.product_key or "—"
    cutting = stack.cutting or "—"
    bale_type = stack.bale_type or "—"
    bale_count = stack.bale_count or 0
    tons = _compute_tonnage(stack.bale_count, stack.est_abw)
    tons_str = f"{tons:.2f}" if tons is not None else "—"

    # Notes (trim)
    notes_full = (stack.stack_notes or "").strip()
    max_len = getattr(settings, "STACK_SMS_MAX_NOTES_CHARS", 300)
    if len(notes_full) > max_len:
        notes = notes_full[:max_len - 1] + "…"
    else:
        notes = notes_full or "—"

    # Links
    test_url = _test_document_url(stack) or "—"
    # Prefer explicit file_link; else point to SPA images page
    images_link = _abs_url(f"/stacks/{stack.id}/images") or "—"

    # Build message with your requested labels/ordering
    lines = [
        f"Stack # {stack_no}",
        f"Farmer: {farmer}",
        f"Field: {field}",
        f"Grade: {grade}",
        f"Product: {product}",
        f"Cutting: {cutting}",
        f"Bale Type: {bale_type}",
        f"Bale Count: {bale_count}",
        f"Tons: {tons_str}",
        f"Stack Notes: {notes}",
        f"Test Document: {test_url}",
        f"Images Link: {images_link}",
    ]
    return "\n\n".join(lines)

def send_sms_stack(stack, *, extra_recipients: Iterable[str] | None = None) -> Tuple[List[str], List[Tuple[str, str]]]:
    """
    Send the stack SMS to recipients from ENV (+ optional extra_recipients).
    Returns (sids, failures) where failures is list of (to, err).
    """
    if not getattr(settings, "STACK_SMS_ENABLED", True):
        return [], []

    account_sid = getattr(settings, "TWILIO_ACCOUNT_SID", "")
    auth_token = getattr(settings, "TWILIO_AUTH_TOKEN", "")
    if not account_sid or not auth_token:
        raise ValueError("Twilio credentials are not configured.")

    # Choose sender
    messaging_sid = getattr(settings, "TWILIO_MESSAGING_SERVICE_SID", "")
    from_number = getattr(settings, "TWILIO_FROM_NUMBER", "")

    if not messaging_sid and not from_number:
        raise ValueError("Configure TWILIO_MESSAGING_SERVICE_SID or TWILIO_FROM_NUMBER.")

    recipients = _resolve_sms_recipients(extra_recipients)
    if not recipients:
        raise ValueError("No SMS recipients configured.")

    body = render_stack_sms(stack)
    client = Client(account_sid, auth_token)

    sids: List[str] = []
    failures: List[Tuple[str, str]] = []

    for to in recipients:
        try:
            kwargs = {"to": to, "body": body}
            if messaging_sid:
                kwargs["messaging_service_sid"] = messaging_sid
            else:
                kwargs["from_"] = from_number
            msg = client.messages.create(**kwargs)
            sids.append(msg.sid)
        except Exception as e:
            failures.append((to, str(e)))

    return sids, failures

def _google_maps_link(stack) -> Optional[str]:
    """
    Return a Google Maps link based on stack.google_maps_url or lat/lon.
    """
    url = getattr(stack, "google_maps_url", None)
    if url:
        return url
    lat = getattr(stack, "lat", None)
    lon = getattr(stack, "lon", None)
    if lat is not None and lon is not None:
        return f"https://www.google.com/maps/?q={lat},{lon}"
    return None

def render_stack_coords_sms(stack) -> str:
    """
    Two-line coordinate SMS:
      Stack # <number>
      <google link or 'No coordinates'>
    """
    stack_no = stack.stack_number or str(stack.id)
    g = _google_maps_link(stack) or "No coordinates"
    # EXACTLY two lines as requested
    return f"Stack # {stack_no}\n{g}"

def send_sms_stack_coords(
    stack,
    *,
    extra_recipients: Iterable[str] | None = None
) -> Tuple[List[str], List[Tuple[str, str]]]:
    """
    Send the coordinate-only SMS (Stack # + Google Link) to recipients
    from ENV (+ optional extra_recipients).
    Returns (sids, failures) like the full sender.
    """
    if not getattr(settings, "STACK_SMS_ENABLED", True):
        return [], []

    account_sid = getattr(settings, "TWILIO_ACCOUNT_SID", "")
    auth_token = getattr(settings, "TWILIO_AUTH_TOKEN", "")
    if not account_sid or not auth_token:
        raise ValueError("Twilio credentials are not configured.")

    # Prefer Messaging Service SID; fall back to FROM number
    messaging_sid = getattr(settings, "TWILIO_MESSAGING_SERVICE_SID", "")
    from_number = getattr(settings, "TWILIO_FROM_NUMBER", "")
    if not messaging_sid and not from_number:
        raise ValueError("Configure TWILIO_MESSAGING_SERVICE_SID or TWILIO_FROM_NUMBER.")

    recipients = _resolve_sms_recipients(extra_recipients)
    if not recipients:
        raise ValueError("No SMS recipients configured.")

    body = render_stack_coords_sms(stack)
    client = Client(account_sid, auth_token)

    sids: List[str] = []
    failures: List[Tuple[str, str]] = []

    for to in recipients:
        try:
            kwargs = {"to": to, "body": body}
            if messaging_sid:
                kwargs["messaging_service_sid"] = messaging_sid
            else:
                kwargs["from_"] = from_number
            msg = client.messages.create(**kwargs)
            sids.append(msg.sid)
        except Exception as e:
            failures.append((to, str(e)))

    return sids, failures