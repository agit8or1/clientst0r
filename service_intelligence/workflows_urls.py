"""Workflow Intelligence routes (115.7 / 115.8), included from urls.py."""
from django.urls import path

from . import workflows_views as v

urlpatterns = [
    path('t/<str:ticket_number>/checklist/', v.ticket_checklist, name='ticket_checklist'),
    path('t/<str:ticket_number>/checklist/add/', v.step_add, name='ticket_checklist_step_add'),
    path('t/<str:ticket_number>/checklist/<int:item_pk>/action/', v.step_action,
         name='ticket_checklist_step_action'),
    path('t/<str:ticket_number>/checklist/apply/', v.apply_template, name='ticket_checklist_apply'),
    path('t/<str:ticket_number>/checklist/copy/', v.copy_from_ticket, name='ticket_checklist_copy'),
    path('t/<str:ticket_number>/checklist/from-kb/', v.from_kb, name='ticket_checklist_from_kb'),
    path('t/<str:ticket_number>/checklist/save-template/', v.save_as_template,
         name='ticket_checklist_save_template'),
    path('workflows/templates/', v.template_list, name='workflow_template_list'),
    path('workflows/templates/new/', v.template_create, name='workflow_template_create'),
    path('workflows/templates/<int:pk>/', v.template_detail, name='workflow_template_detail'),
    path('workflows/templates/<int:pk>/edit/', v.template_edit, name='workflow_template_edit'),
    path('workflows/templates/<int:pk>/new-version/', v.template_new_version,
         name='workflow_template_new_version'),
    path('workflows/templates/<int:pk>/status/', v.template_status, name='workflow_template_status'),
    path('workflows/templates/<int:pk>/steps/new/', v.template_step_edit, name='workflow_template_step_new'),
    path('workflows/templates/<int:pk>/steps/<int:step_pk>/', v.template_step_edit,
         name='workflow_template_step_edit'),
    path('workflows/templates/<int:pk>/steps/<int:step_pk>/delete/', v.template_step_delete,
         name='workflow_template_step_delete'),
    path('workflows/templates/<int:pk>/steps/<int:step_pk>/move/', v.template_step_move,
         name='workflow_template_step_move'),
]
