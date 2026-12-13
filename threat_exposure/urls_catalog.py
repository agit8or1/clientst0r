"""URLs of the technology catalog administration (119.3), included by
threat_exposure.urls (gated by the module switch there) before the area
catch-all."""
from django.urls import path, re_path

from . import views_catalog as v

urlpatterns = [
    path('intel/catalog/', v.catalog_list, name='catalog_list'),
    path('intel/catalog/products/new/', v.product_edit, name='catalog_product_new'),
    path('intel/catalog/products/<int:pk>/', v.product_detail, name='catalog_product'),
    path('intel/catalog/products/<int:pk>/edit/', v.product_edit, name='catalog_product_edit'),
    re_path(r'^intel/catalog/products/(?P<pk>\d+)/(?P<action>alias|identifier|edition|supersedence|remove)/$',
            v.product_action, name='catalog_product_action'),
    path('intel/catalog/manufacturers/', v.manufacturer_list, name='catalog_manufacturers'),
    path('intel/catalog/manufacturers/<int:pk>/', v.manufacturer_detail, name='catalog_manufacturer'),
    re_path(r'^intel/catalog/manufacturers/(?P<pk>\d+)/(?P<action>alias|remove)/$', v.manufacturer_action,
            name='catalog_manufacturer_action'),
    path('intel/catalog/review/', v.review_queue, name='catalog_review'),
    path('intel/catalog/review/<int:pk>/', v.review_item, name='catalog_review_item'),
]
