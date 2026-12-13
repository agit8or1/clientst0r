"""
Audit URL configuration
"""
from django.urls import path
from . import external_copy_views, views, views_integrity

app_name = 'audit'

urlpatterns = [
    path('', views.audit_log_list, name='audit_log_list'),
    path('<int:pk>/', views.audit_log_detail, name='audit_log_detail'),
    path('external-copy/', external_copy_views.external_copy, name='external_copy'),
    path('integrity/', views_integrity.integrity, name='integrity'),
]
