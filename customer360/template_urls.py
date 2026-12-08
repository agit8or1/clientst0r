"""116.23 profile templates and custom sections (customer360.views_templates)."""
from django.urls import path

from . import views_templates as v

urlpatterns = [
    path('profile-templates/', v.template_list, name='profile_templates'),
    path('profile-templates/new/', v.template_edit, name='profile_template_new'),
    path('profile-templates/<int:pk>/', v.template_edit, name='profile_template_edit'),
    path('custom-sections/new/', v.section_edit, name='custom_section_new'),
    path('custom-sections/<int:pk>/', v.section_edit, name='custom_section_edit'),
    path('<int:org_id>/template/', v.customer_template, name='customer_template'),
    path('<int:org_id>/custom/<slug:key>/new/', v.record_edit, name='custom_record_new'),
    path('<int:org_id>/custom/<slug:key>/<int:pk>/', v.record_edit, name='custom_record_edit'),
    path('<int:org_id>/custom/<slug:key>/<int:pk>/delete/', v.record_delete, name='custom_record_delete'),
]
