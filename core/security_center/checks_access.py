"""Sign-in, privileged accounts, permissions, API keys and integration credentials."""
from __future__ import annotations

from datetime import timedelta

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from .base import attention, critical, day, n, names, not_applicable, ok

DORMANT_DAYS = 90
DORMANT_CUSTOMER_DAYS = 180
STALE_KEY_DAYS = 90
CREDENTIAL_AGE_DAYS = 365
MAX_SUPERUSERS = 5
WIDE_REVEAL_MIN = 4
CREDENTIAL_FIELDS = ('encrypted_credentials', 'credentials_encrypted', 'credentials', 'encrypted_password',
                     'admin_credentials', 'action_credentials', 'encrypted_webhook_secret', 'webhook_secret',
                     'hmac_secret', 'ingest_secret', 'token_hash', 'webhook_token_hash')


def _active():
    return get_user_model().objects.filter(is_active=True)


def _privileged_q():
    return Q(is_superuser=True) | Q(is_staff=True)


# --- sign-in -----------------------------------------------------------------

def mfa_required():
    from core import security_policy
    item = security_policy.describe()['require_2fa']
    fixed = ' (fixed by the server environment)' if item['locked'] else ''
    if item['value']:
        return ok(f'Required for every account{fixed}.')
    return attention(f'Not required{fixed}.', 'A guessed or reused password is enough to sign in.')


def mfa_coverage():
    from vault.security_summary import msp_accounts, without_second_factor
    staff = msp_accounts()
    missing = list(without_second_factor(staff).order_by('username').values_list('username', 'is_superuser'))
    total = staff.count()
    customers = _active().exclude(pk__in=staff.values('pk'))
    customer_total, customer_missing = customers.count(), without_second_factor(customers).count()
    observed = (f'{total - len(missing)} of {total} administrators and technicians and '
                f'{customer_total - customer_missing} of {customer_total} customer accounts have a second factor.')
    if not missing:
        return ok(observed, 'Every administrator and technician has an authenticator app or passkey.')
    supers = sum(1 for _u, su in missing if su)
    build = critical if supers else attention
    reason = (f'{n(supers, "administrator")} without a second factor can reach every customer.' if supers else
              'Technicians without a second factor depend on their password alone.')
    return build(observed, reason, scope=n(len(missing), 'administrator or technician',
                                           'administrators and technicians'),
                 details=names(u + (' (administrator)' if su else '') for u, su in missing))


def mfa_exceptions():
    from accounts.models import HardwareKeyExemption, UserProfile
    from oidc_sso.models import OIDCProvider
    now = timezone.now()
    trusted = bool(getattr(settings, 'AZURE_SSO_TRUSTED_AS_2FA', False))
    providers = OIDCProvider.objects.filter(enabled=True, accept_idp_mfa=True).count()
    exempt = list(HardwareKeyExemption.objects.filter(approved_at__isnull=False, ended_at__isnull=True,
                                                      until__gt=now).values_list('user__username', flat=True))
    emergency = list(UserProfile.objects.filter(is_break_glass=True, user__is_active=True)
                     .values_list('user__username', flat=True))
    observed = (f'Every Microsoft sign-in counts as a second factor: {"yes" if trusted else "no"}. '
                f'Identity providers whose own second factor is accepted: {providers}. '
                f'Active hardware-key exemptions: {len(exempt)}. Emergency accounts: {len(emergency)}.')
    details = names([f'Hardware-key exemption: {u}' for u in exempt] + [f'Emergency account: {u}' for u in emergency])
    if trusted:
        return attention(observed, 'A Microsoft sign-in skips the second factor even when Microsoft reports none.',
                         details=details)
    if exempt:
        return attention(observed, 'Temporary exemptions lower the sign-in strength of these accounts.',
                         scope=n(len(exempt), 'account'), details=details)
    return ok(observed, 'No exception skips the second factor without evidence.', details=details)


def default_password():
    from core.readiness import superusers_with_default_password
    users = superusers_with_default_password()
    if users:
        return critical(f'{n(len(users), "administrator")} still with the former installer password.',
                        'That password was published. Sign-in with it is refused, but the account must be reset.',
                        scope=n(len(users), 'account'), details=names(u.get_username() for u in users))
    return ok('No administrator has the former installer password.')


def signin_limits():
    from core import security_policy
    weaker, shown = [], []
    lower_is_weaker = {'password_min_length', 'lockout_duration_minutes'}
    labels = {'password_min_length': 'minimum password length', 'failed_login_attempts': 'failed attempts allowed',
              'lockout_duration_minutes': 'lockout minutes', 'session_idle_timeout_minutes': 'idle minutes',
              'session_timeout_minutes': 'session minutes'}
    for key, label in labels.items():
        value, default = security_policy.get(key), security_policy.ITEMS[key].default
        shown.append(f'{label} {value:g}')
        if (value < default) if key in lower_is_weaker else (value > default):
            weaker.append(label)
    observed = ', '.join(shown).capitalize() + '.'
    if weaker:
        return attention(observed, 'Weaker than the shipped defaults: ' + ', '.join(weaker) + '.')
    return ok(observed, 'At least as strict as the shipped defaults.')


# --- privileged accounts -----------------------------------------------------

def superusers():
    from tech_access.models import ProtectionSettings
    users = list(_active().filter(is_superuser=True).order_by('username').values_list('username', flat=True))
    approval = ProtectionSettings.objects.filter(pk=1, superuser_grant_requires_approval=True).exists()
    observed = (f'{n(len(users), "active administrator")} (superuser). A second administrator must approve new '
                f'ones: {"yes" if approval else "no"}.')
    kw = {'scope': n(len(users), 'account'), 'details': names(users)}
    if len(users) > MAX_SUPERUSERS:
        return attention(observed, f'More than {MAX_SUPERUSERS} accounts control the whole installation.', **kw)
    if len(users) < 2:
        return attention(observed, 'Changes that need a second administrator cannot be approved, and losing this '
                                   'account means recovery on the server.', **kw)
    return ok(observed, 'A small group with a second person to approve and recover.', **kw)


def dormant_privileged():
    cutoff = timezone.now() - timedelta(days=DORMANT_DAYS)
    rows = list(_active().filter(_privileged_q() | Q(profile__user_type='staff'))
                .filter(Q(last_login__lt=cutoff) | Q(last_login__isnull=True, date_joined__lt=cutoff))
                .order_by('username').values_list('username', 'last_login').distinct())
    if rows:
        return attention(f'{n(len(rows), "account")} without a sign-in for {DORMANT_DAYS} days.',
                         'Unused accounts with wide access are rarely watched and easily forgotten.',
                         scope=n(len(rows), 'account'),
                         details=names(f'{u}: last sign-in {day(at)}' for u, at in rows))
    return ok(f'Every administrator and technician signed in within {DORMANT_DAYS} days.')


def inactive_privileged():
    rows = list(get_user_model().objects.filter(is_active=False).filter(_privileged_q())
                .order_by('username').values_list('username', flat=True))
    if rows:
        return attention(f'{n(len(rows), "disabled account")} still marked as administrator or Django staff.',
                         'Enabling the account again would give the old rights back at once.',
                         scope=n(len(rows), 'account'), details=names(rows))
    return ok('No disabled account keeps administrator rights.')


def django_staff_flag():
    rows = list(_active().filter(is_staff=True, is_superuser=False).order_by('username')
                .values_list('username', flat=True))
    if rows:
        return attention(f'{n(len(rows), "account")} with the Django staff flag but not administrator.',
                         'The flag opens the Django admin site, which bypasses the normal pages.',
                         scope=n(len(rows), 'account'), details=names(rows))
    return ok('Only administrators can open the Django admin site.')


# --- permissions -------------------------------------------------------------

def access_reviews():
    from accounts.access_reviews import overdue_count
    from accounts.models import RoleReviewItem
    items, overdue = RoleReviewItem.objects.filter(status=RoleReviewItem.OPEN).count(), overdue_count()
    observed = f'{n(items, "open role finding")}; {n(overdue, "overdue access review")}.'
    if items or overdue:
        return attention(observed, 'Assignments that may be wider than intended have not been decided.')
    return ok(observed)


def wide_reveal():
    staff = _active().filter(is_superuser=False, profile__user_type='staff')
    total = staff.count()
    wide = list(staff.filter(profile__global_role_template__vault_view_password=True).order_by('username')
                .values_list('username', flat=True))
    observed = f'{len(wide)} of {n(total, "technician")} may reveal passwords through a role for every customer.'
    if not total:
        return not_applicable('There are no technician accounts besides administrators.')
    if len(wide) >= WIDE_REVEAL_MIN and len(wide) * 2 > total:
        return attention(observed, 'Most technicians can reveal passwords of every customer.',
                         scope=n(len(wide), 'account'), details=names(wide))
    return ok(observed, 'Administrators can reveal as well and are not counted.', details=names(wide))


# --- API keys and integration credentials ------------------------------------

def _live_keys():
    from api.models import APIKey
    now = timezone.now()
    return APIKey.objects.filter(is_active=True, user__is_active=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now))


def _key_lines(keys):
    return names(f'{name} ({org}), last used {day(at)}' for name, org, at in
                 keys.order_by('name').values_list('name', 'organization__name', 'last_used_at'))


def stale_api_keys():
    keys = _live_keys()
    total = keys.count()
    if not total:
        return not_applicable('There are no working API keys.')
    cutoff = timezone.now() - timedelta(days=STALE_KEY_DAYS)
    stale = keys.filter(Q(last_used_at__lt=cutoff) | Q(last_used_at__isnull=True, created_at__lt=cutoff))
    count = stale.count()
    if count:
        return attention(f'{count} of {n(total, "working key")} not used for {STALE_KEY_DAYS} days.',
                         'A forgotten key still works for whoever holds it.', scope=n(count, 'API key'),
                         details=_key_lines(stale))
    return ok(f'All {n(total, "working key")} used within {STALE_KEY_DAYS} days.')


def broad_api_keys():
    keys = _live_keys()
    total = keys.count()
    if not total:
        return not_applicable('There are no working API keys.')
    broad = keys.filter(resource_scopes__isnull=True)
    count, endless = broad.count(), keys.filter(expires_at__isnull=True).count()
    observed = f'{count} of {n(total, "working key")} without resource limits; {endless} without an end date.'
    if count:
        return attention(observed, 'A key without resource limits reaches everything its owner may.',
                         scope=n(count, 'API key'), details=_key_lines(broad))
    return ok(observed, 'Every working key is limited to named resources.')


def _credential_changes(labels):
    """{(label, pk): time} of the newest audited change to a credential field."""
    from audit.models import AuditLog
    out = {}
    rows = AuditLog.objects.filter(object_type__in=labels, action='update').order_by('timestamp').values_list(
        'object_type', 'object_id', 'timestamp', 'extra_data')
    for label, pk, at, extra in rows.iterator():
        if set((extra or {}).get('changed_fields') or ()) & set(CREDENTIAL_FIELDS):
            out[(label, pk)] = at
    return out


def _model_connections(model, fields, changed):
    label = f'{model._meta.app_label}.{model.__name__}'
    active = 'is_active' if 'is_active' in fields else 'active'
    wanted = fields & {'id', 'name', 'created_at', 'credentials_updated_at', 'credentials_expire_on'}
    for row in model._base_manager.filter(**{active: True}).only(*wanted):
        dates = [row.created_at, changed.get((label, row.pk)), getattr(row, 'credentials_updated_at', None)]
        yield (model._meta.verbose_name, getattr(row, 'name', '') or f'#{row.pk}',
               max(filter(None, dates), default=None), getattr(row, 'credentials_expire_on', None))


def _connections():
    """(kind, name, newest known credential date, expiry date) of every active connection that holds one."""
    from integrations.settings_audit import CONNECTION_MODELS
    fields = {m: {f.name for f in m._meta.concrete_fields}
              for m in (apps.get_model(a, name) for a, name in CONNECTION_MODELS)}
    fields = {m: cols for m, cols in fields.items() if cols & set(CREDENTIAL_FIELDS)}
    changed = _credential_changes([f'{m._meta.app_label}.{m.__name__}' for m in fields])
    return [row for m, cols in fields.items() for row in _model_connections(m, cols, changed)]


def _split_by_age(rows):
    """(past their end date, no known change within the limit)."""
    today, cutoff = timezone.localdate(), timezone.now() - timedelta(days=CREDENTIAL_AGE_DAYS)
    expired = [r for r in rows if r[3] and r[3] <= today]
    return expired, [r for r in rows if r not in expired and (r[2] is None or r[2] < cutoff)]


def integration_credentials():
    rows = _connections()
    if not rows:
        return not_applicable('No active integration stores a credential.')
    expired, old = _split_by_age(rows)
    observed = (f'{len(old)} of {n(len(rows), "active connection")} with no recorded credential change for '
                f'{CREDENTIAL_AGE_DAYS} days; {len(expired)} past the recorded end date.')
    if not (expired or old):
        return ok(observed, 'Measured from the creation date or the newest recorded change.')
    lines = [f'{kind} "{name}": credential end date passed' for kind, name, _at, _e in expired]
    lines += [f'{kind} "{name}": last known change {day(at)}' for kind, name, at, _e in old]
    return attention(observed, 'Old credentials have had more time and more places to leak.',
                     scope=n(len(expired) + len(old), 'connection'), details=names(lines))


# --- customer portal ---------------------------------------------------------

def portal_accounts():
    from vault.security_summary import msp_accounts
    users = _active().filter(is_staff=False).exclude(pk__in=msp_accounts().values('pk'))
    total = users.count()
    if not total:
        return not_applicable('There are no active customer accounts.')
    cutoff = timezone.now() - timedelta(days=DORMANT_CUSTOMER_DAYS)
    dormant = users.filter(Q(last_login__lt=cutoff) | Q(last_login__isnull=True, date_joined__lt=cutoff))
    count = dormant.count()
    observed = f'{count} of {n(total, "active customer account")} without a sign-in for {DORMANT_CUSTOMER_DAYS} days.'
    if count:
        return attention(observed, 'People who left a customer may still have a working account.',
                         scope=n(count, 'account'),
                         details=names(dormant.order_by('username').values_list('username', flat=True)))
    return ok(observed)


def public_links():
    from core.models import SecureNote
    from docs.share_models import DocumentShareLink
    from psa.models import InvoiceViewLink
    now = timezone.now()
    docs = DocumentShareLink.objects.filter(revoked_at__isnull=True, expires_at__gt=now)
    open_docs = docs.filter(password_hash='', expires_at__gt=now + timedelta(days=30)).count()
    notes = SecureNote.objects.filter(link_only=True, is_deleted=False, access_token_hash__isnull=False)
    endless = notes.filter(expires_at__isnull=True).count()
    live_notes = endless + notes.filter(expires_at__gt=now).count()
    invoices = InvoiceViewLink.objects.filter(revoked_at__isnull=True, expires_at__gt=now).count()
    observed = (f'Working links: {docs.count()} to documents, {live_notes} to secure notes, {invoices} to invoices. '
                f'{open_docs} document links without a password last more than 30 days; {endless} secure note links '
                f'have no end date.')
    if open_docs or endless:
        return attention(observed, 'Anyone who gets such a link can open it for a long time.',
                         scope=n(open_docs + endless, 'link'))
    return ok(observed)
