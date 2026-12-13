"""
API URL Configuration for Clientst0r REST API
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    AssetViewSet, ContactViewSet, DocumentViewSet,
    PasswordViewSet, TagViewSet, OrganizationViewSet
)
from .key_views import apikey_list, apikey_create, apikey_delete, apikey_toggle, apikey_edit, apikey_rotate
from . import legacy_views

# Create router and register viewsets
class _APIRootView(DefaultRouter.APIRootView):
    # The root page lists the endpoint links only; any key may read it (51.85).
    api_resource = '__index__'


class _Router(DefaultRouter):
    APIRootView = _APIRootView


router = _Router()
router.register(r'assets', AssetViewSet, basename='asset')
router.register(r'contacts', ContactViewSet, basename='contact')
router.register(r'documents', DocumentViewSet, basename='document')
router.register(r'passwords', PasswordViewSet, basename='password')
router.register(r'tags', TagViewSet, basename='tag')
router.register(r'organizations', OrganizationViewSet, basename='organization')

# Hardware catalog + inventory (read-only; writes go through /hardware/api/)
from hardware.api import CableViewSet, DeviceViewSet, HardwareModelViewSet, PortViewSet  # noqa: E402
router.register(r'hardware/models', HardwareModelViewSet, basename='hardware-model')
router.register(r'hardware/devices', DeviceViewSet, basename='hardware-device')
router.register(r'hardware/ports', PortViewSet, basename='hardware-port')
router.register(r'hardware/cables', CableViewSet, basename='hardware-cable')

# Customer 360 records (116.28; MSP staff only): read endpoints for every
# record type, write endpoints for the types in customer360.record_types.
from customer360.api_write import routes as _c360_routes  # noqa: E402
C360_ROUTES = _c360_routes()
for _segment, _viewset, _basename in C360_ROUTES:
    router.register(f'customer360/{_segment}', _viewset, basename=_basename)
# Sites, infrastructure records, site sheets and field provenance (116.13 / 116.14 / 116.25)
from customer360.api_sites import SITE_ROUTES as C360_SITE_ROUTES  # noqa: E402
for _segment, _viewset, _basename in C360_SITE_ROUTES:
    router.register(f'customer360/{_segment}', _viewset, basename=_basename)

app_name = 'api'

urlpatterns = [
    # No password-only token endpoint: DRF's obtain_auth_token issued the same
    # token the mobile API accepts without a 2FA step. Use API keys here, or
    # /api/mobile/v1/auth/login/ (which enforces MFA) for mobile tokens.

    # API Key Management (Web UI)
    path('keys/', apikey_list, name='apikey_list'),
    path('keys/create/', apikey_create, name='apikey_create'),
    path('keys/<int:pk>/delete/', apikey_delete, name='apikey_delete'),
    path('keys/<int:pk>/toggle/', apikey_toggle, name='apikey_toggle'),
    path('keys/<int:pk>/edit/', apikey_edit, name='apikey_edit'),
    path('keys/<int:pk>/rotate/', apikey_rotate, name='apikey_rotate'),

    # Legacy unrestricted keys: review, guided migration, retirement (51.92)
    path('keys/legacy/', legacy_views.legacy_key_list, name='legacy_key_list'),
    path('keys/legacy/policy/', legacy_views.legacy_key_policy, name='legacy_key_policy'),
    path('keys/legacy/<int:pk>/', legacy_views.legacy_key_detail, name='legacy_key_detail'),
    path('keys/legacy/<int:pk>/migrate/', legacy_views.legacy_key_migrate, name='legacy_key_migrate'),
    path('keys/legacy/<int:pk>/review/', legacy_views.legacy_key_review, name='legacy_key_review'),
    path('keys/legacy/<int:pk>/expiry/', legacy_views.legacy_key_expiry, name='legacy_key_expiry'),
    path('keys/legacy/<int:pk>/rotate/', legacy_views.legacy_key_rotate, name='legacy_key_rotate'),

    # Browsable API root
    path('', include(router.urls)),
]
