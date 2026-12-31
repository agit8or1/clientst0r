"""
URL Configuration for Clientst0r
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.views.generic import RedirectView, TemplateView
from django.conf import settings
from two_factor.urls import urlpatterns as tf_urls

from accounts.otp_views import BackupTokensView
from accounts.views import StaffLoginView
from oidc_sso.views import SSOLogoutView

from core.views import privacy_policy as core_privacy_policy
from core.views import beta_onboarding as core_beta_onboarding
from core.views import health as core_health
from core.views import health_ready as core_health_ready
from core.csp_views import csp_report as core_csp_report
from core.offline_pages import service_worker as core_service_worker
from connect import views_setup as connect_views_setup

handler404 = 'core.error_pages.not_found'
handler500 = 'core.error_pages.server_error'

urlpatterns = [
    # v3.17.490 — anonymous health endpoint for Docker HEALTHCHECK +
    # load balancers + uptime monitors. Returns 200 + JSON immediately.
    path('health/', core_health, name='health'),
    # 59.12: readiness for load balancers (database reachable), docs/HIGH_AVAILABILITY.md.
    path('health/ready/', core_health_ready, name='health_ready'),

    # CSP violation reports (core/csp_middleware.py report-uri / report-to).
    path('csp-report/', core_csp_report, name='csp_report'),

    # Favicon
    path('favicon.ico', RedirectView.as_view(url=settings.STATIC_URL + 'images/favicon.svg', permanent=True)),

    # Legacy compatibility — see v3.17.154 fix; old bookmarks to /inbox/ now bounce to PSA AI inbox.
    path('inbox/', RedirectView.as_view(url='/psa/ai/inbox/', permanent=False), name='legacy_inbox'),

    # PWA offline fallback page (no login required, cached by service worker)
    path('offline/', TemplateView.as_view(template_name='core/offline.html'), name='offline'),
    # Site-wide service worker (scope /): offline pages + queue sync (21.1, core/offline_pages.py).
    path('sw.js', core_service_worker, name='service_worker'),

    # Admin
    path('admin/', admin.site.urls),

    # Two-Factor Auth
    # Backup codes are stored hashed: this view shows new codes once instead
    # of listing stored ones. Same path as two_factor:backup_tokens, listed
    # first so it wins; reverse() of the two_factor name still resolves here.
    path('account/two_factor/backup/tokens/', BackupTokensView.as_view(),
         name='backup_tokens_hashed'),
    # Staff sign-in: the two_factor login with customer portal accounts
    # refused (they sign in at /portal/login/). Same path and wizard prefix
    # as two_factor:login, listed first so it wins.
    path('account/login/', StaffLoginView.as_view(), name='staff_login'),
    # The library's own 2FA profile and disable pages would turn 2FA off with
    # only a tick box. Both go to My Profile → 2FA Settings, whose Disable
    # needs the current password or a valid code and honours "2FA required".
    path('account/two_factor/', RedirectView.as_view(pattern_name='accounts:two_factor_setup'),
         name='two_factor_profile_redirect'),
    path('account/two_factor/disable/', RedirectView.as_view(pattern_name='accounts:two_factor_setup'),
         name='two_factor_disable_redirect'),
    path('', include(tf_urls)),

    # Sign-out. After a single sign-on session it continues to the identity
    # provider's end_session_endpoint (oidc_sso.views.SSOLogoutView).
    path('logout/', SSOLogoutView.as_view(next_page='/'), name='logout'),

    # Home - redirect to dashboard
    path('', RedirectView.as_view(url='/core/dashboard/', permanent=False), name='home'),

    # Apps
    path('core/', include('core.urls')),
    path('accounts/', include('accounts.urls')),
    # Generic OIDC single sign-on (sign-in, linking, step-up, back-channel logout, settings).
    path('accounts/sso/oidc/', include('oidc_sso.urls')),
    path('assets/', include('assets.urls')),
    path('vault/', include('vault.urls')),
    path('docs/', include('docs.urls')),
    path('readiness/', include('readiness.urls')),
    path('licensing/', include('licensing.urls')),
    path('processes/', include('processes.urls')),
    path('files/', include('files.urls')),
    path('office/', include('office.urls')),
    path('contracts/', include('contracts.urls')),
    path('onboarding/', include('onboarding.urls')),
    # Public, account-less contract signing pages (opaque tokens; see contracts/public_views.py).
    path('sign/', include('contracts.public_urls')),
    path('shared/', include('docs.share_urls')),  # 107.2 document share links (public, token)
    path('integrations/', include('integrations.urls')),
    path('tax/', include('tax.urls')),
    path('audit/', include('audit.urls')),
    path('compliance/', include('compliance.urls')),
    path('monitoring/', include('monitoring.urls')),
    path('locations/', include('locations.urls')),
    path('imports/', include('imports.urls')),
    # Business Overview (executive dashboard). Under /reports/ so the
    # staff-only prefix rule in SectionPermissionMiddleware covers it.
    path('reports/business-overview/', include('executive.urls')),
    # Pricing Advisor (Phase 76): under /reports/, so MSP staff only.
    path('reports/advisor/', include('advisor.urls')),
    path('reports/', include('reports.urls')),
    path('vehicles/', include('vehicles.urls')),
    path('inventory/', include('inventory.urls')),
    path('scheduling/', include('scheduling.urls')),
    # Ticket → paired RMM (ticket-rmm-v1 56.5/56.6). Not AI; works with AI off.
    path('psa/rmm/', include('psa_ai.rmm_views')),
    # Optional ticket routing (off by default). Not AI.
    path('psa/routing/', include('psa.routing.urls')),
    # One-click support workflows for alert tickets. Not AI; works with AI off.
    path('psa/workflows/', include('psa.support_workflows.urls')),
    path('customers/360/', include('customer360.urls')),  # Phase 116 Customer 360
    path('pricing/', include('pricing.urls')),  # Price book, service plans (Phase 68)
    path('psa/', include('psa.urls')),
    path('psa/ai/', include('psa_ai.urls')),
    path('service-intelligence/', include('service_intelligence.urls')),  # Phase 115
    # Customer portal sign-in, password reset and 2FA (namespace portal_auth).
    path('portal/', include('portal.auth_urls')),
    path('portal/', include('portal.urls')),
    path('resourcing/', include('resourcing.urls')),
    path('crm/', include('crm.urls')),
    # Pulse checks: staff pages; the customer pages are under /portal/feedback/.
    path('pulse/', include('pulse.urls')),
    # Payment processing: staff pages + provider webhooks; customer pages are /portal/billing/.
    path('payments/', include('payments.urls')),
    path('client-health/', include('health_score.urls')),
    # Threat & Exposure Assessment (Phase 118): staff pages, off by default.
    path('threat-exposure/', include('threat_exposure.urls')),
    path('crypto-security/', include('crypto_security.urls')),
    path('telephony/', include('telephony.urls')),  # Phase 99 phone system integration
    path('security/events/', include('events.urls')),  # shared event layer (Phase 82)
    path('security/', include('security_alerts.urls')),
    path('backup-monitoring/', include('backup_monitoring.urls')),
    path('device-management/', include('mdm.urls')),

    # Phase 8 — Field Ops + Timeclock + privacy
    path('field-ops/', include('field_ops.urls')),
    # Phase 40.2 (v3.17.540) — status pages. `/status/p/<token>/` is public.
    path('status/', include('statuspage.urls')),
    # Phase 34.1 (v3.17.544) — network device config backups.
    path('netconfig/', include('netconfig.urls')),
    # Hardware catalog + visual inventory (ports, cables, racks, diagrams, labels)
    path('hardware/', include('hardware.urls')),
    # Phase 32 (v3.17.556) — remote network discovery. `/network-discovery/upload/`
    # is token-only and unauthenticated by design; everything else is gated.
    path('network-discovery/', include('network_discovery.urls')),

    path('settings/security/technician-access/', include('tech_access.urls')),
    path('settings/security/rmm-permissions/', include('rmm_permissions.urls')),
    path('settings/security/api-access/', include('api_access.urls')),
    # Ticket ↔ paired RMM integration (ticket-rmm-v1): signed requests only.
    path('api/integration/v1/', include('psa_ai.integration_api')),
    # Agit8or Connect (app-to-app): discovery, pairing, token, events and the
    # Connected Applications admin pages. Every route 404s unless Agit8or
    # Connect is switched on (Settings -> Integrations -> Agit8or Connect).
    path('', include('connect.urls_api')),
    path('settings/integrations/connected-apps/', include('connect.urls_ui')),
    # Switching Connect on and its public address (Settings, never .env);
    # reachable while Connect is off, superusers only.
    path('settings/integrations/agit8or-connect/', connect_views_setup.settings_view,
         name='agit8or_connect_settings'),
    # Quick Connect: the other application's administrator's browser lands here.
    path('agit8or-connect/', include('connect.urls_qc')),

    # Network topology data API (supplied data staged for review; API keys limited to the topology resource)
    path('api/topology/v1/', include('network_discovery.urls_api')),
    # Threat intelligence ingestion API (119.22, versioned; API keys limited to the threat_intel resource)
    path('api/threat-intel/v1/', include('threat_exposure.urls_api_ingest')),
    path('api/crypto-security/v1/', include('crypto_security.urls_api')),
    # API
    path('api/', include('api.urls')),

    # Mobile API (token-authenticated REST surface for the RN client app)
    path('api/mobile/v1/', include('api_mobile.urls')),

    # Public privacy policy (Play Console + Apple App Store require a public URL)
    path('privacy-policy/', core_privacy_policy, name='privacy_policy'),

    # Public beta onboarding (v3.17.481) — landing page for testers who
    # follow the Play Open-Testing opt-in URL.
    path('beta-onboarding/', core_beta_onboarding, name='beta_onboarding'),
]

# Optional: GraphQL API v2 (only if graphene_django is installed)
try:
    from graphene_django.views import GraphQLView
    urlpatterns.append(
        # Session-authenticated, so CSRF protection stays on: an exempt
        # endpoint let any site drive mutations with a visitor's cookie.
        path('api/v2/graphql/', GraphQLView.as_view(graphiql=settings.DEBUG), name='graphql')
    )
except ImportError:
    pass

# Uploaded files. Every /media/ request goes through an authorization check
# (core.media_views): static() is a no-op with DEBUG=False and, where it did
# work, served every upload to anyone who could guess the path.
import re as _re
from core.media_views import serve_media as _serve_media
urlpatterns.append(re_path(
    r'^%s(?P<path>.+)$' % _re.escape(settings.MEDIA_URL.lstrip('/')),
    _serve_media, name='serve_media',
))


# ---------------------------------------------------------------------------
# Local-only app URL loader (v3.17.432).
# For each app in `<BASE_DIR>/local_apps/<name>/` that has a `urls.py`,
# mount it at `/<name>/`. Mirrors the INSTALLED_APPS auto-discover in
# settings.py. Generic — does not name any specific app.
# ---------------------------------------------------------------------------
from pathlib import Path as _PPath
_LOCAL_APPS_DIR = _PPath(settings.BASE_DIR) / 'local_apps'
if _LOCAL_APPS_DIR.is_dir():
    for _entry in sorted(_LOCAL_APPS_DIR.iterdir()):
        if _entry.is_dir() and (_entry / 'urls.py').exists() \
                and not _entry.name.startswith(('_', '.')):
            try:
                urlpatterns.append(
                    path(f'{_entry.name}/', include(f'{_entry.name}.urls'))
                )
            except Exception:
                # Don't crash the whole URL conf if one local app's
                # urls.py raises — just log and skip.
                import logging as _logging
                _logging.getLogger(__name__).exception(
                    'Local app %s urls.py failed to import', _entry.name
                )
