"""
URL configuration for imports app
"""
from django.urls import path
from . import json_import_views, rehearsal_views, run_views, views

app_name = 'imports'

urlpatterns = [
    # Import job management
    path('', views.import_list, name='import_list'),
    path('create/', views.import_create, name='import_create'),
    path('<int:pk>/', views.import_detail, name='import_detail'),
    path('<int:pk>/edit/', views.import_edit, name='import_edit'),
    path('<int:pk>/delete/', views.import_delete, name='import_delete'),
    path('<int:pk>/start/', views.import_start, name='import_start'),
    path('<int:pk>/rollback/', views.import_rollback, name='import_rollback'),
    path('<int:pk>/promote/', views.import_promote, name='import_promote'),
    path('<int:pk>/log/', views.import_log, name='import_log'),
    path('<int:pk>/map-fields/', views.import_map_fields, name='import_map_fields'),

    # One-customer migration rehearsal (IT Glue / Hudu)
    path('rehearsals/', rehearsal_views.rehearsal_list, name='rehearsal_list'),
    path('rehearsals/new/', rehearsal_views.rehearsal_create, name='rehearsal_create'),
    path('rehearsals/<int:pk>/', rehearsal_views.rehearsal_detail, name='rehearsal_detail'),
    path('rehearsals/<int:pk>/stage/', rehearsal_views.rehearsal_stage, name='rehearsal_stage'),
    path('rehearsals/<int:pk>/build/', rehearsal_views.rehearsal_build, name='rehearsal_build'),
    path('rehearsals/<int:pk>/type-mapping/', rehearsal_views.rehearsal_type_override,
         name='rehearsal_type_override'),
    path('rehearsals/<int:pk>/items/', rehearsal_views.rehearsal_items, name='rehearsal_items'),
    path('rehearsals/<int:pk>/items/<int:item_id>/', rehearsal_views.rehearsal_item, name='rehearsal_item'),
    path('rehearsals/<int:pk>/freeze/', rehearsal_views.rehearsal_freeze, name='rehearsal_freeze'),
    path('rehearsals/<int:pk>/apply/', rehearsal_views.rehearsal_apply, name='rehearsal_apply'),
    path('rehearsals/<int:pk>/rollback/', rehearsal_views.rehearsal_rollback, name='rehearsal_rollback'),
    path('rehearsals/<int:pk>/report/', rehearsal_views.rehearsal_report, name='rehearsal_report'),
    path('rehearsals/<int:pk>/mapping/', rehearsal_views.rehearsal_mapping, name='rehearsal_mapping'),
    path('rehearsals/<int:pk>/verify/', rehearsal_views.rehearsal_verify, name='rehearsal_verify'),

    # PSA migration from an export bundle (Phase 95)
    # Whole-MSP migration runs (95.9)
    path('runs/', run_views.run_list, name='run_list'),
    path('runs/new/', run_views.run_create, name='run_create'),
    path('runs/<int:pk>/', run_views.run_detail, name='run_detail'),
    path('runs/<int:pk>/discover/', run_views.run_discover, name='run_discover'),
    path('runs/<int:pk>/customers/<int:customer_id>/', run_views.run_customer, name='run_customer'),
    path('runs/<int:pk>/stage/', run_views.run_stage, name='run_stage'),
    path('runs/<int:pk>/freeze/', run_views.run_freeze, name='run_freeze'),
    path('runs/<int:pk>/apply/', run_views.run_apply, name='run_apply'),
    path('runs/<int:pk>/rollback/', run_views.run_rollback, name='run_rollback'),
    path('psa/new/', rehearsal_views.psa_create, name='psa_create'),
    path('psa/<int:pk>/client/', rehearsal_views.psa_choose_client, name='psa_choose_client'),
    path('psa/<int:pk>/upload/', rehearsal_views.psa_upload_again, name='psa_upload_again'),

    # Generic JSON import (95.11), through the same plan as the migrations
    path('json/new/', json_import_views.json_create, name='json_create'),
    path('json/<int:pk>/customer/', json_import_views.json_choose_customer, name='json_choose_customer'),
    path('json/<int:pk>/upload/', json_import_views.json_upload_again, name='json_upload_again'),

    # Per-customer inventory export (metadata only)
    path('inventory/<int:org_id>/export/', rehearsal_views.inventory_export, name='inventory_export'),
]
