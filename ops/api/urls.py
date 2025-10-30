# ops/api/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework.authtoken.views import obtain_auth_token
from .views import (
    StackViewSet,
    FarmerViewSet,
    ProductViewSet,
    ContainerViewSet,
    SaleViewSet,
    BookingViewSet,
    BookingOrderViewSet,
    CustomerViewSet,
    ContractViewSet,
    UploadViewSet,
    OrderViewSet,
)

from . import views_auth

router = DefaultRouter()
router.register(r"stacks", StackViewSet, basename="stack")
router.register(r"farmers", FarmerViewSet, basename="farmer")
router.register(r"products", ProductViewSet, basename="product")
router.register(r"containers", ContainerViewSet, basename="container")
router.register(r"sales", SaleViewSet, basename="sale")
router.register(r"bookings", BookingViewSet, basename="booking")
router.register(r"booking-orders", BookingOrderViewSet, basename="bookingorder")
router.register(r"customers", CustomerViewSet, basename="customer")
router.register(r"contracts", ContractViewSet, basename="contract")
router.register(r"uploads", UploadViewSet, basename="upload")
router.register(r"orders", OrderViewSet, basename="order")

app_name = "api"
urlpatterns = [
    path("auth/token/", obtain_auth_token, name="token"),
    path("auth/google/", views_auth.google_auth, name="google-auth"),
    path("auth/me/", views_auth.me, name="auth-me"),
    path("auth/google/callback/", views_auth.google_callback, name="google-callback"),
    path("", include(router.urls)),
]
