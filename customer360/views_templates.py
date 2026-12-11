"""116.23 profile templates and custom sections.

Settings pages (install-wide, MSP staff holding Manage customer settings, the
technology standards defaults rule): the templates and the custom sections.
Customer pages: choose the customer's template, and add / edit / delete custom
section records (the section's own view and edit permissions at the
customer). Every change is audited and, for records, in the change history.
"""
from __future__ import annotations

import re

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import access, custom_sections as cs
from .models import CustomerProfile, CustomerTemplate, CustomSection, CustomSectionRecord, ProfileTemplate
from core.client_ip import get_client_ip


def _audit(request, action, org, object_type, obj, description, **extra):
    from audit.models import AuditLog
    AuditLog.log(user=request.user, action=action, organization=org, object_type=object_type,
                 object_id=getattr(obj, 'pk', None), object_repr=str(obj)[:255], description=description,
                 ip_address=get_client_ip(request), path=request.path[:500],
                 extra_data={'event': f'customer360_{object_type}_{action}', **extra})


def _require_settings(request):
    from .standards_views import can_edit_defaults
    if not access.is_staff(request.user):
        raise Http404
    if not can_edit_defaults(request.user):
        raise PermissionDenied('Profile templates need the Manage customer settings permission.')


def _can_manage_templates(request):
    from .standards_views import can_edit_defaults
    return can_edit_defaults(request.user)


def _style(form):
    for f in form.fields.values():
        w = f.widget
        if isinstance(w, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
            w.attrs.setdefault('class', 'form-check-input')
        elif isinstance(w, forms.Select):
            w.attrs.setdefault('class', 'form-select')
        else:
            w.attrs.setdefault('class', 'form-control')


def _section_choices():
    from .sections import all_sections
    return [(s.key, s.title) for s in all_sections() if s.show_tab]


class ProfileTemplateForm(forms.ModelForm):
    sections = forms.MultipleChoiceField(
        required=False, widget=forms.SelectMultiple(attrs={'size': 10}), label='Sections shown as tabs',
        help_text='Leave empty to show every section. Sections not chosen stay under More; nothing is hidden.')

    class Meta:
        model = ProfileTemplate
        fields = ['name', 'kind', 'description', 'industry', 'sections', 'readiness_standards', 'custom_sections',
                  'is_active']
        widgets = {'readiness_standards': forms.SelectMultiple(attrs={'size': 6}),
                   'custom_sections': forms.SelectMultiple(attrs={'size': 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['sections'].choices = _section_choices()
        from readiness.models import DocumentationStandard
        self.fields['readiness_standards'].queryset = DocumentationStandard.objects.filter(is_active=True)
        _style(self)


class CustomSectionForm(forms.ModelForm):
    fields_text = forms.CharField(
        label='Fields', widget=forms.Textarea(attrs={'rows': 8, 'spellcheck': 'false'}),
        help_text='One field per line: name | Label | type | required | choices: A; B | show if: field = value | '
                  'help: text. Types: ' + ', '.join(cs.FIELD_TYPES) + '.')

    class Meta:
        model = CustomSection
        fields = ['key', 'title', 'icon', 'description', 'fields_text', 'repeatable', 'applies_to_all', 'view_perm',
                  'edit_perm', 'order', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields['fields_text'].initial = cs.fields_to_text(self.instance.fields)
        _style(self)

    def clean_icon(self):
        icon = (self.cleaned_data.get('icon') or 'fa-list').strip()
        if not re.match(r'^fa-[a-z0-9-]{1,36}$', icon):
            raise forms.ValidationError('Use a Font Awesome icon name such as fa-list.')
        return icon

    def clean_fields_text(self):
        try:
            self.parsed_fields = cs.parse_fields(self.cleaned_data.get('fields_text'))
        except cs.FieldSpecError as exc:
            raise forms.ValidationError(str(exc))
        return self.cleaned_data['fields_text']

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.fields = self.parsed_fields
        if commit:
            obj.save()
        return obj


# -- settings ---------------------------------------------------------------------------

@login_required
def template_list(request):
    _require_settings(request)
    return render(request, 'customer360/templates/list.html', {
        'templates': ProfileTemplate.objects.prefetch_related('custom_sections').order_by('name'),
        'sections': CustomSection.objects.order_by('order', 'title'),
    })


@login_required
def template_edit(request, pk=None):
    _require_settings(request)
    obj = get_object_or_404(ProfileTemplate, pk=pk) if pk else ProfileTemplate()
    form = ProfileTemplateForm(request.POST or None, instance=obj, initial={'sections': obj.sections})
    if request.method == 'POST' and form.is_valid():
        created = obj.pk is None
        tpl = form.save(commit=False)
        tpl.sections = form.cleaned_data['sections']
        if created:
            tpl.created_by = request.user
        tpl.save()
        form.save_m2m()
        _audit(request, 'create' if created else 'update', None, 'profile_template', tpl,
               f'Profile template "{tpl.name}" {"created" if created else "updated"}.', fields=sorted(form.changed_data))
        messages.success(request, f'Profile template "{tpl.name}" saved.')
        return redirect('customer360:profile_templates')
    return render(request, 'customer360/templates/form.html', {
        'form': form, 'title': 'Profile template' if obj.pk else 'New profile template', 'obj': obj})


@login_required
def section_edit(request, pk=None):
    _require_settings(request)
    obj = get_object_or_404(CustomSection, pk=pk) if pk else CustomSection()
    form = CustomSectionForm(request.POST or None, instance=obj)
    if request.method == 'POST' and form.is_valid():
        created = obj.pk is None
        sec = form.save(commit=False)
        if created:
            sec.created_by = request.user
        sec.save()
        _audit(request, 'create' if created else 'update', None, 'custom_section', sec,
               f'Custom section "{sec.title}" {"created" if created else "updated"}.', fields=sorted(form.changed_data))
        messages.success(request, f'Custom section "{sec.title}" saved.')
        return redirect('customer360:profile_templates')
    return render(request, 'customer360/templates/form.html', {
        'form': form, 'title': 'Custom section' if obj.pk else 'New custom section', 'obj': obj})


# -- customer --------------------------------------------------------------------------

@login_required
def customer_template(request, org_id):
    org = access.get_org_or_404(request, org_id)
    access.require_edit(request, org, 'org_manage_settings')
    current = CustomerTemplate.objects.filter(organization=org).select_related('template').first()
    templates = ProfileTemplate.objects.filter(is_active=True).order_by('name')
    back = reverse('accounts:organization_detail', args=[org.pk])
    if request.method == 'POST':
        raw = request.POST.get('template', '')
        with transaction.atomic():
            if not raw:
                if current is not None:
                    current.delete()
                    _audit(request, 'delete', org, 'customer_template', current,
                           f'Profile template removed from {org.name}.')
                messages.success(request, 'No profile template: every section is shown.')
                return redirect(back)
            tpl = get_object_or_404(ProfileTemplate, pk=raw, is_active=True)
            if current is None:
                current = CustomerTemplate(organization=org)
            current.template = tpl
            current.assigned_by = request.user
            current.save()
            profile = CustomerProfile.objects.filter(organization=org).first()
            if tpl.industry and (profile is None or not profile.industry):
                profile = profile or CustomerProfile(organization=org)
                profile.industry = tpl.industry
                profile.updated_by = request.user
                profile.save()
        _audit(request, 'update', org, 'customer_template', current, f'Profile template "{tpl.name}" applied to '
                                                                    f'{org.name}.', template=tpl.pk)
        messages.success(request, f'Profile template "{tpl.name}" applied.')
        return redirect(back)
    return render(request, 'customer360/templates/customer_template.html', {
        'organization': org, 'templates': templates, 'current': current, 'back': back,
        'can_manage_templates': _can_manage_templates(request)})


def _section_or_404(request, org, key):
    section = next((s for s in cs.applicable_sections(org, request) if s.key == key), None)
    if section is None or not access.can_edit(request, org, section.view_perm):
        raise Http404
    return section


def _back(org):
    return reverse('accounts:organization_detail', args=[org.pk]) + '?tab=custom'


@login_required
def record_edit(request, org_id, key, pk=None):
    org = access.get_org_or_404(request, org_id)
    section = _section_or_404(request, org, key)
    if not cs.can_edit_section(request, org, section):
        raise PermissionDenied('Your role may not change this section.')
    record = get_object_or_404(CustomSectionRecord, pk=pk, organization=org, section=section) if pk else None
    if record is None and not section.repeatable:
        record = CustomSectionRecord.objects.filter(organization=org, section=section).first()
    initial, hidden = cs.RecordForm.initial_from(section, record, request.user, org)
    if request.method == 'POST':
        form = cs.RecordForm(request.POST, section=section, organization=org, user=request.user)
        form.hidden_credentials = hidden
        if form.is_valid():
            created = record is None
            if created:
                record = CustomSectionRecord(organization=org, section=section, created_by=request.user)
            before = dict(record.data or {})
            record.data = form.data_for_storage()
            record.updated_by = request.user
            record.save()
            changed = sorted(k for k in set(before) | set(record.data) if before.get(k) != record.data.get(k))
            _audit(request, 'create' if created else 'update', org, 'custom_record', record,
                   f'{section.title} record {"added" if created else "updated"}.', section=section.key,
                   fields=changed)
            messages.success(request, f'{section.title} saved.')
            return redirect(_back(org))
    else:
        form = cs.RecordForm(initial=initial, section=section, organization=org, user=request.user)
    return render(request, 'customer360/templates/record_form.html', {
        'organization': org, 'section': section, 'form': form, 'record': record, 'cancel_url': _back(org),
        'hidden_credentials': bool(hidden)})


@login_required
@require_POST
def record_delete(request, org_id, key, pk):
    org = access.get_org_or_404(request, org_id)
    section = _section_or_404(request, org, key)
    if not cs.can_edit_section(request, org, section):
        raise PermissionDenied('Your role may not change this section.')
    record = get_object_or_404(CustomSectionRecord, pk=pk, organization=org, section=section)
    _audit(request, 'delete', org, 'custom_record', record, f'{section.title} record deleted.', section=section.key)
    record.delete()
    messages.success(request, f'{section.title} record deleted (restorable under Deleted records).')
    return redirect(_back(org))
