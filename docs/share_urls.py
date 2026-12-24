"""Public document share links, all under /shared/ (see share_views)."""
from django.urls import path

from . import share_views

app_name = 'doc_share'

urlpatterns = [
    path('d/<str:token>/', share_views.view, name='view'),
]
