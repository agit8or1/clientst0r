"""59.14 Validation register: list every catalogue integration with its latest run; record a run."""

from audit.guard import audited_change
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from . import validation as vr
from .models import ValidationRun


class RunForm(forms.Form):
    integration_key = forms.ChoiceField(label='Integration')
    kind = forms.ChoiceField(label='Kind of run', choices=ValidationRun.KIND_CHOICES)
    run_date = forms.DateField(label='Run date', widget=forms.DateInput(attrs={'type': 'date'}))
    provider_version = forms.CharField(label='Provider or product version', max_length=100)
    result = forms.ChoiceField(choices=ValidationRun.RESULT_CHOICES)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 3}),
                            help_text='What was exercised and what did not work. No credentials.')
    evidence_url = forms.URLField(label='Evidence link', required=False, max_length=500)
    evidence_reference = forms.CharField(label='Evidence reference', required=False, max_length=255,
                                         help_text='For example a test report name or ticket number.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['integration_key'].choices = [('', 'Choose an integration')] + [
            (e.key, f'{e.group}: {e.label}') for e in vr.catalogue()]
        for f in self.fields.values():
            f.widget.attrs.setdefault('class', 'form-select' if isinstance(f, forms.ChoiceField) else 'form-control')

    def clean_run_date(self):
        d = self.cleaned_data['run_date']
        if d > timezone.localdate():
            raise forms.ValidationError('The run date cannot be in the future.')
        return d

    def clean_evidence_url(self):
        url = self.cleaned_data.get('evidence_url') or ''
        if url and not url.lower().startswith(('http://', 'https://')):
            raise forms.ValidationError('Use an http or https address.')
        return url


@login_required
def register(request):
    if not vr.can_view(request.user):
        raise PermissionDenied('The validation register is shown to integration administrators.')
    latest = vr.latest_runs()
    counts = vr.run_counts()
    groups = {}
    verified = 0
    for e in vr.catalogue():
        run = latest.get(e.key)
        b = vr.badge(run)
        verified += run is not None and run.result == run.RESULT_PASSED
        groups.setdefault(e.group, []).append({'entry': e, 'run': run, 'badge': b, 'runs': counts.get(e.key, 0)})
    total = sum(len(v) for v in groups.values())
    return render(request, 'integrations/validation_register.html', {
        'groups': sorted(groups.items()), 'total': total, 'verified': verified,
        'unverified_label': vr.UNVERIFIED_LABEL, 'can_record': vr.can_record(request.user),
    })


@login_required
@require_http_methods(['GET', 'POST'])
@audited_change('integration_validation_run')
def record(request):
    if not vr.can_record(request.user):
        raise PermissionDenied('Recording a validation run needs integration administration.')
    initial = {'integration_key': request.GET.get('integration', ''), 'run_date': timezone.localdate()}
    form = RunForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            run = vr.record_run(user=request.user, request=request, **form.cleaned_data)
        except vr.ValidationError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f'Recorded a {run.get_kind_display().lower()} run: {run.get_result_display().lower()}.')
            return redirect('integrations:validation_register')
    return render(request, 'integrations/validation_form.html', {'form': form})
