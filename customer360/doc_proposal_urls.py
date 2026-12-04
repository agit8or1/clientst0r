from django.urls import path

from . import views_doc_proposals as v

urlpatterns = [
    # 116.24 documentation update proposals from tickets
    path('tickets/<str:ticket_number>/propose-doc-update/', v.doc_proposal_create, name='doc_proposal_create'),
    path('doc-proposals/<int:pk>/', v.doc_proposal_detail, name='doc_proposal_detail'),
    path('doc-proposals/<int:pk>/review/', v.doc_proposal_review, name='doc_proposal_review'),
    path('doc-proposals/<int:pk>/withdraw/', v.doc_proposal_withdraw, name='doc_proposal_withdraw'),
    path('<int:org_id>/doc-proposals/', v.doc_proposal_list, name='doc_proposal_list'),
]
