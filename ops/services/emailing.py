# ops/services/emailing.py
from decimal import Decimal
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils.timezone import now
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from typing import Iterable, List


def _abs_url(path: str, frontend_base: str, request=None) -> str | None:
    """
    Build an absolute URL for emails:
    - Prefer settings.FRONTEND_BASE_URL (no trailing slash)
    - Fall back to request.build_absolute_uri if available
    """
    frontend_base = (frontend_base or "").rstrip("/")
    if frontend_base:
        return f"{frontend_base}{path}"
    if request is not None:
        return request.build_absolute_uri(path)
    return None


def send_stack_to_user(stack, user, request=None):
    """
    Send an HTML-only email with stack info to the logged-in user.
    """
    if not user or not user.email:
        raise ValueError("Destination user has no email address.")

    subject = f"[Stacks] {stack.stack_number or stack.id} — {stack.status}"
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@example.com")

    frontend_base = getattr(settings, "FRONTEND_BASE_URL", "")

    # Absolute links for email
    stack_url = _abs_url(f"/stacks/{stack.id}", frontend_base, request)
    images_url = _abs_url(f"/stacks/{stack.id}/images", frontend_base, request)

    ctx = {
        "stack": stack,
        "stack_url": stack_url,
        "images_url": images_url,  # <- used by the template
        "google_maps_url": getattr(stack, "google_maps_url", None),
        "logo_url": getattr(settings, "STACTIVE_EMAIL_LOGO_URL", ""),
        "site_url": getattr(settings, "STACTIVE_SITE_URL", ""),
    }

    html = render_to_string("email/stack_info.html", ctx)

    msg = EmailMessage(subject, html, from_email, [user.email])
    msg.content_subtype = "html"
    msg.send(fail_silently=False)


def send_stack_to_office(stack, recipients: list[str], request=None):
    """
    Office-friendly email: compact table, absolute links, no image grid.
    `recipients` is a list of email strings (e.g., office distro).
    """
    if not recipients:
        raise ValueError("No recipients provided.")

    subject = (
        f"[Stactive • Office] Stack {stack.stack_number or stack.id} — {stack.status}"
    )
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@example.com")
    frontend_base = getattr(settings, "FRONTEND_BASE_URL", "")

    stack_url = _abs_url(f"/stacks/{stack.id}", frontend_base, request)
    images_url = _abs_url(f"/stacks/{stack.id}/images", frontend_base, request)

    # Test doc URL (use your cached URL fields if present)
    test_u = stack.uploads.filter(role="test_pdf").first()
    test_doc_url = (
        getattr(test_u, "public_url_cached", "")
        or getattr(test_u, "s3_url_cached", "")
        or None
    )

    # Compute tonnage if bale_count and est_abw present
    tonnage = None
    try:
        if stack.bale_count and stack.est_abw:
            # est_abw is per-bale in pounds, 2000 lb per ton
            tonnage = (Decimal(stack.bale_count) * Decimal(stack.est_abw)) / Decimal(
                "2000"
            )
    except Exception:
        tonnage = None

    ctx = {
        "stack": stack,
        "stack_url": stack_url,
        "images_url": images_url,
        "test_doc_url": test_doc_url,
        "tonnage": tonnage,
        "generated_at": now().strftime("%Y-%m-%d %H:%M %Z"),
        "logo_url": getattr(settings, "STACTIVE_EMAIL_LOGO_URL", ""),
        "site_url": getattr(settings, "STACTIVE_SITE_URL", ""),
    }

    html = render_to_string("email/stack_info_office.html", ctx)
    msg = EmailMessage(subject, html, from_email, recipients)
    msg.content_subtype = "html"
    msg.send(fail_silently=False)


def expand_office_recipients(
    spec: str | Iterable[str], user_email: str | None
) -> List[str]:
    """
    Expand a recipients spec into a deduped, validated list of emails.
    spec: str with comma/semicolon separated entries, or an iterable of strings.
          Supports tokens: {user}, {user_local}, {user_domain}.
    """
    if isinstance(spec, str):
        parts = [p.strip() for p in spec.replace(";", ",").split(",") if p.strip()]
    else:
        parts = [str(p).strip() for p in spec if str(p).strip()]

    user_local, user_domain = None, None
    if user_email and "@" in user_email:
        user_local, user_domain = user_email.split("@", 1)

    expanded: list[str] = []
    for p in parts:
        if p == "{user}":
            if user_email:
                expanded.append(user_email)
            continue

        # Replace templated tokens if present
        candidate = p
        if "{user_local}" in candidate and user_local:
            candidate = candidate.replace("{user_local}", user_local)
        if "{user_domain}" in candidate and user_domain:
            candidate = candidate.replace("{user_domain}", user_domain)

        # If the result still contains braces (unresolved token) skip it
        if "{" in candidate or "}" in candidate:
            continue

        expanded.append(candidate)

    # Validate + dedupe (lowercase)
    valid = set()
    for e in expanded:
        try:
            validate_email(e)
            valid.add(e.lower())
        except ValidationError:
            pass

    return sorted(valid)
