"""
Vault security state (roadmap 151.2, WP-03).

Database-backed state every worker reads, because production runs several
gunicorn workers on SQLite with a per-process LocMem cache: anything one
worker decides (a lockdown, a suspension, a policy change) must be visible to
the others on their next request, and must survive restarts.

  VaultPolicyGeneration   one row, a monotonic counter (accounts.AuthzGeneration
                          pattern). Bumped by every change to lockdowns,
                          suspensions and security settings (signals below);
                          vault.policy_state keeps a per-process snapshot keyed
                          by it, so a request costs one primary-key SELECT.
  VaultSessionGeneration  counters per scope (install / customer / user). A
                          vault unlock or fresh-auth stamp records their sum;
                          any bump in scope invalidates the stamp.
  VaultLockdown(+Target)  scoped emergency lockdowns; rows are never deleted,
                          active = recovered_at IS NULL.
  VaultSuspension         a per-user disclosure suspension, scoped to channels,
                          deduplicated by a unique key.
  VaultSecurityIncident   suspicious-access incidents, deduplicated by a unique
  (+Note)                 key so concurrent evaluators file one incident.
  VaultAccessCounter      per-actor minute buckets (no shared hot row).
  VaultCustomerTouch      which customers an actor touched per minute.
  VaultSecuritySettings   install-wide settings (one row).

Nothing here stores a secret value or anything derived from one: summaries,
reasons and notes are free text written by the application or an
administrator, and the code that writes them must never include secrets.
Actor ids on counters and incidents are plain integers (no foreign key), so
evidence survives deleting the user.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.db import IntegrityError, models, transaction
from django.db.models import F
from django.db.models.signals import post_delete, post_save
from django.utils import timezone

from core.models import Organization

USER_MODEL = django_settings.AUTH_USER_MODEL


class VaultPolicyGeneration(models.Model):
    """One row (pk=1). `value` only ever increases; vault.generation bumps it
    with `F('value') + 1` inside the caller's transaction. Reading it is one
    primary-key lookup."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    value = models.BigIntegerField(default=0)

    class Meta:
        db_table = 'vault_policy_generation'
        verbose_name = 'Vault policy generation'

    def __str__(self):
        return f'policy generation {self.value}'


class VaultSessionGeneration(models.Model):
    """Monotonic counters that end vault unlock / fresh-auth state.

    scope=install, scope_id=0  every session
    scope=organization         sessions acting on that customer
    scope=user                 that user's sessions

    vault.generation.session_generation(user, organization) returns the sum
    of the install, user and customer counters; since each only increases, a
    stamp equal to the current sum means none of them was bumped."""
    SCOPE_INSTALL = 'install'
    SCOPE_ORGANIZATION = 'organization'
    SCOPE_USER = 'user'
    SCOPE_CHOICES = [
        (SCOPE_INSTALL, 'Install'),
        (SCOPE_ORGANIZATION, 'Customer'),
        (SCOPE_USER, 'User'),
    ]
    scope = models.CharField(max_length=16, choices=SCOPE_CHOICES)
    scope_id = models.BigIntegerField(default=0)
    value = models.BigIntegerField(default=0)

    class Meta:
        db_table = 'vault_session_generation'
        constraints = [
            models.UniqueConstraint(fields=['scope', 'scope_id'], name='vault_sessgen_scope_uniq'),
        ]

    def __str__(self):
        return f'{self.scope}:{self.scope_id}={self.value}'


class VaultSecurityIncident(models.Model):
    """A suspicious-access incident (ARCHITECTURE.md section 6.4).

    `dedupe_key` is unique: concurrent evaluators race on the INSERT and the
    loser only bumps `occurrences` / `last_seen` (record()). `summary` is
    written by the application and never contains a secret."""
    SEVERITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]
    STATUS_OPEN, STATUS_ACK, STATUS_RESOLVED = 'open', 'acknowledged', 'resolved'
    STATUS_CHOICES = [
        (STATUS_OPEN, 'Open'),
        (STATUS_ACK, 'Acknowledged'),
        (STATUS_RESOLVED, 'Resolved'),
    ]

    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='medium')
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_OPEN, db_index=True)
    rule_key = models.CharField(max_length=64)
    actor_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                      help_text='User id of the actor (no foreign key: kept after deletion).')
    source = models.CharField(max_length=64, blank=True,
                              help_text='Source address for incidents not tied to a signed-in actor.')
    # Null = install-wide. Deleting a customer keeps the incident (evidence).
    organization = models.ForeignKey(Organization, on_delete=models.DO_NOTHING, db_constraint=False,
                                     null=True, blank=True, related_name='vault_security_incidents')
    dedupe_key = models.CharField(max_length=191, unique=True)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    occurrences = models.PositiveIntegerField(default=1)
    summary = models.TextField(blank=True)
    acknowledged_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='+')
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution = models.TextField(blank=True)
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               db_constraint=False, related_name='+')
    lockdown = models.ForeignKey('vault.VaultLockdown', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='incidents')

    class Meta:
        db_table = 'vault_security_incident'
        ordering = ['-last_seen', '-id']
        indexes = [
            models.Index(fields=['status', 'severity'], name='vault_inc_status_sev'),
            models.Index(fields=['organization', 'status'], name='vault_inc_org_status'),
        ]

    def __str__(self):
        return f'{self.get_severity_display()} {self.rule_key} ({self.status})'

    @classmethod
    def record(cls, dedupe_key, *, rule_key, severity='medium', actor_id=None, source='',
               organization=None, summary='', lockdown=None, now=None, using=None):
        """Create the incident for `dedupe_key`, or count one more occurrence
        of the existing one. Safe under concurrent callers on any worker:
        the unique key decides who creates it. Returns (incident, created)."""
        now = now or timezone.now()
        manager = cls.objects.db_manager(using)
        try:
            with transaction.atomic(using=manager.db):
                incident = manager.create(
                    dedupe_key=dedupe_key, rule_key=rule_key, severity=severity, actor_id=actor_id,
                    source=source or '', organization=organization, summary=summary, lockdown=lockdown,
                    first_seen=now, last_seen=now)
            return incident, True
        except IntegrityError:
            manager.filter(dedupe_key=dedupe_key).update(occurrences=F('occurrences') + 1, last_seen=now)
            return manager.get(dedupe_key=dedupe_key), False


class VaultIncidentNote(models.Model):
    """An administrator's note on an incident (no secrets)."""
    incident = models.ForeignKey(VaultSecurityIncident, on_delete=models.CASCADE, related_name='notes')
    author = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'vault_incident_note'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'note on incident {self.incident_id}'


class VaultLockdown(models.Model):
    """An emergency lockdown (ARCHITECTURE.md section 7). Active while
    `recovered_at` is null. Rows are never deleted: recovery sets the
    recovery fields. Saving one bumps the policy generation (signal), so
    every worker sees it on its next request."""
    SCOPE_INSTALL = 'install'
    SCOPE_CUSTOMER = 'customer'
    SCOPE_USER = 'user'
    SCOPE_CREDENTIALS = 'credentials'
    SCOPE_CLASSIFICATION = 'classification'
    SCOPE_API = 'api'
    SCOPE_EXTENSION = 'extension'
    SCOPE_MOBILE = 'mobile'
    SCOPE_CHOICES = [
        (SCOPE_INSTALL, 'Whole install'),
        (SCOPE_CUSTOMER, 'One customer'),
        (SCOPE_USER, 'One user'),
        (SCOPE_CREDENTIALS, 'Selected credentials'),
        (SCOPE_CLASSIFICATION, 'One classification'),
        (SCOPE_API, 'API access (REST and GraphQL)'),
        (SCOPE_EXTENSION, 'Browser extension'),
        (SCOPE_MOBILE, 'Mobile app'),
    ]
    RECOVERY_CHOICES = [
        ('console', 'Server console'),
        ('ui', 'Web interface'),
    ]

    scope = models.CharField(max_length=16, choices=SCOPE_CHOICES)
    organization = models.ForeignKey(Organization, on_delete=models.DO_NOTHING, db_constraint=False,
                                     null=True, blank=True, related_name='vault_lockdowns')
    target_user = models.ForeignKey(USER_MODEL, on_delete=models.DO_NOTHING, db_constraint=False,
                                    null=True, blank=True, related_name='vault_lockdowns_targeting')
    classification = models.CharField(max_length=32, blank=True)
    reason = models.TextField(blank=True)
    activated_by = models.ForeignKey(USER_MODEL, on_delete=models.DO_NOTHING, db_constraint=False,
                                     null=True, blank=True, related_name='+')
    activated_at = models.DateTimeField(default=timezone.now)
    activation_generation = models.BigIntegerField(default=0)
    recovered_at = models.DateTimeField(null=True, blank=True, db_index=True)
    recovered_by = models.ForeignKey(USER_MODEL, on_delete=models.DO_NOTHING, db_constraint=False,
                                     null=True, blank=True, related_name='+')
    recovery_method = models.CharField(max_length=16, choices=RECOVERY_CHOICES, blank=True)
    incident = models.ForeignKey(VaultSecurityIncident, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')

    class Meta:
        db_table = 'vault_lockdown'
        ordering = ['-activated_at', '-id']

    def __str__(self):
        state = 'active' if self.recovered_at is None else 'recovered'
        return f'lockdown {self.pk} {self.scope} ({state})'

    @property
    def is_active(self):
        return self.recovered_at is None


class VaultLockdownTarget(models.Model):
    """A credential covered by a `credentials`-scope lockdown."""
    lockdown = models.ForeignKey(VaultLockdown, on_delete=models.CASCADE, related_name='targets')
    password = models.ForeignKey('vault.Password', on_delete=models.DO_NOTHING, db_constraint=False,
                                 related_name='+')

    class Meta:
        db_table = 'vault_lockdown_target'
        constraints = [
            models.UniqueConstraint(fields=['lockdown', 'password'], name='vault_lockdown_target_uniq'),
        ]

    def __str__(self):
        return f'lockdown {self.lockdown_id} -> password {self.password_id}'


class VaultSuspension(models.Model):
    """A user's vault disclosures suspended (ARCHITECTURE.md section 6.3).

    `channels` lists the channels refused (empty list = every channel).
    Active while `lifted_at` is null and `expires_at` is null or in the
    future. Only open_for_threshold() opens one automatically, and only from
    the user's own suspendable counters, so nobody else's activity can
    suspend a user."""
    user = models.ForeignKey(USER_MODEL, on_delete=models.CASCADE, related_name='vault_suspensions')
    rule_key = models.CharField(max_length=64)
    channels = models.JSONField(default=list, blank=True)
    reason = models.TextField(blank=True)
    dedupe_key = models.CharField(max_length=191, unique=True)
    incident = models.ForeignKey(VaultSecurityIncident, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='suspensions')
    created_at = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    occurrences = models.PositiveIntegerField(default=1)
    expires_at = models.DateTimeField(null=True, blank=True)
    lifted_at = models.DateTimeField(null=True, blank=True)
    lifted_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        db_table = 'vault_suspension'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['user', 'lifted_at'], name='vault_susp_user_lifted'),
        ]

    def __str__(self):
        return f'suspension {self.pk} user {self.user_id} ({self.rule_key})'

    def is_active_at(self, now=None):
        now = now or timezone.now()
        return self.lifted_at is None and (self.expires_at is None or self.expires_at > now)

    @classmethod
    def open_for_threshold(cls, user, *, metric, threshold, window_seconds, rule_key, channels=(),
                           duration_seconds=900, reason='', incident=None, now=None, using=None):
        """Suspend `user` when THEIR OWN count of `metric` in the window
        reaches `threshold`. The count is read here from the user's own
        counter (vault.counters.suspendable_count, which refuses metrics that
        another person could drive, such as denied attempts), never passed
        in, so another user cannot cause the suspension.

        One suspension per (rule, user, window): concurrent evaluators race
        on the unique dedupe key; the loser bumps occurrences. Returns
        (suspension, created), or (None, False) below the threshold."""
        from datetime import timedelta

        from . import counters
        now = now or timezone.now()
        count = counters.suspendable_count(user, metric, window_seconds, now=now, using=using)
        if count < int(threshold):
            return None, False
        window_start = int(now.timestamp()) // int(window_seconds) * int(window_seconds)
        dedupe_key = f'{rule_key}:{user.pk}:{window_start}'
        manager = cls.objects.db_manager(using)
        expires = now + timedelta(seconds=int(duration_seconds)) if duration_seconds else None
        try:
            with transaction.atomic(using=manager.db):
                suspension = manager.create(
                    user=user, rule_key=rule_key, channels=sorted(set(channels)), reason=reason,
                    dedupe_key=dedupe_key, incident=incident, created_at=now, last_seen=now,
                    expires_at=expires)
            return suspension, True
        except IntegrityError:
            manager.filter(dedupe_key=dedupe_key).update(occurrences=F('occurrences') + 1, last_seen=now)
            return manager.get(dedupe_key=dedupe_key), False


class VaultAccessCounter(models.Model):
    """Per-actor, per-metric, per-minute counts (ARCHITECTURE.md 6.2).

    The key is either a signed-in actor (actor_id, source='') or, for
    attempts not tied to one, a source address (actor_id=0, source=ip).
    Rows are never shared between actors, so there is no global hot row;
    vault.counters increments with `UPDATE ... count = count + n`."""
    actor_id = models.BigIntegerField(default=0)
    source = models.CharField(max_length=64, default='', blank=True)
    metric = models.CharField(max_length=48)
    bucket = models.BigIntegerField(help_text='Minutes since the Unix epoch (UTC).')
    count = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'vault_access_counter'
        constraints = [
            models.UniqueConstraint(fields=['actor_id', 'source', 'metric', 'bucket'],
                                    name='vault_counter_key_uniq'),
        ]
        indexes = [
            models.Index(fields=['bucket'], name='vault_counter_bucket'),
        ]

    def __str__(self):
        who = f'user {self.actor_id}' if not self.source else self.source
        return f'{who} {self.metric}@{self.bucket}={self.count}'


class VaultCustomerTouch(models.Model):
    """One row per (actor, customer, minute) an actor disclosed something
    from; COUNT(DISTINCT organization_id) over a window = customer spread."""
    actor_id = models.BigIntegerField()
    organization_id = models.BigIntegerField()
    bucket = models.BigIntegerField(help_text='Minutes since the Unix epoch (UTC).')

    class Meta:
        db_table = 'vault_customer_touch'
        constraints = [
            models.UniqueConstraint(fields=['actor_id', 'organization_id', 'bucket'],
                                    name='vault_touch_key_uniq'),
        ]
        indexes = [
            models.Index(fields=['actor_id', 'bucket'], name='vault_touch_actor_bucket'),
        ]

    def __str__(self):
        return f'user {self.actor_id} customer {self.organization_id}@{self.bucket}'


class VaultStepUpClaim(models.Model):
    """A spent single-use step-up stamp (security audit 2026-12-15, item 5).

    Under an "each disclosure" policy a disclosure claims the step-up's
    single-use id. The id lives in the session, and two concurrent requests
    of one session both read it before either saves the session, so the
    session alone cannot make the claim single-use. The claim is therefore an
    INSERT on a unique key (SHA-256 of the id): of N concurrent disclosures
    exactly one inserts the row; the others get an IntegrityError and are
    refused. The row rolls back with the disclosure's transaction (a refused
    or failed disclosure does not burn the stamp). Holds no secret: the id is
    a random nonce, stored hashed."""
    stamp_hash = models.CharField(max_length=64, unique=True)
    user_id = models.BigIntegerField()
    claimed_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = 'vault_stepup_claim'

    def __str__(self):
        return f'step-up claim by user {self.user_id} at {self.claimed_at:%Y-%m-%d %H:%M:%S}'


class VaultSecuritySettings(models.Model):
    """Install-wide vault security settings (one row, pk=1). Every field
    defaults to the existing behaviour (nothing enforced, nothing sent)."""
    SEVERITY_CHOICES = VaultSecurityIncident.SEVERITY_CHOICES

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    notify_email = models.BooleanField(
        default=True, help_text='E-mail security administrators about new high and critical incidents.')
    ticket_queue = models.ForeignKey('psa.Queue', on_delete=models.SET_NULL, null=True, blank=True,
                                     db_constraint=False, related_name='+',
                                     help_text='Open an internal ticket in this queue for new incidents '
                                               '(none = no tickets).')
    ticket_min_severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='high')
    # 151.7 (ARCHITECTURE §4.2): an install with one administrator cannot meet
    # two-person approval. Explicit only, never switched on automatically.
    single_admin_mode = models.BooleanField(
        default=False,
        help_text='One administrator: Critical credentials fall back from two-person approval to one '
                  'approval with a mandatory reason and administrator notification.')
    # 151.14 (ARCHITECTURE §7.4): user and selected-credential lockdowns may
    # also be lifted on the web by a second vault security administrator.
    # Off by default: every lockdown is console-only until switched on.
    ui_recovery_narrow = models.BooleanField(
        default=False,
        help_text='Let a vault security administrator other than the one who activated it lift a one-user or '
                  'selected-credentials lockdown on the web (identity confirmation and typed confirmation). '
                  'Whole-install, customer, classification and channel lockdowns stay console-only.')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')

    class Meta:
        db_table = 'vault_security_settings'
        verbose_name = 'Vault security settings'
        verbose_name_plural = 'Vault security settings'

    def __str__(self):
        return 'Vault security settings'

    @classmethod
    def get_solo(cls, using=None):
        """The row, created with defaults on first use (race-safe)."""
        manager = cls.objects.db_manager(using)
        row = manager.filter(pk=1).first()
        if row is not None:
            return row
        try:
            with transaction.atomic(using=manager.db):
                return manager.create(pk=1)
        except IntegrityError:
            return manager.get(pk=1)


# --- every change reaches every worker ----------------------------------------------

def _bump_on_change(sender, using=None, **kwargs):
    from .generation import bump_policy_generation
    bump_policy_generation(using=using)


for _model in (VaultLockdown, VaultLockdownTarget, VaultSuspension, VaultSecuritySettings):
    post_save.connect(_bump_on_change, sender=_model, dispatch_uid=f'vault_policy_gen_save_{_model.__name__}')
    post_delete.connect(_bump_on_change, sender=_model, dispatch_uid=f'vault_policy_gen_del_{_model.__name__}')
