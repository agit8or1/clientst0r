"""Field Service Intelligence routes (115.9), included from urls.py."""
from django.urls import path

from . import field_views as v

urlpatterns = [
    path('t/<str:ticket_number>/visit/prepare/<int:appointment_pk>/', v.visit_prepare, name='visit_prepare'),
    path('t/<str:ticket_number>/visit/<int:pk>/', v.visit_sheet, name='visit_sheet'),
    path('t/<str:ticket_number>/visit/<int:pk>/edit/', v.visit_edit, name='visit_edit'),
    path('t/<str:ticket_number>/visit/<int:pk>/steps/<int:item_pk>/', v.visit_step, name='visit_step'),
]
