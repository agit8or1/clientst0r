"""Routes of the assessment wizard (118.15) and the OPTIONAL AI pages
(118.26), included from threat_exposure/urls.py inside its module gate and
before the area catch-all (<int:org_id>/<slug:area>/)."""
from django.urls import path

from . import views_ai as ai, views_wizard as w

W = '<int:org_id>/wizard/'
A = '<int:org_id>/ai/'

urlpatterns = [
    path('wizard-sets/', w.answer_sets, name='answer_sets'),
    path('wizard-sets/<int:pk>/', w.answer_set_edit, name='answer_set_edit'),
    path(W, w.wizard_home, name='wizard'),
    path(W + 'start/', w.wizard_start, name='wizard_start'),
    path(W + 'prefill/', w.wizard_prefill, name='wizard_prefill'),
    path(W + 'assign/', w.wizard_assign, name='wizard_assign'),
    path(W + 'status/', w.wizard_status, name='wizard_status'),
    path(W + 'apply-set/', w.wizard_apply_set, name='wizard_apply_set'),
    path(W + 'confirm/', w.wizard_confirm, name='wizard_confirm'),
    path(W + 'questionnaires/send/', w.wizard_questionnaire_send, name='wizard_questionnaire_send'),
    path(W + 'questionnaires/<int:pk>/', w.wizard_questionnaire, name='wizard_questionnaire'),
    path(W + 's/<slug:section>/', w.wizard_section, name='wizard_section'),
    path(W + 's/<slug:section>/gate/', w.wizard_gate, name='wizard_gate'),
    path(W + 's/<slug:section>/bulk/', w.wizard_bulk, name='wizard_bulk'),
    path(W + 's/<slug:section>/q/<slug:control_key>/', w.wizard_question, name='wizard_question'),
    path(A, ai.ai_home, name='ai'),
    path(A + 'generate/', ai.ai_generate, name='ai_generate'),
    path(A + 'assist/<slug:kind>/', ai.ai_assist, name='ai_assist'),
    path(A + 'drafts/<int:pk>/', ai.ai_draft, name='ai_draft'),
    path(A + 'adjustment/request/', ai.ai_adjust_request, name='ai_adjust_request'),
    path(A + 'adjustment/<int:pk>/', ai.ai_adjust_decide, name='ai_adjust_decide'),
]
