from django.urls import path

from . import views_policies

urlpatterns = [
    # 116.10 – 116.12 support policies
    path('<int:org_id>/policy/', views_policies.policy_detail, name='policy_detail'),
    path('<int:org_id>/policy/edit/', views_policies.policy_edit, name='policy_edit'),
    path('<int:org_id>/policy/rules/add/', views_policies.rule_add, name='policy_rule_add'),
    path('<int:org_id>/policy/rules/<int:pk>/delete/', views_policies.rule_delete, name='policy_rule_delete'),
    path('tickets/<str:ticket_number>/policy-ack/', views_policies.policy_ack, name='policy_ack'),
    path('policy/new-ticket-notice/', views_policies.new_ticket_notice, name='policy_new_ticket_notice'),
]
