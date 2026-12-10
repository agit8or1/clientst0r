from django.urls import path

from . import views
from customer360 import domain_urls
from customer360 import views_vendors

from . import standards_views

app_name = 'customer360'

urlpatterns = [
    path('verify/<str:model_key>/<int:pk>/', views.verify_record, name='verify'),
    path('tickets/<str:ticket_number>/facts/', views.ticket_facts, name='ticket_facts'),  # 116.40
    path('<int:org_id>/profile/edit/', views.profile_edit, name='profile_edit'),
    path('<int:org_id>/profile/field/', views.profile_field, name='profile_field'),
    path('<int:org_id>/tabs/', views.workspace_tabs, name='workspace_tabs'),  # 116.27
    path('<int:org_id>/export/', views.export_records, name='export'),  # 116.28
    path('<int:org_id>/terms/add/', views.term_add, name='term_add'),
    path('<int:org_id>/terms/<int:term_id>/delete/', views.term_delete, name='term_delete'),
    path('<int:org_id>/contacts/<int:contact_id>/roles/', views.contact_roles, name='contact_roles'),
    # 116.5 vendor accounts
    path('vendors/', views_vendors.vendor_catalog, name='vendor_catalog'),
    path('<int:org_id>/vendors/', views_vendors.vendor_account_list, name='vendor_account_list'),
    path('<int:org_id>/vendors/new/', views_vendors.vendor_account_create, name='vendor_account_create'),
    path('<int:org_id>/vendors/<int:pk>/', views_vendors.vendor_account_detail, name='vendor_account_detail'),
    path('<int:org_id>/vendors/<int:pk>/edit/', views_vendors.vendor_account_edit, name='vendor_account_edit'),
    path('<int:org_id>/vendors/<int:pk>/archive/', views_vendors.vendor_account_archive,
         name='vendor_account_archive'),
    # 116.6 / 116.7 technology standards
    path('standards/defaults/', standards_views.defaults_list, name='standards_defaults'),
    path('standards/defaults/categories/add/', standards_views.category_add, name='standards_category_add'),
    path('standards/defaults/<slug:slug>/', standards_views.default_edit, name='standards_default_edit'),
    path('standards/<int:standard_id>/entries/add/', standards_views.entry_add, name='standard_entry_add'),
    path('standards/entries/<int:pk>/delete/', standards_views.entry_delete, name='standard_entry_delete'),
    path('<int:org_id>/standards/', standards_views.customer_standards, name='customer_standards'),
    path('<int:org_id>/standards/check/', standards_views.check_json, name='standards_check'),
    path('<int:org_id>/standards/override/', standards_views.override_create, name='standards_override'),
    path('<int:org_id>/standards/<slug:slug>/', standards_views.customer_standard_edit,
         name='customer_standard_edit'),
    path('<int:org_id>/standards/<slug:slug>/customize/', standards_views.customer_standard_customize,
         name='customer_standard_customize'),
    path('<int:org_id>/standards/<slug:slug>/revert/', standards_views.customer_standard_revert,
         name='customer_standard_revert'),
]
urlpatterns += domain_urls.urlpatterns  # 116.8 / 116.9 domains register
from customer360 import site_urls  # noqa: E402
urlpatterns += site_urls.urlpatterns  # 116.13 / 116.14 sites and infrastructure

from customer360 import cloud_urls  # noqa: E402
urlpatterns += cloud_urls.urlpatterns  # 116.15 / 116.16 cloud services and applications

from customer360 import secbak_urls  # noqa: E402
urlpatterns += secbak_urls.urlpatterns  # 116.17 security profile / 116.18 backup and DR

from customer360 import finance_urls  # noqa: E402
urlpatterns += finance_urls.urlpatterns  # 116.19 budget lines / 116.20 lifecycle and roadmap
from customer360 import policy_urls  # noqa: E402
urlpatterns += policy_urls.urlpatterns  # 116.10 – 116.12 support policies
from customer360 import doc_proposal_urls  # noqa: E402
urlpatterns += doc_proposal_urls.urlpatterns  # 116.24 documentation update proposals
from customer360 import phone_urls  # noqa: E402
urlpatterns += phone_urls.urlpatterns  # 116.38 phone systems
from customer360 import physsec_urls  # noqa: E402
urlpatterns += physsec_urls.urlpatterns  # 116.39 physical security systems
from customer360 import hosting_urls  # noqa: E402
urlpatterns += hosting_urls.urlpatterns  # 116.37 hostnames (FQDNs) and hosting services
from customer360 import c360b_urls  # noqa: E402
urlpatterns += c360b_urls.urlpatterns  # 116.25 reconciliation, 116.14 fill, 116.30 intelligence
from customer360 import governance_urls  # noqa: E402
urlpatterns += governance_urls.urlpatterns  # 116.28 import / bulk edit, 116.29 history and change rules
from customer360 import template_urls  # noqa: E402
urlpatterns += template_urls.urlpatterns  # 116.23 profile templates and custom sections
