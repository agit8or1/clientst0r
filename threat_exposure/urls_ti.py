"""URLs of the Threat Intelligence area (119.13 / 119.14 / 119.19), included
by threat_exposure.urls (gated by the module switch there) before the area
catch-all. Every view is gated by access.require_intel_perm."""
from django.urls import path, re_path

from . import views_ti as v

urlpatterns = [
    path('intel/overview/', v.overview, name='ti_overview'),
    path('intel/news/', v.newsfeed, name='ti_news'),
    path('intel/explorer/', v.explorer, name='ti_explorer'),
    path('intel/explorer/export.csv', v.explorer_export, name='ti_explorer_export'),
    path('intel/threats/<int:pk>/', v.threat_detail, name='ti_threat'),
    path('intel/threats/<int:pk>/triage/', v.threat_triage, name='ti_threat_triage'),
    path('intel/dismissals/', v.dismissals, name='ti_dismissals'),
    re_path(r'^intel/triage/(?P<pk>\d+)/(?P<action>review|withdraw)/$', v.triage_row_action, name='ti_triage_row'),
    path('intel/watchlists/', v.watchlist_list, name='ti_watchlists'),
    path('intel/watchlists/new/', v.watchlist_new, name='ti_watchlist_new'),
    path('intel/watchlists/adopt/', v.watchlist_adopt, name='ti_watchlist_adopt'),
    path('intel/watchlists/<int:pk>/', v.watchlist_detail, name='ti_watchlist'),
    path('intel/watchlists/<int:pk>/edit/', v.watchlist_edit, name='ti_watchlist_edit'),
    path('intel/watchlists/<int:pk>/entries/', v.watchlist_entry, name='ti_watchlist_entry'),
    path('intel/briefings/', v.briefings, name='ti_briefings'),
    path('intel/briefings/subscribe/', v.briefing_subscribe, name='ti_briefing_subscribe'),
]
