"""Install-wide settings and per-scope switches of Cryptographic Security (158)."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import Organization

# (field, label). Every switch is off until an administrator turns it on, and
# is effective only while core.SystemSetting.crypto_security_enabled is on
# (crypto_security.access.feature_enabled).
FEATURE_SWITCHES = (
    ('collection_enabled', 'Inventory collection'),
    ('integrations_enabled', 'Integrations'),
    ('scheduled_assessments_enabled', 'Scheduled assessments'),
    ('reports_enabled', 'Reports'),
    ('notifications_enabled', 'Notifications'),
    ('portal_enabled', 'Customer portal visibility'),
    ('ai_enabled', 'AI assistance (OPTIONAL AI)'),
    ('remediation_enabled', 'Remediation workflow'),
    ('costs_enabled', 'Cost forecasting'),
    ('standards_updates_enabled', 'Standards updates'),
)
SWITCH_KEYS = frozenset(f for f, _l in FEATURE_SWITCHES)


class CryptoSecuritySettings(models.Model):
    """Singleton (pk=1). Read with `CryptoSecuritySettings.get()`."""
    collection_enabled = models.BooleanField(default=False)
    integrations_enabled = models.BooleanField(default=False)
    scheduled_assessments_enabled = models.BooleanField(default=False)
    reports_enabled = models.BooleanField(default=False)
    notifications_enabled = models.BooleanField(default=False)
    portal_enabled = models.BooleanField(default=False)
    ai_enabled = models.BooleanField(default=False)
    remediation_enabled = models.BooleanField(default=False)
    costs_enabled = models.BooleanField(default=False)
    standards_updates_enabled = models.BooleanField(default=False)
    disabled_categories = models.JSONField(default=list, blank=True,
                                           help_text='Collection categories switched off for every customer.')
    two_person_approval = models.BooleanField(
        default=False, help_text='A collection authorization is approved by someone other than its requester.')
    max_authorization_days = models.PositiveSmallIntegerField(
        default=365, help_text='Longest time a collection authorization may run before it is renewed.')
    max_exception_days = models.PositiveSmallIntegerField(default=365, help_text='Longest time an exception may run.')
    TICKET_LEVELS = (('', 'Never'), ('critical', 'Critical'), ('high', 'High and critical'))
    auto_ticket_level = models.CharField(
        'open a ticket automatically for new findings', max_length=10, choices=TICKET_LEVELS, blank=True, default='',
        help_text='One ticket per customer and assessment, for all of them together. Needs the remediation workflow.')
    digest_hour = models.PositiveSmallIntegerField('send daily and weekly alerts from this hour', default=7)
    quiet_from = models.PositiveSmallIntegerField('send no alerts from this hour', null=True, blank=True)
    quiet_until = models.PositiveSmallIntegerField('until this hour', null=True, blank=True)
    escalate_days = models.PositiveSmallIntegerField(
        'pass on an urgent alert nobody has seen after this many days', default=0, help_text='0 passes nothing on.')
    escalate_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+', verbose_name='pass it on to')
    cleanup_enabled = models.BooleanField('delete expired records every day', default=False)
    keep_snapshots_days = models.PositiveSmallIntegerField('keep assessments, in days', default=1095)
    keep_findings_days = models.PositiveSmallIntegerField('keep settled findings, in days', default=1095)
    keep_reports_days = models.PositiveSmallIntegerField('keep reports, in days', default=1095)
    keep_imports_days = models.PositiveSmallIntegerField('keep import entries and past alerts, in days', default=365)
    cleaned_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Emergency stop: collection, assessments, integration activity and drafts
    # with AI are refused while set, and messages wait, whatever the switches
    # say. Pages stay readable.
    suspended_at = models.DateTimeField(null=True, blank=True, editable=False)
    suspended_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', editable=False)
    suspended_reason = models.CharField(max_length=300, blank=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_settings'

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def save_only(self, names):
        """Write these fields. An emergency stop pressed a moment ago stays in force."""
        self.save(update_fields=[*names, 'updated_at'])
        self.refresh_from_db()
        return self

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]


class ScopeSwitch(models.Model):
    """The module at one customer, or at one of its sites. A customer without
    a row is off; a site without a row follows its customer."""
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    location = models.ForeignKey('locations.Location', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='+')
    # 0 = the whole customer. A unique rule on a nullable column would let
    # MariaDB store two customer rows.
    site_key = models.PositiveBigIntegerField(default=0, editable=False)
    enabled = models.BooleanField(default=False)
    assessed_at = models.DateTimeField(null=True, blank=True, editable=False)
    # A failed run moves only this, so it neither blocks the others nor reads as done.
    attempted_at = models.DateTimeField(null=True, blank=True, editable=False)
    alerts_checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Legal hold: nothing of this customer is deleted.
    on_hold = models.BooleanField(default=False, editable=False)
    hold_reason = models.CharField(max_length=300, blank=True, editable=False)
    alerts_paused_until = models.DateTimeField(null=True, blank=True, editable=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'crypto_security_scope_switch'
        constraints = [models.UniqueConstraint(fields=['organization', 'site_key'], name='crypto_scope_unique')]

    def save(self, *args, **kwargs):
        self.site_key = self.location_id or 0
        super().save(*args, **kwargs)

    def clean(self):
        if self.location_id and not site_of(self.organization, self.location_id):
            raise ValidationError({'location': 'This site belongs to another customer.'})


def site_of(organization, location_id) -> bool:
    """The site is the customer's own, or one shared with it."""
    from customer360.sites import customer_locations
    return customer_locations(organization).filter(pk=location_id).exists()


def clean_keys(values, allowed, label):
    if not isinstance(values, list) or any(not isinstance(v, str) or v not in allowed for v in values):
        raise ValidationError(f'Choose {label} from the list.')
    return sorted(set(values))

