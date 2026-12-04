"""Forms for support policies (116.10) and policy checklist rules (116.12).

Every choice is limited to the policy's own customer: runbooks
(processes.Process) and documents of that customer, or installation-wide ones
(global runbooks / KB articles, which belong to no customer). Another
customer's record is refused even when its id is posted."""
from django import forms
from django.db import models
from django.db.models import Q

from .models import PolicyChecklistRule, SupportPolicy
from .models.policies import PROCEDURE_KINDS


def _style(form):
    for f in form.fields.values():
        if isinstance(f.widget, forms.CheckboxInput):
            f.widget.attrs.setdefault('class', 'form-check-input')
        elif isinstance(f.widget, forms.Select):
            f.widget.attrs.setdefault('class', 'form-select')
        else:
            f.widget.attrs.setdefault('class', 'form-control')


class SupportPolicyForm(forms.ModelForm):
    change_note = forms.CharField(label='What changed', max_length=255, required=False,
                                  help_text='Saved with this version in the policy history.')

    class Meta:
        model = SupportPolicy
        fields = list(SupportPolicy.POLICY_FIELDS)
        widgets = {f: forms.Textarea(attrs={'rows': 3}) for f in SupportPolicy.POLICY_FIELDS
                   if isinstance(SupportPolicy._meta.get_field(f), models.TextField)}

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from docs.models import Document
        from processes.models import Process
        processes = (Process.objects.filter(Q(organization=organization) | Q(is_global=True), is_archived=False)
                     .order_by('title'))
        documents = (Document.objects.filter(Q(organization=organization) | Q(is_global=True), is_archived=False)
                     .order_by('title'))
        for kind, _label in PROCEDURE_KINDS:
            self.fields[f'{kind}_process'].queryset = processes
            self.fields[f'{kind}_process'].label_from_instance = lambda p: p.title
            self.fields[f'{kind}_document'].queryset = documents
            self.fields[f'{kind}_document'].label_from_instance = lambda d: d.title
        self.fields['technician_instructions'].widget.attrs['rows'] = 5
        _style(self)


class PolicyChecklistRuleForm(forms.Form):
    ticket_type = forms.ModelChoiceField(queryset=None, required=False, label='Ticket type (category)',
                                         empty_label='Any type')
    queue = forms.ModelChoiceField(queryset=None, required=False, label='Queue', empty_label='Any queue')
    template = forms.ModelChoiceField(
        queryset=None, label='Checklist template',
        help_text='Approved, active templates only. A later approved version of the template is used '
                  'automatically once it is approved.')

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        from psa.models import Queue, TicketType
        from service_intelligence.models import ChecklistTemplate
        self.fields['ticket_type'].queryset = TicketType.objects.filter(is_active=True)
        self.fields['queue'].queryset = Queue.objects.filter(is_active=True)
        self.fields['template'].queryset = ChecklistTemplate.objects.filter(
            status=ChecklistTemplate.STATUS_APPROVED, is_active=True).order_by('name')
        self.fields['template'].label_from_instance = lambda t: f'{t.name} (v{t.version})'
        _style(self)

    def clean(self):
        data = super().clean()
        template = data.get('template')
        if template is not None and self.organization is not None:
            if PolicyChecklistRule.objects.filter(
                    organization=self.organization, template_family=template.family,
                    ticket_type=data.get('ticket_type'), queue=data.get('queue')).exists():
                raise forms.ValidationError('This template is already attached for these tickets.')
        return data
