"""115.11 Quality Intelligence URLs, added to service_intelligence.urls."""
from django.urls import path

from . import quality_views

urlpatterns = [
    path('quality/requirements/', quality_views.policy_list, name='quality_policies'),
    path('quality/requirements/<int:pk>/edit/', quality_views.policy_edit, name='quality_policy_edit'),
    path('quality/requirements/<int:pk>/delete/', quality_views.policy_delete, name='quality_policy_delete'),
    path('quality/preview/', quality_views.policy_preview, name='quality_preview'),
    path('quality/blocked/', quality_views.blocked_closes, name='quality_blocked'),  # 115.18
    path('quality/ticket/<str:ticket_number>/', quality_views.ticket_readiness, name='quality_ticket'),
]
