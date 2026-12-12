"""Forms of the backup, monitoring and governance pages (118.12-118.14).
Every queryset is limited to the customer of the page."""
from __future__ import annotations

from django import forms
from django.db.models import Q

from . import vocab
from .models import BackupSystemRecord, IncidentRecord, IncidentTimelineEvent
from .resilience.governance import REVIEW_SCHEDULE_CONTROL

DT_WIDGET = forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')
DATE_WIDGET = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
RECENT_TICKETS = 200


def _style(form):
    """Bootstrap classes on every widget (the templates render {{ field }})."""
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, forms.CheckboxSelectMultiple):
            continue
        if isinstance(w, forms.CheckboxInput):
            css = 'form-check-input'
        elif isinstance(w, (forms.Select, forms.SelectMultiple)):
            css = 'form-select'
        else:
            css = 'form-control'
        w.attrs['class'] = (w.attrs.get('class', '') + ' ' + css).strip()


class ControlAnswerForm(forms.Form):
    state = forms.ChoiceField(choices=vocab.TECHNICAL_STATES)
    coverage_numerator = forms.IntegerField(min_value=0, required=False, label='Covered')
    coverage_denominator = forms.IntegerField(min_value=0, required=False, label='Total')
    protection_states = forms.MultipleChoiceField(choices=vocab.PROTECTION_STATES, required=False,
                                                  widget=forms.CheckboxSelectMultiple,
                                                  label='Protection steps reached')
    evidence_source = forms.ChoiceField(choices=vocab.EVIDENCE_SOURCES, initial='technician')
    observed_at = forms.DateTimeField(required=False, widget=DT_WIDGET, label='Observed at',
                                      input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'],
                                      help_text='Empty = now.')
    evidence_summary = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 3}),
                                       label='Evidence', max_length=4000)
    justification = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}), max_length=4000,
                                    help_text='Required for not applicable.')
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}), max_length=4000)
    interval_days = forms.IntegerField(required=False, min_value=1, max_value=1825, label='Review every (days)')
    verify = forms.BooleanField(required=False, label='I verified this myself (technician verified)')

    def __init__(self, *args, control=None, can_verify=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.control = control
        if control is None or not control.measures_coverage:
            del self.fields['coverage_numerator']
            del self.fields['coverage_denominator']
        if control is None or not control.uses_protection_ladder:
            del self.fields['protection_states']
        if control is None or control.key != REVIEW_SCHEDULE_CONTROL:
            del self.fields['interval_days']
        if not can_verify:
            del self.fields['verify']
        _style(self)

    def clean(self):
        data = super().clean()
        if data.get('state') == 'not_applicable' and not (data.get('justification') or '').strip():
            self.add_error('justification', 'Not applicable needs a documented justification.')
        num, den = data.get('coverage_numerator'), data.get('coverage_denominator')
        if num is not None and den is not None and num > den:
            self.add_error('coverage_numerator', 'Covered cannot exceed the total.')
        if (num is None) != (den is None) and 'coverage_numerator' in self.fields:
            self.add_error('coverage_denominator', 'Give both numbers, or neither.')
        data['detail'] = {}
        if 'interval_days' in self.fields:
            data['detail']['interval_days'] = data.get('interval_days')
        return data

    @classmethod
    def initial_for(cls, ca):
        if ca is None:
            return {'state': 'unknown', 'evidence_source': 'technician'}
        return {'state': ca.state, 'coverage_numerator': ca.coverage_numerator,
                'coverage_denominator': ca.coverage_denominator, 'protection_states': ca.protection_states,
                'evidence_source': ca.evidence_source, 'observed_at': ca.observed_at,
                'evidence_summary': ca.evidence_summary, 'justification': ca.justification, 'notes': ca.notes,
                'interval_days': (ca.detail or {}).get('interval_days')}


class BackupSystemForm(forms.ModelForm):
    class Meta:
        model = BackupSystemRecord
        fields = ['asset', 'application', 'name', 'criticality', 'backup_plan', 'protected_system',
                  'backup_product', 'backup_owner', 'backup_frequency', 'retention', 'backup_monitored',
                  'alert_delivery', 'encrypted', 'immutable', 'offline', 'offsite', 'geographic_separation',
                  'separate_credentials', 'admin_mfa', 'network_isolated', 'rpo_minutes', 'rto_minutes',
                  'manual_backup_state', 'manual_last_backup_at', 'manual_failed_backups', 'manual_restore_result',
                  'manual_restore_test_on', 'dr_test_result', 'dr_test_on', 'procedures_documented',
                  'procedure_document', 'recovery_dependencies', 'coverage', 'recovery_gap', 'notes']
        widgets = {'manual_last_backup_at': DT_WIDGET, 'manual_restore_test_on': DATE_WIDGET,
                   'dr_test_on': DATE_WIDGET, 'recovery_dependencies': forms.Textarea(attrs={'rows': 2}),
                   'recovery_gap': forms.Textarea(attrs={'rows': 2}), 'notes': forms.Textarea(attrs={'rows': 2})}
        labels = {'manual_backup_state': 'Last backup job (recorded by hand)',
                  'manual_last_backup_at': 'Last successful backup job (recorded by hand)',
                  'manual_failed_backups': 'Failed backup jobs, last 30 days',
                  'manual_restore_result': 'Last restore test result (recorded by hand)',
                  'manual_restore_test_on': 'Last restore test date (recorded by hand)',
                  'dr_test_result': 'Full disaster recovery test result', 'dr_test_on': 'Full DR test date',
                  'rpo_minutes': 'RPO (minutes)', 'rto_minutes': 'RTO (minutes)',
                  'geographic_separation': 'Geographically separated copy',
                  'admin_mfa': 'Backup administration requires MFA',
                  'network_isolated': 'Backup network isolated'}

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Service
        from backup_monitoring.models import ProtectedSystem
        from customer360.models import BackupPlan
        from docs.models import Document
        org = organization
        self.instance.organization = org
        self.fields['asset'].queryset = Asset.objects.filter(organization=org).order_by('name')
        self.fields['application'].queryset = Service.objects.filter(organization=org).order_by('name')
        self.fields['backup_plan'].queryset = BackupPlan.objects.filter(organization=org).order_by('name')
        self.fields['protected_system'].queryset = ProtectedSystem.objects.filter(customer=org).order_by('name')
        self.fields['procedure_document'].queryset = Document.objects.filter(organization=org).order_by('title')
        self.fields['manual_last_backup_at'].input_formats = ['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M']
        _style(self)


class IncidentForm(forms.ModelForm):
    class Meta:
        model = IncidentRecord
        fields = ['security_incident', 'title', 'severity', 'status', 'summary', 'confirmed_compromise',
                  'compromise_evidence', 'applications', 'assets', 'controls', 'findings', 'tickets',
                  'risk_snapshots', 'risk_change_note']
        widgets = {'summary': forms.Textarea(attrs={'rows': 3}), 'compromise_evidence': forms.Textarea(attrs={'rows': 2}),
                   'risk_change_note': forms.Textarea(attrs={'rows': 2})}
        labels = {'security_incident': 'Security incident (from security alerts)',
                  'confirmed_compromise': 'Confirmed compromise',
                  'risk_snapshots': 'Risk snapshots before / after', 'risk_change_note': 'Change in risk'}

    def __init__(self, *args, organization=None, can_verify=False, **kwargs):
        super().__init__(*args, **kwargs)
        from assets.models import Asset, Service
        from psa.models import Ticket
        from .models import AssessmentSnapshot, ControlDefinition, Finding
        from .resilience.monitoring import security_incidents_for
        org = organization
        self.instance.organization = org
        linked_elsewhere = IncidentRecord.objects.exclude(pk=self.instance.pk).exclude(
            security_incident__isnull=True).values('security_incident_id')
        self.fields['security_incident'].queryset = security_incidents_for(org).exclude(
            pk__in=linked_elsewhere).order_by('-opened_at')
        self.fields['applications'].queryset = Service.objects.filter(organization=org).order_by('name')
        self.fields['assets'].queryset = Asset.objects.filter(organization=org).order_by('name')
        self.fields['controls'].queryset = ControlDefinition.objects.filter(is_active=True).order_by('category',
                                                                                                    'sort_order')
        self.fields['findings'].queryset = Finding.objects.filter(organization=org).order_by('-first_identified_at')
        keep = list(self.instance.tickets.values_list('pk', flat=True)) if self.instance.pk else []
        recent = list(Ticket.objects.filter(organization=org).order_by('-pk').values_list('pk', flat=True)[
            :RECENT_TICKETS])
        self.fields['tickets'].queryset = Ticket.objects.filter(Q(pk__in=recent) | Q(pk__in=keep),
                                                                organization=org).order_by('-pk')
        self.fields['risk_snapshots'].queryset = AssessmentSnapshot.objects.filter(organization=org).order_by(
            '-created_at')
        for name in ('applications', 'assets', 'controls', 'findings', 'tickets', 'risk_snapshots'):
            self.fields[name].widget.attrs['size'] = 6
        self.can_verify = can_verify
        if not can_verify:
            for name in ('confirmed_compromise', 'compromise_evidence'):
                self.fields[name].disabled = True
                self.fields[name].help_text = 'Confirming a compromise needs threat_verify_controls.'
        _style(self)


class TimelineEventForm(forms.ModelForm):
    class Meta:
        model = IncidentTimelineEvent
        fields = ['milestone', 'occurred_at', 'certainty', 'evidence_source', 'evidence_reference',
                  'evidence_document', 'note']
        widgets = {'occurred_at': DT_WIDGET, 'note': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, organization=None, incident=None, **kwargs):
        super().__init__(*args, **kwargs)
        from docs.models import Document
        self.instance.organization = organization
        self.instance.incident = incident
        self.fields['occurred_at'].input_formats = ['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M']
        self.fields['evidence_document'].queryset = Document.objects.filter(organization=organization).order_by(
            'title')
        _style(self)


class CategoryNAForm(forms.Form):
    justification = forms.CharField(widget=forms.Textarea(attrs={'rows': 2, 'class': 'form-control'}),
                                    max_length=4000)

