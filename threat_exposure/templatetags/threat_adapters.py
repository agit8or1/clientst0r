"""Template helpers of the integration adapters (118.24)."""
from django import template

from threat_exposure import vocab

register = template.Library()

_TONES = {'verified_effective': 'info', 'enabled_unverified': 'info', 'compensating_control': 'info',
          'partially_implemented': 'warn', 'monitoring_only': 'warn', 'missing': 'danger',
          'misconfigured': 'danger', 'failed': 'danger', 'stale': 'warn'}


@register.filter
def te_state_label(state):
    return vocab.CONTROL_STATE_LABELS.get(state, state or 'Unknown')


@register.filter
def te_state_tone(state):
    return _TONES.get(state, 'neutral')


@register.inclusion_tag('threat_exposure/adapters/_control_conflicts.html')
def te_control_conflicts(row):
    """Open conflicts of one control row (one query on a single-control page)."""
    if row is None or getattr(row, 'pk', None) is None:
        return {'conflicts': []}
    from threat_exposure.models import ObservationConflict
    return {'conflicts': list(ObservationConflict.objects.filter(organization_id=row.organization_id,
                                                                 control_assessment=row, status='open')[:5])}
