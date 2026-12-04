"""116.19 / 116.20 URLs (included from customer360.urls)."""
from django.urls import path

from . import views_finance as v

urlpatterns = [
    path('<int:org_id>/budget/', v.budget_list, name='budget_list'),
    path('<int:org_id>/budget/new/', v.budget_create, name='budget_create'),
    path('<int:org_id>/budget/<int:pk>/edit/', v.budget_edit, name='budget_edit'),
    path('<int:org_id>/budget/<int:pk>/archive/', v.budget_archive, name='budget_archive'),
    path('<int:org_id>/lifecycle/', v.lifecycle_findings, name='lifecycle_findings'),
    path('<int:org_id>/roadmap/', v.roadmap_list, name='roadmap_list'),
    path('<int:org_id>/roadmap/new/', v.roadmap_create, name='roadmap_create'),
    path('<int:org_id>/roadmap/<int:pk>/', v.roadmap_detail, name='roadmap_detail'),
    path('<int:org_id>/roadmap/<int:pk>/edit/', v.roadmap_edit, name='roadmap_edit'),
    path('<int:org_id>/roadmap/<int:pk>/archive/', v.roadmap_archive, name='roadmap_archive'),
    path('<int:org_id>/roadmap/<int:pk>/quote/', v.roadmap_to_quote, name='roadmap_to_quote'),
    path('<int:org_id>/roadmap/<int:pk>/budget/', v.roadmap_to_budget, name='roadmap_to_budget'),
]
