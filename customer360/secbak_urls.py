"""URLs of the Security (116.17), suggested checklist (116.42) and Backup & DR (116.18) pages."""
from django.urls import path

from . import secbak_views as v
from . import security_baseline_views as bv

urlpatterns = [
    path('<int:org_id>/security/controls/<slug:area>/', v.control_edit, name='security_control_edit'),
    path('<int:org_id>/security/controls/<slug:area>/verify/', v.control_verify, name='security_control_verify'),
    path('<int:org_id>/security/exceptions/new/', v.exception_create, name='security_exception_create'),
    path('<int:org_id>/security/exceptions/<int:pk>/revoke/', v.exception_revoke, name='security_exception_revoke'),
    path('<int:org_id>/security/assessments/new/', v.assessment_create, name='security_assessment_create'),
    # 116.42 suggested security checklist
    path('<int:org_id>/security/checklist/apply/', bv.checklist_apply, name='security_checklist_apply'),
    path('security-baseline/', bv.baseline_list, name='security_baseline'),
    path('security-baseline/<slug:area>/', bv.baseline_edit, name='security_baseline_edit'),
    path('security-baseline/<slug:area>/reset/', bv.baseline_reset, name='security_baseline_reset'),
    path('<int:org_id>/backup/plans/new/', v.plan_edit, name='backup_plan_create'),
    path('<int:org_id>/backup/plans/<int:pk>/', v.plan_edit, name='backup_plan_edit'),
    path('<int:org_id>/dr/plans/new/', v.dr_plan_edit, name='dr_plan_create'),
    path('<int:org_id>/dr/plans/<int:pk>/', v.dr_plan_edit, name='dr_plan_edit'),
    path('<int:org_id>/dr/plans/<int:plan_pk>/systems/new/', v.objective_add, name='dr_objective_add'),
    path('<int:org_id>/dr/systems/<int:pk>/delete/', v.objective_delete, name='dr_objective_delete'),
    path('<int:org_id>/backup/restore-tests/new/', v.restore_test_add, name='restore_test_add'),
]
