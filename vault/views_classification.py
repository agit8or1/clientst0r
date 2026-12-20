"""Security classification pages (roadmap 151.7, WP-06).

* ``classification_policy`` - Vault -> Classifications: the effective
  defaults per classification, install-wide and per customer; editing the
  global and customer policy rows (``vault_security_admin`` at that scope plus
  a confirmed identity) and the single-administrator mode (install-wide
  ``vault_security_admin``, confirmed identity, typed confirmation).
* ``password_classification`` - one entry's classification and its
  stricter-only overrides. Raising the classification or adding a
  restriction needs ``vault_edit`` on the entry; lowering it or removing a
  restriction needs ``vault_security_admin`` at the entry's customer (the
  owner, for a personal entry) plus a confirmed identity.

Every change is written with a durable audit row in the same transaction
(no audit row, no change) and bumps the vault policy generation, so it
applies on the next request on every worker. Nothing here reads or shows a
secret.
"""
from __future__ import annotations

import copy

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.debug import sensitive_post_parameters

from audit.guard import audited_change
from audit.vault_fields import require_security_audit
from core.models import Organization

from . import classification as vc
from .models import Password, VaultClassificationPolicy, VaultSecuritySettings
from .policy_state import can_admin_vault_security, can_view_vault_security

SINGLE_ADMIN_CONFIRM = 'single admin'


def _fresh_auth(request) -> str:
    """'' when the user confirmed their identity recently (or with this POST)."""
    from tech_access.protected import has_fresh_auth, reauthenticate
    password = request.POST.get('confirm_password', '')
    if password:
        err = reauthenticate(request, password, request.POST.get('confirm_otp', ''))
        if err:
            return err
    if not has_fresh_auth(request):
        return 'Confirm your password (and authenticator code) to make this change.'
    return ''


def _value_label(name, value):
    if name in vc.WINDOW_FIELDS:
        return dict(vc.FRESH_AUTH_CHOICES).get(value, f'{value} seconds')
    if name in vc.ALLOWANCE_FIELDS:
        return 'Allowed' if value else 'Blocked'
    return 'Yes' if value else 'No'


def _parse_value(name, raw):
    """POST value -> policy value; '' = not set (inherit). ValueError on junk."""
    raw = (raw or '').strip()
    if raw == '':
        return None, False
    if name in vc.WINDOW_FIELDS:
        if raw == 'none':
            return None, True
        seconds = int(raw)
        if seconds not in {s for s, _ in vc.FRESH_AUTH_CHOICES if s is not None}:
            raise ValueError(name)
        return seconds, True
    if raw not in ('true', 'false'):
        raise ValueError(name)
    return raw == 'true', True


def _row_value_token(name, settings):
    if name not in settings:
        return ''
    value = settings[name]
    if name in vc.WINDOW_FIELDS:
        return 'none' if value is None else str(value)
    return 'true' if value else 'false'


# --- install-wide and customer policy ------------------------------------------------------

def _viewable_orgs(user):
    orgs = Organization.objects.filter(is_active=True).order_by('name')
    return [o for o in orgs if can_view_vault_security(user, o)]


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
@audited_change('vault_classification_policy_change')
def classification_policy(request):
    org = None
    org_param = request.POST.get('org') if request.method == 'POST' else request.GET.get('org')
    if org_param:
        try:
            org = get_object_or_404(Organization, pk=int(org_param))
        except (TypeError, ValueError):
            raise Http404
    if org is None and not org_param and not can_view_vault_security(request.user, None):
        from core.middleware import get_request_organization
        org = get_request_organization(request)  # the selected customer, for customer-scoped viewers
    if not can_view_vault_security(request.user, org):
        raise PermissionDenied("You don't have permission to view vault security settings.")
    can_admin = can_admin_vault_security(request.user, org)
    can_admin_install = can_admin_vault_security(request.user, None)
    edit = request.POST.get('classification') if request.method == 'POST' else request.GET.get('edit')
    if edit not in vc.CLASSIFICATIONS:
        edit = None

    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        back = reverse('vault:classification_policy') + (f'?org={org.pk}' if org else '')
        if action == 'single_admin':
            if org is not None or not can_admin_install:
                raise PermissionDenied('Only an install-wide vault security administrator can change this.')
            err = _fresh_auth(request)
            enable = request.POST.get('single_admin_mode') == 'on'
            if not err and enable and request.POST.get('confirm_text', '').strip().lower() != SINGLE_ADMIN_CONFIRM:
                err = f'Type "{SINGLE_ADMIN_CONFIRM}" to turn on single-administrator mode.'
            if err:
                messages.error(request, err)
                return redirect(back)
            with transaction.atomic():
                row = VaultSecuritySettings.get_solo()
                if row.single_admin_mode != enable:
                    row.single_admin_mode = enable
                    row.updated_by = request.user
                    row.save()
                    require_security_audit('vault_classification_policy_change', request=request,
                                           user=request.user, action='update',
                                           object_type='vault_security_settings', object_id=1,
                                           object_repr='Vault security settings',
                                           description=f'Single-administrator mode turned {"on" if enable else "off"}',
                                           extra={'single_admin_mode': enable})
            messages.success(request, f'Single-administrator mode is {"on" if enable else "off"}.')
            return redirect(back)

        if not can_admin or edit is None:
            raise PermissionDenied("You don't have permission to change vault classification policy.")
        err = _fresh_auth(request)
        if err:
            messages.error(request, err)
            return redirect(back + ('&' if org else '?') + f'edit={edit}')
        mandatory_above = vc.mandatory_fields_for(edit) if org is not None else vc.BUILTIN_MANDATORY.get(
            edit, frozenset())
        inherited = vc.baseline_policy(edit, None) if org is not None else vc.DEFAULTS[edit]
        settings, errors = {}, []
        for name in vc.EDITABLE_FIELDS:
            try:
                value, present = _parse_value(name, request.POST.get(f'f_{name}'))
            except (TypeError, ValueError):
                errors.append(f'{vc.FIELD_LABELS[name]}: not a valid value.')
                continue
            if not present:
                continue
            if name in mandatory_above and vc.stricter(name, getattr(inherited, name), value) != value:
                errors.append(f'{vc.FIELD_LABELS[name]} is mandatory at a higher level and cannot be relaxed.')
                continue
            settings[name] = value
        mandatory = []
        if org is None:
            mandatory = sorted(n for n in vc.EDITABLE_FIELDS if request.POST.get(f'm_{n}') == 'on')
        if errors:
            for e in errors:
                messages.error(request, e)
            return redirect(back + ('&' if org else '?') + f'edit={edit}')
        with transaction.atomic():
            row = VaultClassificationPolicy.objects.filter(organization=org, classification=edit).first()
            before = dict(row.settings) if row else {}
            if not settings and not mandatory:
                if row is not None:
                    row.delete()
            else:
                if row is None:
                    row = VaultClassificationPolicy(organization=org, classification=edit)
                # Fields not offered here (kept for later packages) are preserved.
                kept = {k: v for k, v in (row.settings or {}).items() if k not in vc.EDITABLE_FIELDS}
                kept_m = [m for m in (row.mandatory_fields or []) if m not in vc.EDITABLE_FIELDS]
                row.settings = {**kept, **settings}
                row.mandatory_fields = kept_m + mandatory if org is None else list(row.mandatory_fields or [])
                row.updated_by = request.user
                row.save()
            require_security_audit('vault_classification_policy_change', request=request, user=request.user,
                          action='update', organization=org, object_type='vault_classification_policy',
                          object_id=row.pk if row and row.pk else None,
                          object_repr=f'{vc.classification_label(edit)} policy',
                          description=(f'{vc.classification_label(edit)} classification policy changed '
                                       f'({"customer " + org.name if org else "install-wide"})'),
                          extra={'classification': edit, 'scope': 'customer' if org else 'global',
                                 'before': before, 'after': settings, 'mandatory': mandatory})
        messages.success(request, f'{vc.classification_label(edit)} policy saved. It applies from the next request.')
        return redirect(back)

    # --- GET ---
    columns = []
    for c in vc.CLASSIFICATIONS:
        policy = vc.baseline_policy(c, org.pk if org else None, request)
        mandatory = vc.mandatory_fields_for(c, request)
        columns.append({
            'key': c, 'label': vc.classification_label(c),
            'values': [{'name': n, 'label': _value_label(n, getattr(policy, n)), 'mandatory': n in mandatory}
                       for n in vc.EDITABLE_FIELDS],
            'blocked': vc.needed_factors(policy) and [
                vc.FACTOR_LABELS[f] for f in vc.needed_factors(policy) if not vc.FACTOR_AVAILABLE.get(f)],
            'count': Password.objects.filter(classification=c, **({'organization': org} if org else {})).count(),
        })
    rows = [{'name': n, 'label': vc.FIELD_LABELS[n],
             'cells': [col['values'][i] for col in columns]} for i, n in enumerate(vc.EDITABLE_FIELDS)]
    editor = None
    if edit and can_admin:
        row = VaultClassificationPolicy.objects.filter(organization=org, classification=edit).first()
        settings = (row.settings if row else {}) or {}
        mandatory = set((row.mandatory_fields if row and org is None else []) or [])
        mandatory_above = vc.mandatory_fields_for(edit, request) if org is not None else frozenset()
        inherited = vc.baseline_policy(edit, None, request) if org is not None else vc.DEFAULTS[edit]
        editor = {
            'classification': edit, 'label': vc.classification_label(edit),
            'fields': [{
                'name': n, 'label': vc.FIELD_LABELS[n], 'window': n in vc.WINDOW_FIELDS,
                'allowance': n in vc.ALLOWANCE_FIELDS, 'current': _row_value_token(n, settings),
                'inherited': _value_label(n, getattr(inherited, n)), 'mandatory': n in mandatory,
                'locked': n in mandatory_above,
            } for n in vc.EDITABLE_FIELDS],
        }
    settings_row = VaultSecuritySettings.objects.filter(pk=1).first()
    return render(request, 'vault/classification/policy.html', {
        'org': org,
        'orgs': _viewable_orgs(request.user),
        'columns': columns,
        'rows': rows,
        'editor': editor,
        'can_admin': can_admin,
        'can_admin_install': can_admin_install,
        'single_admin_mode': bool(settings_row and settings_row.single_admin_mode),
        'single_admin_confirm': SINGLE_ADMIN_CONFIRM,
        'window_choices': [('none' if s is None else str(s), label) for s, label in vc.FRESH_AUTH_CHOICES],
    })


# --- one credential ---------------------------------------------------------------------------

def _credential_for(request, pk, permission):
    from .views import _password_for_change
    return _password_for_change(request, pk, permission)


def _may_lower(user, password) -> bool:
    if password.is_personal:
        return password.personal_owner_id == user.pk
    return can_admin_vault_security(user, password.organization)


def _overrides_from_post(post):
    values = {}
    for name in vc.EDITABLE_FIELDS:
        raw = post.get(f'o_{name}', '')
        if name in vc.WINDOW_FIELDS:
            values[name] = raw if raw not in ('', 'none') else None
        elif name in vc.ALLOWANCE_FIELDS:
            values[name] = False if raw == 'block' else None
        else:
            values[name] = True if raw == 'on' else None
    return vc.normalise_overrides(values)


@login_required
@sensitive_post_parameters('confirm_password', 'confirm_otp')
@audited_change('vault_classification_change')
def password_classification(request, pk):
    from .views import VaultChangeRefused, _change_refused
    try:
        password, org = _credential_for(request, pk, 'vault_view')
    except VaultChangeRefused as refused:   # 151.4 decision: lockdown, suspension, policy unavailable
        return _change_refused(request, refused)
    from .permissions import can_access_password
    can_edit = password.is_personal or can_access_password(request.user, password, 'vault_edit')
    may_lower = _may_lower(request.user, password)

    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied("You don't have permission to change this entry.")
        new_class = request.POST.get('classification', '')
        if new_class not in vc.CLASSIFICATIONS:
            messages.error(request, 'Choose a classification.')
            return redirect('vault:password_classification', pk=password.pk)
        try:
            new_overrides = _overrides_from_post(request.POST)
        except (TypeError, ValueError):
            messages.error(request, 'One of the additional requirements has an invalid value.')
            return redirect('vault:password_classification', pk=password.pk)
        old_class, old_overrides = password.classification, dict(password.policy_overrides or {})
        relaxed = vc.relaxes(old_overrides, new_overrides)
        lowering = vc.is_lowering(old_class, new_class)
        if lowering or relaxed:
            if not may_lower:
                messages.error(request, 'Lowering the classification or removing a requirement needs a vault '
                                        'security administrator for this customer.')
                return redirect('vault:password_classification', pk=password.pk)
            err = _fresh_auth(request)
            if err:
                messages.error(request, err)
                return redirect('vault:password_classification', pk=password.pk)
        probe = copy.copy(password)
        probe.classification, probe.policy_overrides = new_class, new_overrides
        problems = vc.lockout_problems(vc.resolve_policy(probe, request=request), probe)
        if problems and not (new_class == old_class and not vc.relaxes(new_overrides, old_overrides)):
            # Refused unless the change only relaxes an entry that is already in that state.
            messages.error(request, f'{vc.classification_label(new_class)} with these requirements cannot be '
                                    'used for this entry yet: ' + ' '.join(problems))
            return redirect('vault:password_classification', pk=password.pk)
        if new_class == old_class and new_overrides == vc._clean(old_overrides):
            messages.info(request, 'Nothing changed.')
            return redirect('vault:password_classification', pk=password.pk)
        with transaction.atomic():
            Password.objects.filter(pk=password.pk).update(classification=new_class,
                                                           policy_overrides=new_overrides)
            require_security_audit('vault_classification_change', request=request, user=request.user, action='update',
                          organization=password.organization, object_type='password', object_id=password.pk,
                          object_repr=(password.title or '')[:255],
                          description=(f"Classification of '{password.title}' changed from "
                                       f'{vc.classification_label(old_class)} to '
                                       f'{vc.classification_label(new_class)}'),
                          extra={'channel': 'web', 'from': old_class, 'to': new_class,
                                 'overrides_before': old_overrides, 'overrides_after': new_overrides,
                                 'lowered': lowering, 'relaxed': relaxed})
        messages.success(request, 'Classification saved. It applies from the next request.')
        return redirect('vault:password_classification', pk=password.pk)

    policy = vc.resolve_policy(password, request=request)
    overrides = vc._clean(password.policy_overrides)
    choices = []
    for c in vc.CLASSIFICATIONS:
        problems = [] if c == password.classification else vc.assignable(c, password, request=request)
        choices.append({'key': c, 'label': vc.classification_label(c), 'problems': problems,
                        'lower': vc.is_lowering(password.classification, c)})
    effective = [{'label': vc.FIELD_LABELS[n], 'value': _value_label(n, getattr(policy, n)),
                  'override': n in overrides} for n in vc.EDITABLE_FIELDS]
    effective.append({'label': 'Approval before each reveal', 'value': 'Yes' if policy.approval_required else 'No',
                      'override': bool(password.requires_reveal_approval)})
    editor = [{'name': n, 'label': vc.FIELD_LABELS[n], 'window': n in vc.WINDOW_FIELDS,
               'allowance': n in vc.ALLOWANCE_FIELDS,
               'current': ('none' if overrides.get(n) is None else str(overrides[n])) if n in vc.WINDOW_FIELDS
               else ('block' if overrides.get(n) is False else ('on' if overrides.get(n) is True else ''))}
              for n in vc.EDITABLE_FIELDS]
    return render(request, 'vault/classification/password.html', {
        'password': password,
        'policy': policy,
        'sources': [s for s in policy.sources if s != 'default'],
        'choices': choices,
        'effective': effective,
        'editor': editor,
        'can_edit': can_edit,
        'may_lower': may_lower,
        'window_choices': [('none' if s is None else str(s), label) for s, label in vc.FRESH_AUTH_CHOICES],
    })
