"""URLs of the internal network (118.6) and remote access (118.9) pages,
included by threat_exposure/urls.py inside its module gate."""
from django.urls import path

from . import views_network, views_remote

urlpatterns = [
    path('<int:org_id>/network/', views_network.network_matrix, name='network_matrix'),
    path('<int:org_id>/network/cell/<int:control_id>/<str:scope>/', views_network.network_cell,
         name='network_cell'),
    path('<int:org_id>/network/scope/<str:scope>/', views_network.network_scope, name='network_scope'),
    path('<int:org_id>/network/categories/', views_network.network_categories, name='network_categories'),
    path('<int:org_id>/network/prefill/', views_network.network_prefill, name='network_prefill'),
    path('<int:org_id>/remote/', views_remote.remote_list, name='remote_list'),
    path('<int:org_id>/remote/new/', views_remote.remote_method_edit, name='remote_method_new'),
    path('<int:org_id>/remote/<int:pk>/', views_remote.remote_method_edit, name='remote_method_edit'),
    path('<int:org_id>/remote/approved/', views_remote.remote_approved, name='remote_approved'),
    path('<int:org_id>/remote/detect/', views_remote.remote_detect, name='remote_detect'),
    path('<int:org_id>/remote/detections/<int:pk>/', views_remote.remote_detection_review,
         name='remote_detection_review'),
]
