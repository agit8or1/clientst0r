"""URLs of the technology inventory (119.5), included by threat_exposure.urls
(module switch there) before the area catch-all."""
from django.urls import path, re_path

from . import views_inventory as v

urlpatterns = [
    path('intel/inventory/', v.overview, name='ti_inventory'),
    path('intel/inventory/refresh/', v.refresh, name='ti_inventory_refresh'),
    path('intel/inventory/sources/<slug:key>/', v.writer_toggle, name='ti_inventory_writer'),
    path('<int:org_id>/intel/inventory/', v.customer, name='ti_inventory_customer'),
    path('<int:org_id>/intel/inventory/add/', v.add, name='ti_inventory_add'),
    path('<int:org_id>/intel/inventory/assets/', v.assets, name='ti_inventory_assets'),
    path('<int:org_id>/intel/inventory/product/<int:product_id>/', v.product, name='ti_inventory_product'),
    re_path(r'^(?P<org_id>\d+)/intel/inventory/observations/(?P<pk>\d+)/(?P<action>verify|remove)/$',
            v.observation_action, name='ti_inventory_observation'),
]
