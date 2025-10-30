# ops/api/views_auth.py
import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework.decorators import (
    api_view,
    permission_classes,
    authentication_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from rest_framework.authtoken.models import Token

from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests

from rest_framework.permissions import IsAuthenticated
from rest_framework.authentication import TokenAuthentication

import requests
from urllib.parse import urlencode
from django.shortcuts import redirect

TOKEN_URL = "https://oauth2.googleapis.com/token"

@api_view(["POST"])
@permission_classes([AllowAny])
@authentication_classes([])  # avoid CSRF/session auth here
def google_auth(request):
    code = request.data.get("code")
    if not code:
        return Response({"detail": "Missing code"}, status=status.HTTP_400_BAD_REQUEST)

    client_id = settings.GOOGLE_CLIENT_ID
    client_secret = settings.GOOGLE_CLIENT_SECRET
    redirect_uri = getattr(settings, "GOOGLE_REDIRECT_URI", "postmessage")

    if not client_id or not client_secret:
        return Response({"detail": "Server missing Google credentials"}, status=500)

    # 1) Exchange auth code for tokens (id_token + access_token)
    try:
        token_res = requests.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,  # 'postmessage' for GIS code flow
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
        token_res.raise_for_status()
        token_data = token_res.json()
    except requests.RequestException as e:
        return Response(
            {"detail": "Google token exchange failed", "error": str(e)}, status=400
        )

    id_token_jwt = token_data.get("id_token")
    if not id_token_jwt:
        return Response({"detail": "No id_token from Google"}, status=400)

    # 2) Verify the ID token
    try:
        idinfo = google_id_token.verify_oauth2_token(
            id_token_jwt,
            google_requests.Request(),
            client_id,  # audience check
        )
    except Exception as e:
        return Response(
            {"detail": "Invalid Google ID token", "error": str(e)}, status=400
        )

    email = idinfo.get("email")
    email_verified = idinfo.get("email_verified", False)
    given = idinfo.get("given_name") or ""
    family = idinfo.get("family_name") or ""

    if not email or not email_verified:
        return Response(
            {"detail": "Email missing or not verified by Google"}, status=400
        )

    # 3) Upsert user → issue your app token
    User = get_user_model()
    user, created = User.objects.get_or_create(
        email=email,
        defaults={"username": email, "first_name": given, "last_name": family},
    )

    token, _ = Token.objects.get_or_create(user=user)
    return Response({"token": token.key}, status=200)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
@authentication_classes([TokenAuthentication])
def me(request):
    u = request.user
    return Response(
        {
            "id": u.id,
            "username": u.get_username(),
            "email": getattr(u, "email", ""),
            "first_name": getattr(u, "first_name", ""),
            "last_name": getattr(u, "last_name", ""),
            "is_staff": getattr(u, "is_staff", False),
            "is_superuser": getattr(u, "is_superuser", False),
            "groups": list(u.groups.values_list("name", flat=True)),
            "permissions": list(u.get_all_permissions()),
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([AllowAny])
@authentication_classes([])  # no session/CSRF needed for OAuth redirect
def google_callback(request):
    """
    OAuth redirect URI endpoint (GET).
    Exchanges ?code for Google tokens, upserts user, issues DRF token, and
    redirects to the frontend callback with ?token=... (or ?error=...).
    """
    code = request.GET.get("code")
    error = request.GET.get("error")
    state = request.GET.get("state")

    # Where to send the browser after we finish (your SPA route)
    frontend_base = getattr(settings, "FRONTEND_BASE_URL", "").rstrip("/")
    frontend_path = getattr(
        settings, "FRONTEND_GOOGLE_CALLBACK_PATH", "/auth/google/callback"
    )
    frontend_cb = f"{frontend_base}{frontend_path}" if frontend_base else frontend_path

    # Short-circuit on error/missing code
    if error or not code:
        qs = urlencode({"error": error or "missing_code", "state": state or ""})
        return redirect(f"{frontend_cb}?{qs}")

    client_id = settings.GOOGLE_CLIENT_ID
    client_secret = settings.GOOGLE_CLIENT_SECRET
    redirect_uri = (
        settings.GOOGLE_REDIRECT_URI
    )  # MUST match this endpoint URL in Google console

    if not client_id or not client_secret or not redirect_uri:
        qs = urlencode({"error": "server_misconfigured", "state": state or ""})
        return redirect(f"{frontend_cb}?{qs}")

    # 1) Exchange code for tokens
    try:
        token_res = requests.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,  # this endpoint's URL
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
        token_res.raise_for_status()
        token_data = token_res.json()
    except requests.RequestException as e:
        qs = urlencode(
            {"error": "token_exchange_failed", "detail": str(e), "state": state or ""}
        )
        return redirect(f"{frontend_cb}?{qs}")

    id_token_jwt = token_data.get("id_token")
    if not id_token_jwt:
        qs = urlencode({"error": "no_id_token", "state": state or ""})
        return redirect(f"{frontend_cb}?{qs}")

    # 2) Verify ID token
    try:
        idinfo = google_id_token.verify_oauth2_token(
            id_token_jwt, google_requests.Request(), client_id
        )
    except Exception as e:
        qs = urlencode(
            {"error": "invalid_id_token", "detail": str(e), "state": state or ""}
        )
        return redirect(f"{frontend_cb}?{qs}")

    email = idinfo.get("email")
    email_verified = idinfo.get("email_verified", False)
    given = idinfo.get("given_name") or ""
    family = idinfo.get("family_name") or ""

    if not email or not email_verified:
        qs = urlencode({"error": "email_not_verified", "state": state or ""})
        return redirect(f"{frontend_cb}?{qs}")

    # 3) Upsert user -> issue DRF token
    User = get_user_model()
    user, created = User.objects.get_or_create(
        email=email,
        defaults={"username": email, "first_name": given, "last_name": family},
    )
    token, _ = Token.objects.get_or_create(user=user)

    # 4) Redirect back to your SPA with the app token (query param)
    #    Your SPA callback page should read ?token=... and store it.
    qs = urlencode({"token": token.key, "state": state or ""})
    return redirect(f"{frontend_cb}?{qs}")
