"""
Native PSA / Service Desk models.

This is the OWN ticketing system, distinct from `integrations.PSATicket`
which mirrors data from third-party PSAs (Halo/Autotask/ConnectWise/etc.).

Foreign keys reference existing models discovered in INTEGRATION_MAP.md:
  - core.Organization        (tenant)
  - assets.Contact           (requester)
  - assets.Asset             (related asset)
  - vault.Password           (related credential — staff-only)
  - docs.Document            (linked doc / KB article)
  - scheduling.ScheduledTask (linked calendar event)
"""
from calendar import monthrange
from datetime import date, datetime, time, timedelta

from django.conf import settings as django_settings
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from vault.secret_fields import EncryptedTextField, SealedTextField
from core.deletion import CASCADE_CHECKED


# ---------------------------------------------------------------------------
# Per-client opt-in (Phase 1 — full feature flag bedrock)
# ---------------------------------------------------------------------------

class ClientPSASettings(models.Model):
    """
    Per-org PSA configuration: the native PSA opt-out (`enabled`) and the
    customer portal switch (`portal_enabled`, off by default).
    """
    organization = models.OneToOneField(
        'core.Organization',
        on_delete=models.CASCADE,
        related_name='psa_settings',
    )

    enabled = models.BooleanField(
        default=True,
        help_text='Enable PSA for this client. Inherits the global PSA flag — '
                  'use this to opt a specific client OUT.',
    )

    # The customer portal is off until switched on for this customer.
    # (Five other per-customer switches — anonymous form, email-to-ticket,
    # SMS, desktop alerts, external ingest — were saved but never read and
    # were removed in psa 0083: email-to-ticket follows each mailbox, SMS
    # follows Settings -> SMS and each technician, and there is no anonymous
    # form, desktop channel or ingest gate.)
    portal_enabled = models.BooleanField(default=False, help_text='Allow this client to use the customer portal')

    # Customer follow-up and confirm-or-close (roadmap 52.24): per-customer
    # override of the install-wide policy (FollowUpPolicy).
    FOLLOWUP_INHERIT, FOLLOWUP_ON, FOLLOWUP_OFF = 'inherit', 'on', 'off'
    FOLLOWUP_CHOICES = [
        (FOLLOWUP_INHERIT, 'Follow the install-wide setting'),
        (FOLLOWUP_ON, 'Always follow up and close'),
        (FOLLOWUP_OFF, 'Never follow up or close'),
    ]
    followup_override = models.CharField(
        max_length=8, choices=FOLLOWUP_CHOICES, default=FOLLOWUP_INHERIT)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_client_settings'
        verbose_name = 'Client PSA Settings'
        verbose_name_plural = 'Client PSA Settings'

    def __str__(self):
        return f'PSA settings for {self.organization} (enabled={self.enabled})'


class CustomerTechnicianPreference(models.Model):
    """A customer's preferred or avoided technician (roadmap 114.9).

    Advisory only: the dispatch board's suggested technicians rank a
    preferred technician higher and an avoided one lower, with the reason
    shown. Nothing is assigned or refused because of it.
    """
    KIND_PREFERRED, KIND_AVOID = 'preferred', 'avoid'
    KIND_CHOICES = [(KIND_PREFERRED, 'Preferred'), (KIND_AVOID, 'Avoid')]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='technician_preferences')
    technician = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                   related_name='customer_preferences')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_customer_technician_preferences'
        constraints = [models.UniqueConstraint(fields=['organization', 'technician'],
                                               name='psa_cust_tech_pref_unique')]

    def __str__(self):
        return f'{self.organization}: {self.get_kind_display()} {self.technician}'


class FollowUpPolicy(models.Model):
    """Install-wide customer follow-up and confirm-or-close policy (52.24).

    Single row (pk=1). Off by default so an upgrade never starts emailing
    customers on its own. Day counts run from the moment the ticket entered
    its waiting-on-customer status (or the customer's last reply, if later).
    """
    DEFAULT_FOLLOWUP = (
        'Hello,\n\nWe are still waiting to hear back from you about ticket '
        '{ticket_number} ({subject}). Please reply to this message when you '
        'have a moment so we can keep working on it.\n\nIf we do not hear '
        'from you, the ticket will be closed automatically after {close_days} '
        'days without a reply. You can reply at any time to reopen it.')
    DEFAULT_CLOSURE = (
        'Hello,\n\nWe have not heard back about ticket {ticket_number} '
        '({subject}) for {days} days, so we have closed it. If you still need '
        'help, just reply to this message and it will be reopened.')

    enabled = models.BooleanField(default=False)
    business_days = models.BooleanField(
        default=False, help_text='Count weekdays only (Saturday and Sunday are skipped).')
    first_after_days = models.PositiveSmallIntegerField(
        default=3, help_text='Send the first follow-up after this many days waiting on the customer.')
    second_after_days = models.PositiveSmallIntegerField(
        default=2, help_text='Send a second reminder this many days after the first. 0 = no second reminder.')
    close_after_days = models.PositiveSmallIntegerField(
        default=7, help_text='Close after this many days in total without a reply. 0 = never close.')
    followup_message = models.TextField(blank=True, default=DEFAULT_FOLLOWUP)
    closure_message = models.TextField(blank=True, default=DEFAULT_CLOSURE)
    closing_status = models.ForeignKey(
        'psa.TicketStatus', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', help_text='Status used to close. Blank = the Closed status.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_followup_policy'

    def __str__(self):
        return 'Customer follow-up policy'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Reference / lookup models (seeded by `psa_seed_defaults`)
# ---------------------------------------------------------------------------

class Queue(models.Model):
    """Routing queue (e.g. Helpdesk, Escalations, Projects, Security)."""
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_queues'
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class TicketStatus(models.Model):
    """
    Ticket workflow status (New, Assigned, In Progress, Waiting on Client,
    etc.). `is_terminal` marks closed/cancelled states for SLA logic.
    """
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True)
    is_terminal = models.BooleanField(default=False, help_text='True for resolved/closed/cancelled-style states')
    pauses_sla = models.BooleanField(default=False, help_text='True if SLA clock pauses while in this state')
    # Phase 20 v9 (v3.17.277): operational sign-off gate. Tickets can't
    # move INTO a status with `requires_signoff=True` unless the ticket
    # has `signed_off_at` populated.
    requires_signoff = models.BooleanField(
        default=False,
        help_text='Block transitions into this status unless the ticket '
                  'has been signed off (signed_off_at populated).',
    )
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_statuses'
        ordering = ['sort_order', 'name']
        verbose_name_plural = 'Ticket statuses'

    def __str__(self):
        return self.name


class TicketPriority(models.Model):
    """P1..P5 priorities, plus default SLA targets in minutes."""
    code = models.CharField(max_length=10, unique=True, help_text="Short code, e.g. 'P1'")
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    response_target_minutes = models.PositiveIntegerField(default=240, help_text='Default response SLA target')
    resolution_target_minutes = models.PositiveIntegerField(default=4320, help_text='Default resolution SLA target')
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_priorities'
        ordering = ['sort_order', 'code']
        verbose_name_plural = 'Ticket priorities'

    def __str__(self):
        return f'{self.code} {self.name}'


class TicketType(models.Model):
    """Incident, Service Request, Change, Problem, Project Task, etc."""
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_types'
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# Ticket
# ---------------------------------------------------------------------------

SOURCE_CHOICES = [
    ('manual', 'Manual'),
    ('portal', 'Client Portal'),
    ('email', 'Email'),
    ('sms', 'SMS'),
    ('rmm', 'RMM'),
    ('api', 'API'),
    ('monitoring', 'Monitoring'),
    ('anonymous', 'Anonymous Form'),
    ('calendar', 'Calendar'),
    ('recurring', 'Recurring Schedule'),
    ('readiness', 'Documentation Readiness'),
]

VISIBILITY_CHOICES = [
    ('staff', 'Staff Only'),
    ('client', 'Visible to Client'),
]

IMPACT_CHOICES = [
    ('low', 'Low'),
    ('medium', 'Medium'),
    ('high', 'High'),
    ('critical', 'Critical'),
]

URGENCY_CHOICES = IMPACT_CHOICES  # same scale


class Ticket(models.Model):
    """
    The core PSA ticket. Field set mirrors the user spec.

    `ticket_number` is auto-generated as PSA-YYYY-NNNNNN per year on first save.
    """
    ticket_number = models.CharField(max_length=32, unique=True, db_index=True, blank=True)

    # Tenant + actors
    organization = models.ForeignKey(
        'core.Organization',
        on_delete=models.CASCADE,
        related_name='native_psa_tickets',
    )
    contact = models.ForeignKey(
        'assets.Contact',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='native_psa_tickets',
        help_text='Customer-side contact who requested',
    )
    requester_name = models.CharField(max_length=200, blank=True, help_text='Free-text requester (e.g. anonymous portal)')
    requester_email = models.EmailField(blank=True)
    # v3.17.654: people copied on emailed replies (customer-side colleagues,
    # a vendor). Filled from the Cc of the opening email, edited on the ticket.
    cc_emails = models.JSONField(default=list, blank=True,
                                 help_text='Addresses copied on emailed replies')

    # Content
    subject = models.CharField(max_length=300)
    description = models.TextField(blank=True)

    # Workflow
    status = models.ForeignKey(TicketStatus, on_delete=models.PROTECT, related_name='tickets')
    priority = models.ForeignKey(TicketPriority, on_delete=models.PROTECT, related_name='tickets')
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name='tickets')
    queue = models.ForeignKey(Queue, on_delete=models.PROTECT, related_name='tickets')

    assigned_to = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='psa_assigned_tickets',
    )
    assigned_team = models.CharField(max_length=100, blank=True)

    # Source / visibility
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='manual')
    visibility = models.CharField(max_length=20, choices=VISIBILITY_CHOICES, default='staff')
    client_can_view = models.BooleanField(default=False)

    # Linked context (Phase 1 wires the FKs; deeper integration in later phases)
    related_asset = models.ForeignKey(
        'assets.Asset',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='native_psa_tickets',
    )
    related_documentation = models.ForeignKey(
        'docs.Document',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='native_psa_doc_tickets',
    )
    related_kb_article = models.ForeignKey(
        'docs.Document',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='native_psa_kb_tickets',
        help_text='KB article (docs.Document with is_global=True)',
    )
    related_calendar_event = models.ForeignKey(
        'scheduling.ScheduledTask',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='native_psa_tickets',
    )
    parent_ticket = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='child_tickets',
    )
    duplicate_of = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='duplicates',
    )
    project = models.ForeignKey(
        'Project', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='tickets',
        help_text='Group this ticket under a PSA project',
    )
    recurring_schedule = models.ForeignKey(
        'RecurringTicketSchedule', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='generated_tickets',
        help_text='Set when the ticket was created by a recurring schedule',
    )
    # Phase 60.6 — the customer's site (locations.Location) the ticket is
    # about. Optional; filled at intake when it can be worked out (see
    # psa/ticket_site.py) and editable on the ticket. Routing rules can match
    # on it and dispatch measures travel to it; neither changes it.
    site = models.ForeignKey(
        'locations.Location', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_tickets',
        help_text="The customer's site this ticket is about",
    )
    site_source = models.CharField(
        max_length=20, blank=True, default='',
        help_text='How the site was set: manual, asset, contact, requester or only_site',
    )

    # Severity scoring
    # Phase 40.4 (v3.17.542) — status-page incidents. The flag marks a ticket
    # as one an operator intends to publish; it does not publish anything on
    # its own. Nothing reaches a public page until a StatusPageIncident is
    # created against it with a public title, because a ticket subject is
    # written for the queue, not for the customer's customers.
    is_status_page = models.BooleanField(
        default=False, db_index=True,
        help_text='Flag this ticket as a publishable incident. Publishing it '
                  'is a separate, deliberate step on a status page.')

    impact = models.CharField(max_length=20, choices=IMPACT_CHOICES, default='medium')
    urgency = models.CharField(max_length=20, choices=URGENCY_CHOICES, default='medium')
    tags = models.JSONField(default=list, blank=True, help_text='List of free-form string tags')
    custom_fields = models.JSONField(default=dict, blank=True)

    # SLA tracking
    first_response_due_at = models.DateTimeField(null=True, blank=True)
    resolution_due_at = models.DateTimeField(null=True, blank=True)
    first_response_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    # Phase 20 v9 (v3.17.277): operational sign-off — required before
    # the ticket can transition INTO any TicketStatus.requires_signoff=True.
    signed_off_at = models.DateTimeField(null=True, blank=True)
    signed_off_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='signed_off_tickets',
    )
    signoff_note = models.TextField(blank=True)
    last_client_response_at = models.DateTimeField(null=True, blank=True)
    last_tech_response_at = models.DateTimeField(null=True, blank=True)
    # Deprecated (v3.17.563). Declared long ago and never written by any code.
    # Left in place rather than dropped: removing a column is not something a
    # cleanup pass should do to a customer's database. `sla_paused_at` and
    # `sla_paused_minutes` below are what actually track pause time.
    sla_paused_until = models.DateTimeField(null=True, blank=True)

    # v3.17.563 — real pause accounting. `sla_paused_at` is stamped when the
    # ticket enters a status with pauses_sla and cleared when it leaves;
    # `sla_paused_minutes` accumulates every completed pause. Due dates are
    # pushed out by the pause duration on resume, so time spent waiting on a
    # client or vendor is not charged against the technician's SLA.
    sla_paused_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the current SLA pause began. Null when running.')
    sla_paused_minutes = models.PositiveIntegerField(
        default=0,
        help_text='Total minutes this ticket has spent in a paused status.')

    # Persisted breach state. These are what the SLA breach report and the
    # breach KPI read. Before v3.17.563 nothing ever set them, so both
    # reported zero regardless of what had happened; psa.sla computed the
    # truth live for the ticket badge and the two disagreed. Kept fresh by
    # `psa.sla.refresh_breach_flags`, called on save and from the SLA tick.
    sla_breached_response = models.BooleanField(default=False)
    sla_breached_resolution = models.BooleanField(default=False)

    # Roadmap 93.2: the working-hours calendar the SLA deadlines were computed
    # on, and where it came from (contract coverage, contract, customer,
    # install default). Null = around the clock, which is also what every
    # ticket created before calendars existed keeps. ``sla_pause_log`` holds
    # each completed pause [start, end] (ISO) so pause credit can be counted
    # in working time on whichever calendar applies after a priority change.
    sla_calendar = models.ForeignKey(
        'psa.SLACalendar', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='tickets')
    sla_calendar_source = models.CharField(max_length=200, blank=True)
    sla_pause_log = models.JSONField(default=list, blank=True)

    # Customer follow-up cycle (roadmap 52.24). ``followup_wait_since`` is the
    # start of the waiting period the stamps below belong to; a new waiting
    # period resets them, so each stage happens once per period.
    followup_paused = models.BooleanField(default=False)
    followup_wait_since = models.DateTimeField(null=True, blank=True)
    followup_first_at = models.DateTimeField(null=True, blank=True)
    followup_second_at = models.DateTimeField(null=True, blank=True)

    # Vendor handoff
    waiting_on_vendor = models.BooleanField(default=False)
    vendor_ticket_number = models.CharField(max_length=100, blank=True)
    vendor_contact = models.CharField(max_length=200, blank=True)
    # Roadmap 91.6: when to chase the vendor next. Workflow rules on the
    # "Vendor follow-up due" trigger run once for each value once it passes.
    vendor_follow_up_at = models.DateTimeField(null=True, blank=True)

    # Phase 10.1: cache of the most recent inbound email Message-ID, used by
    # outbound replies (Phase 10.4) to set the In-Reply-To header so the
    # client's mail client threads the conversation correctly. Updated by
    # the email poller on every inbound match/create.
    # v3.17.468 — was 998, reduced to 255 to keep the InnoDB key under
    # 3072 bytes on MySQL utf8mb4 (see migration 0027).
    last_inbound_message_id = models.CharField(max_length=255, blank=True)

    # Phase 12 v6 (v3.17.236) — customer escalation workflow.
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='escalated_tickets',
    )
    escalation_reason = models.CharField(max_length=500, blank=True)

    # Phase 101.7: where the ticket stands for billing. "Send to Billing"
    # sets `ready`; closing a ticket with unbilled work (or Send to Billing
    # with something still to sort out) sets `review`. Neither creates an
    # invoice: "Invoice this ticket" stays the only way a ticket invoice is
    # made, and it sets `invoiced` once nothing is left to bill.
    BILLING_STATUS_CHOICES = [
        ('', 'Not sent to billing'),
        ('ready', 'Sent to billing'),
        ('review', 'Needs billing review'),
        ('invoiced', 'Invoiced'),
    ]
    billing_status = models.CharField(max_length=20, choices=BILLING_STATUS_CHOICES, blank=True, default='',
                                      db_index=True)
    billing_status_note = models.CharField(max_length=500, blank=True, default='')
    billing_status_at = models.DateTimeField(null=True, blank=True)
    billing_status_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')

    # Closure
    CLOSURE_CATEGORIES = [
        ('fixed', 'Fixed'),
        ('workaround', 'Workaround Provided'),
        ('duplicate', 'Duplicate'),
        ('cant_reproduce', "Can't Reproduce"),
        ('no_action', 'No Action Required'),
        ('cancelled', 'Cancelled by Requester'),
        ('other', 'Other'),
    ]
    closure_category = models.CharField(max_length=30, choices=CLOSURE_CATEGORIES, blank=True)
    resolution_summary = models.TextField(blank=True, help_text='Required when closing — what was the fix?')

    # Audit columns
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='psa_tickets_created',
    )
    updated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='psa_tickets_updated',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_native_tickets'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', '-created_at']),
            models.Index(fields=['status', '-created_at']),
            models.Index(fields=['assigned_to', '-created_at']),
            models.Index(fields=['priority', '-created_at']),
            models.Index(fields=['ticket_number']),
            # 153.14, from measured plans (docs/optimization/DATABASE.md):
            # newest-first pages without a customer filter (ticket list,
            # wallboard ticker) sorted every ticket in a temporary b-tree, and
            # "closed today" (wallboard) scanned every ticket.
            models.Index(fields=['created_at'], name='psa_ticket_created_at_idx'),
            # Partial (psa 0119): SQLite chose a full closed_at index for every
            # "closed_at IS NULL" (a customer's open tickets) over the customer
            # index, ~10x slower; ranges still use this one. MariaDB has no
            # partial indexes: Django creates none there (check W037 at migrate),
            # as before 0118.
            models.Index(fields=['closed_at'], name='psa_ticket_closed_at_idx',
                         condition=models.Q(closed_at__isnull=False)),
            # psa 0120 (153.13): open tickets per technician (dispatch board,
            # ranking) from the index alone; with assigned_to_id alone every
            # ticket a technician ever had was read (4.2 s at 1,000,000).
            models.Index(fields=['assigned_to', 'status', 'closed_at'], name='psa_ticket_assignee_open_idx'),
            # psa 0121 (153.13, OPT-012): "most recently updated" lists stop
            # after a few rows instead of sorting every open ticket (mobile
            # dashboard 5.8 s at 1,000,000), and open-ticket counts per
            # customer read only the index (~455 -> 13-30 ms).
            models.Index(fields=['updated_at'], name='psa_ticket_updated_at_idx'),
            models.Index(fields=['organization', 'status'], name='psa_ticket_org_status_idx'),
        ]

    def __str__(self):
        return f'{self.ticket_number or "PSA-?"} {self.subject}'

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self.ticket_number:
            self.ticket_number = self._generate_ticket_number()
        if self.pk is None:
            try:
                from psa.ticket_site import fill_on_create
                fill_on_create(self)
            except Exception:  # noqa: BLE001 — a site lookup never blocks intake
                import logging
                logging.getLogger('psa.ticket_site').exception('site inference failed')
            self._fill_sla_due_dates_on_create()
        super().save(*args, **kwargs)

    def _fill_sla_due_dates_on_create(self):
        """Roadmap 93.3: every new ticket gets its SLA due dates, whichever
        path creates it (staff form, portal, e-mail, recurring schedule, mobile
        API, service request, alert integrations, workflows ...).

        Runs once, before the INSERT, so the dates are in the row from the
        start: no second write, and the post_save handlers (breach flags,
        pause accounting, ticket_created workflows) already see them. A caller
        that set either due date itself has taken control and is left alone.
        Anchored at the moment of the insert, which `created_at`
        (auto_now_add) records a few microseconds later. Never blocks intake.
        """
        if (not self.priority_id or self.first_response_due_at is not None
                or self.resolution_due_at is not None):
            return
        try:
            from psa.sla import apply_due_dates
            apply_due_dates(self, save=False)
        except Exception:  # noqa: BLE001 — an SLA lookup never blocks intake
            import logging
            logging.getLogger('psa.sla').exception('SLA due dates on create failed')

    @property
    def has_outstanding_checklist(self):
        """Phase 21 v8 (v3.17.312): True when this ticket has any
        incomplete required checklist items. Phase 115.8: only steps that
        apply count — a step on a branch that was not taken is not
        applicable, and one waiting for its branch decision does not block
        (TicketChecklistItem.outstanding_q)."""
        return self.checklist_items.filter(TicketChecklistItem.outstanding_q()).exists()

    def sign_off(self, *, by_user, note: str = ''):
        """Phase 20 v9 (v3.17.277): record an operational sign-off.
        Stamps `signed_off_at` + `signed_off_by` so the ticket is
        eligible for transitions into `requires_signoff` statuses."""
        from django.utils import timezone as _tz
        if self.signed_off_at:
            return False  # already signed off
        self.signed_off_at = _tz.now()
        self.signed_off_by = by_user
        self.signoff_note = (note or '')[:5000]
        self.save(update_fields=['signed_off_at', 'signed_off_by',
                                  'signoff_note', 'updated_at'])
        return True

    def uninvoiced_billing_lines(self, contract=None, *, include_before_cutoff=False):
        """What a ticket invoice should bill right now, as line-item dicts.

        Returns `(lines, info)`. Phase 101.4: prepaid usage and overage come
        from the prepaid-hour ledger (approved time), chargeable time is
        priced from the rate cards and billing rules, and time worked before
        the upgrade cutoff is billed the old way unless
        `include_before_cutoff`. See psa.billing.invoicing for the rules.
        `contract` is accepted for compatibility and ignored: each entry
        follows its own agreement. Entries and expenses already on a live
        invoice are left out (InvoiceLineItem.billed_source_ids).
        """
        from psa.billing.invoicing import ticket_billing_lines
        return ticket_billing_lines(self, include_before_cutoff=include_before_cutoff)

    @staticmethod
    def _generate_ticket_number():
        """
        Format: PSA-YYYY-NNNNNN, monotonically incrementing per year.
        We compute the next sequence atomically via a count on the
        current year's tickets — adequate for Phase 1 throughput. Higher-
        volume installs can swap in a dedicated counter table later.
        """
        year = timezone.localdate().year
        prefix = f'PSA-{year}-'
        # Find the highest existing number for this year
        last = (
            Ticket.objects
            .filter(ticket_number__startswith=prefix)
            .order_by('-ticket_number')
            .values_list('ticket_number', flat=True)
            .first()
        )
        if last:
            try:
                seq = int(last.rsplit('-', 1)[1]) + 1
            except (ValueError, IndexError):
                seq = 1
        else:
            seq = 1
        return f'{prefix}{seq:06d}'


# ---------------------------------------------------------------------------
# Ticket comments / notes / attachments
# ---------------------------------------------------------------------------

class RequesterDefaultSite(models.Model):
    """Phase 60.6 — the site a requester usually raises tickets from, at one
    customer. Either a contact or a portal user, never both. Read at intake
    (psa/ticket_site.py) and written when a technician sets a ticket's site
    and ticks "remember for this requester". Staff-only."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='psa_requester_sites')
    location = models.ForeignKey('locations.Location', on_delete=models.CASCADE,
                                 related_name='psa_requester_defaults')
    contact = models.ForeignKey('assets.Contact', on_delete=CASCADE_CHECKED, null=True, blank=True,
                                related_name='psa_default_sites')
    user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=CASCADE_CHECKED,
                             null=True, blank=True, related_name='psa_default_sites')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_requester_default_sites'
        constraints = [
            models.UniqueConstraint(fields=['organization', 'contact'], condition=models.Q(contact__isnull=False),
                                    name='uniq_psa_default_site_contact'),
            models.UniqueConstraint(fields=['organization', 'user'], condition=models.Q(user__isnull=False),
                                    name='uniq_psa_default_site_user'),
            models.CheckConstraint(
                condition=(models.Q(contact__isnull=False, user__isnull=True)
                           | models.Q(contact__isnull=True, user__isnull=False)),
                name='psa_default_site_contact_xor_user'),
        ]

    def __str__(self):
        who = self.contact or self.user
        return f'{who} @ {self.location}'


class TicketComment(models.Model):
    """
    A reply, internal note, or system event on a ticket.

    `is_internal=True` means staff-only — MUST be filtered out of any
    client-facing surface (portal, customer reply emails). Phase 3 (portal)
    will enforce this at the queryset layer; Phase 1 simply records it.
    """
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='psa_comments',
    )
    body = models.TextField()
    is_internal = models.BooleanField(default=False, help_text='Internal-only — never shown to the client')
    is_system = models.BooleanField(default=False, help_text='Auto-generated event (status change, etc.)')
    # Phase 12 v7 (v3.17.237): threaded conversations. Replying to a
    # specific comment sets parent_comment so the portal can render an
    # indented thread.
    parent_comment = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='replies',
    )

    # Used when the comment came from an external source (email, portal,
    # anonymous form) and there's no User to attribute. Free-text by design.
    author_name = models.CharField(max_length=200, blank=True)
    author_email = models.EmailField(blank=True)
    source = models.CharField(max_length=20, default='manual',
        help_text='manual | email | portal | api | voice | workflow')

    # Phase 21 v10 (v3.17.315): voice-to-ticket — when a tech dictates
    # via the PWA Web Speech API, the transcript lands as a comment
    # with `source='voice'` and the original audio confidence /
    # language tag in `voice_meta`.
    voice_meta = models.JSONField(
        default=dict, blank=True,
        help_text='When source=voice: {confidence, language, duration_s}',
    )

    # v3.17.654: who an emailed reply was copied to, and the encrypted
    # one-time message sent with it. The secret itself lives only in the
    # SecureNote (sealed); the link token is never stored.
    cc_emails = models.JSONField(default=list, blank=True)
    secure_note = models.ForeignKey('core.SecureNote', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='ticket_comments')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_comments'
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['ticket', 'created_at']),
            models.Index(fields=['ticket', 'is_internal']),
        ]

    def __str__(self):
        kind = 'internal note' if self.is_internal else 'reply'
        return f'{kind} on {self.ticket_id} by {self.author_id}'


def ticket_attachment_upload_to(instance, filename):
    """Tenant-scoped upload path so storage maps to the org boundary."""
    org_id = instance.ticket.organization_id if instance.ticket_id else 'orphan'
    return f'psa/{org_id}/tickets/{instance.ticket_id}/{filename}'


class TicketAttachment(models.Model):
    """
    File attached to a ticket. `is_internal` mirrors TicketComment so internal
    artifacts stay staff-only.
    """
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='attachments')
    comment = models.ForeignKey(
        TicketComment, on_delete=models.CASCADE, null=True, blank=True,
        related_name='attachments',
        help_text='Optional — link this attachment to a specific comment',
    )
    uploaded_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='psa_attachments',
    )
    file = models.FileField(upload_to=ticket_attachment_upload_to)
    filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveBigIntegerField(default=0)
    is_internal = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)  # when the server received it (uploaded at)
    # 21.1 offline field evidence (psa/offline_sync.py ticket_offline_attach):
    # when the photo or file was captured on the device (within the offline
    # window, else null), the device's idempotency key (a replay of the same
    # key by the same user never creates a second attachment: the
    # FieldSyncReceipt (user, client_id) unique row is claimed first) and an optional
    # note typed with it.
    captured_at = models.DateTimeField(null=True, blank=True)
    client_id = models.CharField(max_length=64, blank=True, default='')
    note = models.CharField(max_length=500, blank=True, default='')

    class Meta:
        db_table = 'psa_ticket_attachments'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['ticket', '-created_at']),
        ]

    def __str__(self):
        return self.filename or f'attachment {self.pk}'


# ---------------------------------------------------------------------------
# Phase 2b — watchers + canned replies
# ---------------------------------------------------------------------------

class TicketWatcher(models.Model):
    """
    A user who has subscribed to receive email notifications about activity
    on a specific ticket. Watching is per-user, per-ticket, idempotent.
    """
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='watchers')
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='psa_watching',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_watchers'
        unique_together = [('ticket', 'user')]
        indexes = [
            models.Index(fields=['ticket']),
            models.Index(fields=['user']),
        ]

    def __str__(self):
        return f'{self.user_id} watches {self.ticket_id}'


class CannedReply(models.Model):
    """
    Reusable comment template. Variable substitution at insert time:
      {{ticket.number}}, {{ticket.subject}}, {{ticket.client}},
      {{user.first_name}}, {{user.last_name}}, {{user.username}}

    `organization=None` means global (visible on every client's tickets).
    `organization=<Org>` scopes the reply to that client only.
    """
    name = models.CharField(max_length=120, help_text='Short label shown in the dropdown')
    body = models.TextField(help_text='Use {{ticket.number}}, {{ticket.subject}}, {{ticket.client}}, {{user.first_name}}, {{user.last_name}}, {{user.username}}')
    organization = models.ForeignKey(
        'core.Organization',
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name='psa_canned_replies',
        help_text='Leave blank for a global reply (every client).',
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='psa_canned_replies',
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_canned_replies'
        ordering = ['sort_order', 'name']
        indexes = [
            models.Index(fields=['organization', 'is_active']),
        ]

    def __str__(self):
        scope = self.organization.name if self.organization_id else 'global'
        return f'{self.name} ({scope})'

    def render(self, ticket=None, user=None):
        """
        Substitute {{ticket.*}} and {{user.*}} placeholders in `body`.
        Unknown placeholders are left as-is. No HTML escaping — the result
        lands in a <textarea> the staff member can edit before posting.
        """
        out = self.body
        if ticket is not None:
            out = out.replace('{{ticket.number}}', ticket.ticket_number or '')
            out = out.replace('{{ticket.subject}}', ticket.subject or '')
            out = out.replace('{{ticket.client}}', ticket.organization.name if ticket.organization_id else '')
        if user is not None:
            out = out.replace('{{user.first_name}}', user.first_name or '')
            out = out.replace('{{user.last_name}}', user.last_name or '')
            out = out.replace('{{user.username}}', user.username or '')
        return out


# ---------------------------------------------------------------------------
# Phase 2c — time tracking + service catalog + hygiene
# ---------------------------------------------------------------------------

class TicketSecureReply(models.Model):
    """Phase 12: the requester's half of a secure message thread.

    Staff send sealed one-time messages with a reply (`TicketComment.secure_note`,
    v3.17.654). The requester answers from that message's page (a signed,
    short-lived reply token handed out only when the message is opened) or
    from the customer portal. The text is sealed at rest, never put in an
    e-mail or notification, shown to staff only behind a logged Reveal, and
    erased when `expires_at` passes (`manage.py psa_purge_secure_replies`).
    """
    VIA_LINK = 'link'
    VIA_PORTAL = 'portal'
    VIA_CHOICES = [(VIA_LINK, 'Secure message link'), (VIA_PORTAL, 'Customer portal')]

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='secure_replies')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='psa_secure_replies')
    in_reply_to = models.ForeignKey('core.SecureNote', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='ticket_replies',
                                    help_text='The secure message this answers, when sent from its link.')
    body = SealedTextField(blank=True)
    author = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                               null=True, blank=True, related_name='+')
    author_email = models.EmailField(blank=True)
    via = models.CharField(max_length=10, choices=VIA_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(help_text='The text is erased after this.')
    first_viewed_at = models.DateTimeField(null=True, blank=True)
    first_viewed_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                        null=True, blank=True, related_name='+')
    view_count = models.PositiveIntegerField(default=0)
    purged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_ticket_secure_replies'
        ordering = ['created_at', 'pk']
        indexes = [models.Index(fields=['ticket', 'created_at']),
                   models.Index(fields=['expires_at'])]

    def __str__(self):
        return f'secure reply {self.pk} on {self.ticket_id}'

    def set_body(self, text):
        self.body = self._meta.get_field('body').seal(text) if text else ''

    def get_body(self):
        if not self.body:
            return ''
        return self._meta.get_field('body').unseal_text(self.body)

    @property
    def is_expired(self):
        return self.expires_at is not None and timezone.now() >= self.expires_at

    @property
    def state(self):
        if self.purged_at or not self.body:
            return 'erased'
        if self.is_expired:
            return 'expired'
        return 'read' if self.view_count else 'unread'


class TicketTimeEntry(models.Model):
    """
    Time logged against a ticket. Supports running-timer entries
    (started_at set, ended_at null) and finalised manual entries.
    Approval flow added in Phase 25 (v3.17.242) via the
    `TimesheetSubmission` join below.
    """
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='time_entries')
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='psa_time_entries',
    )
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    duration_minutes = models.PositiveIntegerField(default=0,
        help_text='Computed on save when ended_at is set')
    is_billable = models.BooleanField(default=True)
    # Role/tier tag for contract role gates (`Contract.billable_role_codes`
    # / `excluded_role_codes`), e.g. "T1", "T2", "project". Free text on
    # purpose — the contract fields are free text too. Blank = untagged;
    # see `Contract.qualifying_time_entries` for how untagged entries count.
    role_code = models.CharField(
        max_length=40, blank=True, default='',
        help_text='Role / tier tag matched against the contract\'s billable '
                  'and excluded role codes. Blank = untagged.',
    )
    notes = models.TextField(blank=True)
    # Phase 101.5: the technician's classification. Blank on entries made
    # before it existed (or by clients that do not send one): `is_billable`
    # alone decides, as before. Set, it keeps `is_billable` in step on save
    # (non-billable, warranty and goodwill are not billable). "Covered" is
    # billable work the technician expects an agreement to cover: with no
    # agreement covering it, it is held for review instead of billed as time
    # and materials. "Awaiting classification" is never invoiced and never
    # uses prepaid hours until someone classifies it.
    CLASSIFICATION_CHOICES = [
        ('', 'Not classified (billable flag decides)'),
        ('billable', 'Billable'),
        ('covered', 'Covered by agreement'),
        ('non_billable', 'Non-billable'),
        ('warranty', 'Warranty'),
        ('goodwill', 'Goodwill'),
        ('awaiting', 'Awaiting classification'),
        # Phase 102.9: work outside what the agreement covers. Billed at the
        # labour rate even under a flat-fee or prepaid agreement (never
        # covered, never consumes prepaid hours).
        ('out_of_scope', 'Out of scope (billable beyond the agreement)'),
    ]
    NO_CHARGE_CLASSIFICATIONS = ('non_billable', 'warranty', 'goodwill')
    classification = models.CharField(max_length=20, choices=CLASSIFICATION_CHOICES, blank=True, default='')

    # Phase 21 v6 (v3.17.315): GPS time tracking — coords captured by
    # the PWA at start/stop. Lets the dispatcher see "tech started this
    # at the customer's address, ended back at the office."
    start_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                      null=True, blank=True)
    start_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                      null=True, blank=True)
    end_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                    null=True, blank=True)
    end_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                    null=True, blank=True)
    # 21.6: reported accuracy radius (metres) of the start / end fix. Only
    # stored when the technician has opted in (psa.field_mode).
    start_accuracy_m = models.PositiveIntegerField(null=True, blank=True)
    end_accuracy_m = models.PositiveIntegerField(null=True, blank=True)

    # Phase 25 (v3.17.242): batch approval. When a TimesheetSubmission is
    # created, all of the tech's time entries in that period get the
    # `submission` FK set so the staff approver can see the bundle.
    submission = models.ForeignKey(
        'psa.TimesheetSubmission', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='entries',
        help_text='Weekly batch this entry belongs to. Null = unsubmitted.',
    )
    # Phase 25: an approver can send one entry back while approving the rest
    # of the week. The entry leaves the submission (so it is not locked and
    # not counted as approved) and carries the reason until it is resubmitted.
    rejection_reason = models.TextField(
        blank=True, default='',
        help_text='Why an approver returned this entry. Cleared on resubmit.')
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+')

    # Pricing snapshot (pricing app). Filled once when the entry is created,
    # by pricing.services.snapshot_time_entry; later rate card / cost rate
    # edits never change them. All NULL on entries created before pricing
    # existed (rate_missing NULL = "never rated", not "rated fine").
    RATE_TYPE_CHOICES = [
        ('standard', 'Standard'), ('after_hours', 'After hours'), ('weekend', 'Weekend'),
        ('holiday', 'Holiday'), ('emergency', 'Emergency'), ('onsite', 'Onsite'),
        ('remote', 'Remote'), ('travel', 'Travel'), ('project', 'Project'),
        ('consulting', 'Consulting'), ('fixed', 'Fixed'), ('minimum_charge', 'Minimum charge'),
    ]
    # Forecast labels, set once when the entry is created (pricing.services.
    # coverage_for). Not a deduction: prepaid hours are used only when the
    # timesheet is approved (the prepaid-hour ledger, billing_resolution).
    COVERAGE_CHOICES = [
        ('', 'Not evaluated'), ('included', 'Forecast: within allowance'), ('overage', 'Forecast: overage'),
        ('partial', 'Forecast: partly within allowance'), ('flat_fee', 'Covered by flat fee'),
        ('no_contract', 'No contract'), ('non_billable', 'Non-billable'),
    ]
    bill_rate_snapshot = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text='Hourly bill rate resolved when the entry was created.')
    cost_rate_snapshot = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text='Loaded cost per hour when the entry was created. NULL = unknown.')
    rate_card_line = models.ForeignKey(
        'pricing.RateCardLine', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_entries')
    labor_role = models.ForeignKey(
        'pricing.LaborRole', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_entries')
    rate_type = models.CharField(max_length=20, choices=RATE_TYPE_CHOICES, blank=True, default='')
    contract = models.ForeignKey(
        'psa.Contract', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='rated_time_entries',
        help_text='Contract in force when the entry was created (snapshot).')
    included_vs_overage = models.CharField(
        max_length=20, choices=COVERAGE_CHOICES, blank=True, default='',
        help_text='Forecast when the entry was created, not a deduction: prepaid hours are used on '
                  'approval (see the prepaid-hour ledger).')
    rate_missing = models.BooleanField(
        null=True, blank=True,
        help_text='True = billable time with no resolvable bill rate. NULL = not rated.')
    rate_missing_reason = models.CharField(max_length=300, blank=True, default='')

    # Phase 101 (coverage resolver + prepaid-hour ledger, psa/billing/).
    # `billing_contract` is the agreement the entry was billed against,
    # stored when it is approved (or when someone with the billing permission
    # chooses it). `billing_contract_chosen` = a person chose it, so the
    # resolver uses it instead of working it out. Written with queryset
    # updates only: approved entries are locked against save().
    BILLING_RESOLUTION_CHOICES = [
        ('', 'Not evaluated'),
        ('prepaid', 'Prepaid hours'),
        ('partial', 'Partly prepaid, rest overage'),
        ('overage', 'Overage (no prepaid hours left)'),
        ('covered', 'Covered by the agreement fee'),
        ('chargeable', 'Chargeable'),
        ('non_billable', 'Non-billable'),
        ('needs_choice', 'Needs an agreement choice'),
        ('needs_classification', 'Needs classification'),
        ('no_agreement', 'No agreement'),
        ('released', 'Released (not approved)'),
    ]
    billing_contract = models.ForeignKey(
        'psa.Contract', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='billed_time_entries',
        help_text='Agreement this entry is billed against (set on approval).')
    billing_contract_chosen = models.BooleanField(
        default=False,
        help_text='True when a person chose billing_contract; the resolver then uses it.')
    billing_resolution = models.CharField(
        max_length=20, choices=BILLING_RESOLUTION_CHOICES, blank=True, default='')
    billing_resolved_at = models.DateTimeField(null=True, blank=True)
    # Phase 102.9: extra work the customer is asked to approve. While the
    # request is not approved the entry is not billed.
    extra_work = models.ForeignKey(
        'psa.ExtraWorkRequest', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_entries')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_ticket_time_entries'
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['ticket', '-started_at']),
            models.Index(fields=['user', '-started_at']),
            models.Index(fields=['ticket', 'is_billable']),
        ]
        constraints = [
            # Prevent two running timers on the same ticket for the same user.
            models.UniqueConstraint(
                fields=['ticket', 'user'],
                condition=models.Q(ended_at__isnull=True),
                name='psa_one_running_timer_per_user_per_ticket',
            ),
        ]

    def __str__(self):
        return f'{self.user_id} on ticket {self.ticket_id}: {self.duration_minutes}m'

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        prior_scope = None
        # Phase 25 audit trail: who is saving, and why, when the entry is
        # already approved. Both optional; popped so Model.save() never sees them.
        audit_user = kwargs.pop('_audit_user', None)
        audit_note = kwargs.pop('_audit_note', '')
        force_unlock = kwargs.pop('_force_unlock', False)
        approved_prior = None
        if not is_new:
            prior = TicketTimeEntry.objects.filter(pk=self.pk).first()
            if prior:
                # Where the entry counted before this save, so an edit that
                # moves it (other ticket/client, other date) also corrects
                # the contract it moved out of.
                prior_scope = (prior.ticket_id, prior.started_at)
                # Phase 25 v2 (v3.17.249): lock entries attached to an
                # approved TimesheetSubmission. Caller can pass
                # `_force_unlock=True` for admin overrides; otherwise the
                # save is a no-op via early return (now recorded).
                if prior.submission_id:
                    sub = TimesheetSubmission.objects.filter(
                        pk=prior.submission_id).only('status').first()
                    if sub is not None and sub.status == 'approved':
                        changes = TimeEntryAuditEvent.diff(prior, self)
                        if not force_unlock:
                            if changes:
                                TimeEntryAuditEvent.objects.create(
                                    entry_id=self.pk, entry_ref=self.pk, submission=sub,
                                    action='edit_refused', actor=audit_user,
                                    note=(audit_note or '')[:5000], changes=changes)
                            return
                        approved_prior = (sub, changes)

        if self.classification:
            self.is_billable = self.classification not in self.NO_CHARGE_CLASSIFICATIONS
        if self.ended_at and self.started_at and not self.duration_minutes:
            delta = self.ended_at - self.started_at
            self.duration_minutes = max(0, int(delta.total_seconds() // 60))
        if is_new and self.rate_missing is None:
            # Rate snapshot, taken once. A pricing failure must never stop
            # time from being recorded: flag the entry instead.
            try:
                from pricing.services import snapshot_time_entry
                snapshot_time_entry(self)
            except Exception as exc:  # pragma: no cover - defensive
                import logging
                logging.getLogger(__name__).exception('time entry rate snapshot failed')
                self.rate_missing = bool(self.is_billable)
                self.rate_missing_reason = f'Rate lookup failed: {exc.__class__.__name__}'[:300]
        super().save(*args, **kwargs)

        if approved_prior is not None:
            sub, changes = approved_prior
            if changes:
                TimeEntryAuditEvent.objects.create(
                    entry_id=self.pk, entry_ref=self.pk, submission=sub,
                    action='changed_after_approval', actor=audit_user,
                    note=(audit_note or '')[:5000], changes=changes)
                # Phase 101.3: re-allocate the prepaid hours of an approved
                # entry changed through the admin override (reverses the old
                # allocation and posts the new one; no change, no posting).
                from psa.billing import ledger
                ledger.post_entry(self, actor=audit_user, event='changed after approval')

        # Contract hour accounting (v3.17.600). This used to add
        # `duration_minutes` to the active contract's `hours_used_minutes` on
        # every save: it ignored `is_billable` and the contract's role gates,
        # added the full duration again whenever a stopped entry was re-saved,
        # and nothing subtracted on delete. The counter is now recomputed
        # from the entries themselves (`Contract.recompute_hours_used`) for
        # every contract the entry falls in, before and after this save.
        # Deletes are handled by a post_delete signal in psa/signals.py.
        scopes = [(self.ticket_id, self.started_at)]
        if prior_scope and prior_scope != scopes[0]:
            scopes.append(prior_scope)
        Contract.recompute_for_time_entry_scopes(scopes)

    @property
    def is_running(self):
        return self.ended_at is None


class ServiceCatalogItem(models.Model):
    """
    Predefined ticket template — admin or ticket creator picks one and
    a partly-filled ticket is created. Common MSP requests live here:
    New User, Terminate User, Password Reset, etc. Seeded by the
    psa_seed_defaults command.
    """
    # Not unique on its own since request types can have customer-specific
    # copies that keep the original's name; the editor checks uniqueness
    # within one scope (MSP-wide, or one customer).
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True,
        help_text='Shown in the catalog grid')
    default_subject = models.CharField(max_length=300, blank=True)
    default_body = models.TextField(blank=True)
    default_priority = models.ForeignKey(
        TicketPriority, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='catalog_items',
    )
    default_queue = models.ForeignKey(
        Queue, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='catalog_items',
    )
    default_type = models.ForeignKey(
        TicketType, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='catalog_items',
    )
    icon = models.CharField(max_length=80, blank=True,
        help_text='Font Awesome class, e.g. "fas fa-user-plus"')
    fields_json = models.JSONField(
        default=list, blank=True,
        help_text='List of {key, label, type, required, placeholder, options, help} '
                  'objects describing the structured fields the requester fills in. '
                  'Field values substitute into default_subject + default_body via '
                  '{{key}} placeholders. Supported types: text, email, date, '
                  'number, textarea, select, checkbox.',
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Governance (Phase 6.3 — v3.17.165)
    requires_approval = models.BooleanField(
        default=False,
        help_text='When true, edits require approval via ServiceCatalogChange '
                  'before publishing.',
    )
    last_published_at = models.DateTimeField(null=True, blank=True)
    last_published_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )

    # Guided service requests (portal "Request a service").
    # `form_schema` is the canonical form definition; `fields_json` stays as
    # the legacy shape the staff ticket form reads, and is kept in step by
    # the catalog editor (see psa/service_requests.py).
    APPROVAL_NONE = 'none'
    APPROVAL_CUSTOMER = 'customer'
    APPROVAL_POLICY_CHOICES = [
        (APPROVAL_NONE, 'No approval'),
        (APPROVAL_CUSTOMER, 'Customer approver must approve'),
    ]
    portal_visible = models.BooleanField(
        default=False,
        help_text='Offer this item to customers under "Request a service" in '
                  'the portal.',
    )
    category = models.CharField(
        max_length=80, blank=True,
        help_text='Group heading in the portal catalog (e.g. "People", '
                  '"Hardware"). Blank items group under "Other".',
    )
    form_schema = models.JSONField(
        default=list, blank=True,
        help_text='List of field definitions: {key, label, type, required, '
                  'help, placeholder, options, show_if: {field, equals|in}}. '
                  'Types: text, textarea, select, multiselect, date, checkbox, '
                  'email, user.',
    )
    approval_policy = models.CharField(
        max_length=20, choices=APPROVAL_POLICY_CHOICES, default=APPROVAL_NONE,
        help_text='Customer approver: someone at the customer (other than the '
                  'requester) approves the request in the portal before work '
                  'starts: one of the named approvers for that customer when '
                  'any are set, otherwise a customer org admin.',
    )
    expected_turnaround_text = models.CharField(
        max_length=120, blank=True,
        help_text='Shown to the customer, e.g. "2 business days". Overrides '
                  'the hours value for display.',
    )
    expected_turnaround_hours = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Expected hours from submission to completion.',
    )
    process_template = models.ForeignKey(
        'processes.Process', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='service_catalog_items',
        help_text='Workflow started automatically when the request is submitted.',
    )
    include_organizations = models.ManyToManyField(
        'core.Organization', blank=True,
        related_name='catalog_items_included',
        help_text='When set, only these customers see the item. Empty = all customers.',
    )
    exclude_organizations = models.ManyToManyField(
        'core.Organization', blank=True,
        related_name='catalog_items_excluded',
        help_text='These customers never see the item (wins over the include list).',
    )

    # Request types and dynamic forms (Phase 54.7). Everything below is
    # additive: existing rows read as published, MSP-wide, for everyone.
    LIFECYCLE_DRAFT = 'draft'
    LIFECYCLE_PUBLISHED = 'published'
    LIFECYCLE_ARCHIVED = 'archived'
    LIFECYCLE_CHOICES = [
        (LIFECYCLE_DRAFT, 'Draft'),
        (LIFECYCLE_PUBLISHED, 'Published'),
        (LIFECYCLE_ARCHIVED, 'Archived'),
    ]
    AUDIENCE_EVERYONE = 'everyone'
    AUDIENCE_ORG_ADMINS = 'org_admins'
    AUDIENCE_CHOICES = [
        (AUDIENCE_EVERYONE, 'Everyone at the customer'),
        (AUDIENCE_ORG_ADMINS, "Only the customer's portal admins"),
    ]
    lifecycle = models.CharField(
        max_length=12, choices=LIFECYCLE_CHOICES, default=LIFECYCLE_PUBLISHED,
        db_index=True,
        help_text='Draft: never offered to customers. Archived: hidden everywhere '
                  'except on tickets already raised from it.',
    )
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, null=True, blank=True,
        related_name='own_catalog_items',
        help_text="Blank = an MSP-wide request type. Set = this customer's own copy.",
    )
    based_on = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='customer_copies',
        help_text='The MSP-wide request type this copy was made from. While the '
                  'copy is offered, the customer sees it instead of the original.',
    )
    portal_audience = models.CharField(
        max_length=20, choices=AUDIENCE_CHOICES, default=AUDIENCE_EVERYONE,
        help_text='Which portal users see this request type.',
    )
    confirmation_message = models.TextField(
        blank=True, max_length=2000,
        help_text='Shown to the customer after they submit. Plain text.',
    )
    default_assignee = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
        help_text='Technician assigned on submit, when they may work for that customer.',
    )
    default_team = models.ForeignKey(
        'auth.Group', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', help_text="Team written to the ticket's team on submit.",
    )
    approval_allow_self = models.BooleanField(
        default=False,
        help_text='Let a requester who is also an eligible approver approve their '
                  'own request. Off by default.',
    )
    draft_schema = models.JSONField(
        null=True, blank=True,
        help_text='Unpublished form-builder draft. Customers never see it.',
    )
    draft_updated_at = models.DateTimeField(null=True, blank=True)
    draft_updated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    published_version = models.ForeignKey(
        'ServiceRequestFormVersion', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    starter_key = models.CharField(
        max_length=40, blank=True,
        help_text='Starter template this request type was created from.',
    )

    @property
    def is_archived(self):
        return self.lifecycle == self.LIFECYCLE_ARCHIVED

    @property
    def is_draft(self):
        return self.lifecycle == self.LIFECYCLE_DRAFT

    def get_form_schema(self):
        """Canonical form definition; falls back to legacy fields_json."""
        from psa.service_requests import schema_from_legacy
        if self.form_schema:
            return list(self.form_schema)
        return schema_from_legacy(self.fields_json or [])

    def is_available_to(self, organization):
        """Organization availability: exclude wins; empty include = everyone."""
        if organization is None:
            return False
        if self.exclude_organizations.filter(pk=organization.pk).exists():
            return False
        if self.include_organizations.exists():
            return self.include_organizations.filter(pk=organization.pk).exists()
        return True

    @property
    def needs_customer_approval(self):
        return self.approval_policy == self.APPROVAL_CUSTOMER

    @property
    def turnaround_display(self):
        if self.expected_turnaround_text:
            return self.expected_turnaround_text
        h = self.expected_turnaround_hours
        if not h:
            return ''
        if h < 24:
            return f'About {h} hour{"s" if h != 1 else ""}'
        days = round(h / 24)
        return f'About {days} day{"s" if days != 1 else ""}'

    @staticmethod
    def render_template(template, values):
        """{{key}} → values[key] substitution. Unfilled placeholders are stripped."""
        if not template:
            return ''
        import re as _re
        out = template
        for k, v in (values or {}).items():
            out = out.replace('{{' + str(k) + '}}', str(v) if v is not None else '')
        out = _re.sub(r'\{\{\s*[a-zA-Z0-9_]+\s*\}\}', '', out)
        return out

    class Meta:
        db_table = 'psa_service_catalog_items'
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class ServiceRequestFormVersion(models.Model):
    """An immutable, published version of a request type's form.

    Customers fill in (and the server validates against) the published
    version; each submission records which one. Versions are written by
    psa/request_forms.py:ensure_version and never edited afterwards.
    """
    catalog_item = models.ForeignKey(
        ServiceCatalogItem, on_delete=models.CASCADE, related_name='form_versions',
    )
    number = models.PositiveIntegerField()
    schema = models.JSONField(default=list, blank=True)
    subject_pattern = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=300, blank=True)
    published_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    published_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'psa_service_request_form_versions'
        ordering = ['catalog_item_id', '-number']
        constraints = [
            models.UniqueConstraint(fields=['catalog_item', 'number'],
                                    name='uniq_service_request_form_version'),
        ]

    def __str__(self):
        return f'{self.catalog_item_id} v{self.number}'


class ServiceRequestSubmission(models.Model):
    """One portal request-form submission and the ticket it created.

    `idempotency_key` (the form token) comes from the form the customer
    loaded, so a double click or a retried POST finds this row and returns the same ticket instead of
    opening a second one. `schema_snapshot` + `original_answers` keep the
    labels, field types, option labels and answers exactly as submitted;
    later form edits, archiving or deleted options never change them.
    `answers` holds the current answers after any audited staff edit.
    """
    idempotency_key = models.CharField(max_length=64, unique=True)
    ticket = models.OneToOneField(
        'Ticket', on_delete=models.CASCADE, null=True, blank=True,
        related_name='service_request_submission',
    )
    catalog_item = models.ForeignKey(
        ServiceCatalogItem, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='submissions',
    )
    catalog_item_name = models.CharField(max_length=120, blank=True)
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='service_request_submissions',
    )
    submitted_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='service_request_submissions',
    )
    form_version = models.ForeignKey(
        ServiceRequestFormVersion, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='submissions',
    )
    form_version_number = models.PositiveIntegerField(null=True, blank=True)
    schema_snapshot = models.JSONField(default=list, blank=True)
    original_answers = models.JSONField(default=list, blank=True)
    answers = models.JSONField(default=list, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)
    edited_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_service_request_submissions'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['catalog_item', '-created_at']),
            models.Index(fields=['organization', '-created_at']),
        ]

    def __str__(self):
        return f'{self.catalog_item_name} ({self.ticket_id})'


class ServiceRequestApprover(models.Model):
    """A customer person named to approve one request type for one customer.

    E.g. "New starter" requests at Globex are approved by Dana Whitfield.
    When a request type has named approvers for a customer, only they
    (any one of them, never the requester) approve it in the portal;
    without names the customer's org admins approve, as before. Who may
    approve is worked out when the decision is made (see
    psa/service_requests.py:approvers_for), so someone who has left the
    customer stops counting straight away. Configured by MSP staff on the
    catalog item ("Named approvers").
    """
    catalog_item = models.ForeignKey(
        ServiceCatalogItem, on_delete=models.CASCADE,
        related_name='named_approvers',
    )
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='service_request_approvers',
        help_text='The customer this approver signs off for.',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='service_request_approver_for',
    )
    added_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_service_request_approvers'
        ordering = ['catalog_item_id', 'organization_id', 'user_id']
        constraints = [
            models.UniqueConstraint(
                fields=['catalog_item', 'organization', 'user'],
                name='uniq_service_request_approver'),
        ]
        indexes = [models.Index(fields=['catalog_item', 'organization'])]

    def __str__(self):
        return f'{self.user} approves {self.catalog_item} for {self.organization}'


# ---------------------------------------------------------------------------
# Phase 3 — Projects (Workstream 3)
# ---------------------------------------------------------------------------

class Project(models.Model):
    """
    Lightweight PSA project. Groups tickets under a named delivery effort
    so techs can see all related work in one place. Optional client_org
    scopes the project to a specific customer organization (when null,
    the project is internal to the MSP tenant).

    NOT a full project-management replacement — for a deep PM tool, link
    to the existing `processes/` workflows. This model is the answer to
    "show me everything we're doing for ACME this quarter".
    """
    STATUS_CHOICES = [
        ('planning', 'Planning'),
        ('active', 'Active'),
        ('on_hold', 'On Hold'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_projects',
        help_text='MSP tenant that owns the project',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_client_projects',
        help_text='Client organization the project is for (null = internal)',
    )
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='planning')

    start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    owner = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='owned_psa_projects',
    )
    is_billable = models.BooleanField(default=True)
    estimated_hours = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)

    # Phase 35.2 (v3.17.549) — budget. Separate from `estimated_hours`, which
    # is what the work was thought to take; a budget is what it is allowed to
    # take, and the two are routinely different numbers agreed by different
    # people.
    budget_hours = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        help_text='Hours this project is allowed to consume. Leave empty for '
                  'no hours budget.')
    budget_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Money this project is allowed to consume. Leave empty for '
                  'no monetary budget.')
    budget_warn_at_percent = models.PositiveIntegerField(
        default=80,
        help_text='Percentage of budget at which the project reads as at risk.')

    # Phase 35.6 (v3.17.555) — how the project is billed. This decides what
    # `generate_invoice()` puts on an invoice, and the three answers are
    # genuinely different: hours, one agreed number, or a number per delivered
    # milestone.
    BILLING_TIME_MATERIALS = 'time_materials'
    BILLING_FIXED_FEE = 'fixed_fee'
    BILLING_MILESTONE = 'milestone'
    BILLING_TYPES = [
        (BILLING_TIME_MATERIALS, 'Time and materials — bill logged hours'),
        (BILLING_FIXED_FEE, 'Fixed fee — one agreed amount'),
        (BILLING_MILESTONE, 'Milestone — bill each milestone as it lands'),
    ]
    billing_type = models.CharField(
        max_length=20, choices=BILLING_TYPES, default=BILLING_TIME_MATERIALS,
        help_text='What an invoice generated from this project contains.')
    fixed_fee_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='The agreed amount, when the billing type is fixed fee.')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_projects'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'status']),
            models.Index(fields=['client_org', 'status']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_status_display()})'

    def save(self, *args, **kwargs):
        if not self.slug and self.name:
            from django.utils.text import slugify
            base = slugify(self.name)[:200] or 'project'
            slug = base
            n = 2
            while Project.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base}-{n}'
                n += 1
            self.slug = slug
        if self.status == 'completed' and not self.completed_at:
            self.completed_at = timezone.now()
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Recurring tickets (preventive maintenance) — Workstream 1 queued item
# ---------------------------------------------------------------------------

    # ----- Phase 35.2 (v3.17.549): budget vs actuals -----------------------

    def actual_minutes(self, *, billable_only=False):
        """Minutes logged against this project's tickets.

        Time is recorded on tickets, not on project tasks, so this is the only
        place actuals can come from.
        """
        entries = TicketTimeEntry.objects.filter(ticket__project=self)
        if billable_only:
            entries = entries.filter(is_billable=True)
        total = entries.aggregate(
            total=models.Sum('duration_minutes'))['total']
        return total or 0

    def actual_hours(self, *, billable_only=False):
        from decimal import Decimal
        minutes = self.actual_minutes(billable_only=billable_only)
        return (Decimal(minutes) / Decimal(60)).quantize(Decimal('0.01'))

    def billing_rate(self):
        """Hourly rate from the client's active contract, or None.

        None means "not known", and callers must not substitute zero. A
        project reporting £0 spent because nobody recorded a rate reads as
        under budget when the truth is that it has not been measured.
        """
        contract = Contract.objects.filter(
            client_org=self.client_org or self.organization,
            status='active',
        ).order_by('-start_date').first()
        if contract and contract.hourly_rate:
            return contract.hourly_rate
        return None

    def actual_amount(self):
        """Billable hours times the contract rate, or None when no rate is
        known."""
        rate = self.billing_rate()
        if rate is None:
            return None
        from decimal import Decimal
        return (self.actual_hours(billable_only=True)
                * Decimal(str(rate))).quantize(Decimal('0.01'))

    def _percent_of(self, actual, budget):
        if not budget or actual is None:
            return None
        from decimal import Decimal
        return float(
            (Decimal(str(actual)) / Decimal(str(budget)) * 100).quantize(
                Decimal('0.1')))

    def hours_budget_percent(self):
        return self._percent_of(self.actual_hours(), self.budget_hours)

    def amount_budget_percent(self):
        return self._percent_of(self.actual_amount(), self.budget_amount)

    def budget_state(self):
        """`no_budget` / `ok` / `warning` / `over`.

        Worst of the two budgets wins: a project inside its hours but over its
        money is over, and saying otherwise would be the more comfortable
        answer rather than the true one.
        """
        percents = [p for p in (self.hours_budget_percent(),
                                self.amount_budget_percent()) if p is not None]
        if not percents:
            return 'no_budget'
        worst = max(percents)
        if worst >= 100:
            return 'over'
        if worst >= (self.budget_warn_at_percent or 80):
            return 'warning'
        return 'ok'

    # ----- Phase 35.3 (v3.17.553): profitability ---------------------------

    def cost_breakdown(self):
        """Labour cost of the time logged against this project.

        Each entry is costed at the rate that applied to that technician on the
        day the work happened (`reports.costing`: the entry's rate snapshot,
        else the effective-dated `TechCostRate`), so a raise in June does not
        retroactively make March's work more expensive.

        Entries with no rate — no technician recorded, or a technician with no
        cost rate on that day — are NOT costed at a default. They are counted
        in `unknown_cost_entries` / `unknown_cost_hours` (and, for backwards
        compatibility, `used_default_for`), and `cost` is the known part only.
        """
        from decimal import Decimal

        from reports.costing import LaborTally, RateBook, entry_hours

        entries = (TicketTimeEntry.objects
                   .filter(ticket__project=self)
                   .select_related('user', 'ticket'))
        book = RateBook()
        tally = LaborTally()
        for entry in entries:
            tally.add_cost(entry_hours(entry), book.entry_cost_rate(entry))

        return {
            'cost': tally.cost.quantize(Decimal('0.01')),
            'unknown_cost_entries': tally.unknown_cost_entries,
            'unknown_cost_hours': float(round(tally.unknown_cost_hours, 2)),
            'is_complete': tally.cost_complete,
            'used_default_for': tally.unknown_cost_entries,
        }

    def actual_cost(self):
        return self.cost_breakdown()['cost']

    def profitability(self):
        """Revenue, cost and margin for this project.

        `revenue` and therefore `margin` are None when no hourly rate is known
        — see `actual_amount`. A margin computed against an unknown revenue
        would be a subtraction from nothing dressed up as a business figure.
        """
        from decimal import Decimal

        breakdown = self.cost_breakdown()
        revenue = self.actual_amount()
        cost = breakdown['cost']

        margin = None
        margin_percent = None
        # No margin from a partial cost: hours without a cost rate would make
        # the margin look better than it is.
        if revenue is not None and breakdown['is_complete']:
            margin = (Decimal(str(revenue)) - cost).quantize(Decimal('0.01'))
            if revenue:
                margin_percent = float(
                    (margin / Decimal(str(revenue)) * 100).quantize(Decimal('0.1')))

        return {
            'revenue': revenue,
            'cost': cost,
            'margin': margin,
            'margin_percent': margin_percent,
            'used_default_cost_for': breakdown['used_default_for'],
            'unknown_cost_entries': breakdown['unknown_cost_entries'],
            'unknown_cost_hours': breakdown['unknown_cost_hours'],
            'is_complete': breakdown['is_complete'] and revenue is not None,
            'billable_hours': self.actual_hours(billable_only=True),
            'total_hours': self.actual_hours(),
        }

    # ----- Phase 35.6 (v3.17.555): billing -------------------------------

    def invoiced_time_entry_ids(self):
        """Time entry ids already sitting on an invoice for this project.

        Read from `InvoiceLineItem.source_id` — the loose pointer the existing
        time-to-invoice path already writes — rather than a new flag on the
        entry. One record of what has been billed is better than two that can
        disagree.
        """
        ids = (InvoiceLineItem.objects
               .filter(invoice__project=self, source='time')
               .exclude(source_id='')
               .values_list('source_id', flat=True))
        out = set()
        for raw in ids:
            try:
                out.add(int(raw))
            except (TypeError, ValueError):
                continue
        return out

    def uninvoiced_time_entries(self):
        """Billable time on this project that has not been billed yet."""
        already = self.invoiced_time_entry_ids()
        return [
            e for e in TicketTimeEntry.objects
            .filter(ticket__project=self, is_billable=True)
            .select_related('user', 'ticket')
            .order_by('started_at')
            if e.pk not in already and (e.duration_minutes or 0) > 0
        ]

    def billable_milestones(self):
        """Completed, priced milestones that have not been billed."""
        from psa.billing.billed import withheld
        tasks = list(
            self.tasks.filter(
                is_milestone=True, status='done',
                billed_on_invoice__isnull=True,
                billing_amount__isnull=False,
            ).order_by('sort_order', 'id')
        )
        # Phase 102.3: a milestone held or excluded at the Ready for Billing
        # queue is not billed while that lasts.
        held = withheld('milestone', [t.pk for t in tasks])
        return [t for t in tasks if str(t.pk) not in held]

    def already_fixed_fee_invoiced(self) -> bool:
        """A fixed fee bills once. Asked before generating so the second
        attempt says so rather than quietly issuing the same amount again."""
        return InvoiceLineItem.objects.filter(
            invoice__project=self, source='manual',
            source_id=f'fixed_fee:{self.pk}',
        ).exists()

    def billable_summary(self):
        """What `generate_invoice()` would put on an invoice right now."""
        from decimal import Decimal

        if self.billing_type == self.BILLING_FIXED_FEE:
            done = self.already_fixed_fee_invoiced()
            amount = Decimal('0.00') if done else Decimal(
                str(self.fixed_fee_amount or 0))
            return {'kind': 'fixed_fee', 'lines': 0 if done else 1,
                    'amount': amount, 'already_billed': done,
                    'rate_known': True}

        if self.billing_type == self.BILLING_MILESTONE:
            milestones = self.billable_milestones()
            amount = sum((Decimal(str(m.billing_amount)) for m in milestones),
                         Decimal('0.00'))
            return {'kind': 'milestone', 'lines': len(milestones),
                    'amount': amount, 'already_billed': False,
                    'rate_known': True}

        entries = self.uninvoiced_time_entries()
        rate = self.billing_rate()
        minutes = sum((e.duration_minutes or 0) for e in entries)
        hours = Decimal(minutes) / Decimal(60)
        return {
            'kind': 'time_materials',
            'lines': len(entries),
            'hours': hours.quantize(Decimal('0.01')),
            # None, not zero: without a rate the value of this work is unknown,
            # and an invoice cannot be raised for an unknown number.
            'amount': (hours * Decimal(str(rate))).quantize(Decimal('0.01'))
                      if rate is not None else None,
            'already_billed': False,
            'rate_known': rate is not None,
        }

    def generate_invoice(self, *, created_by=None, invoice_date=None):
        """Build a draft invoice from whatever this project has to bill.

        Returns `(invoice, message)`. `invoice` is None when there is nothing
        to bill or the information needed is missing — the caller shows the
        message rather than an empty invoice, because an invoice with no lines
        is worse than none at all.

        Always a draft. Nothing here decides to send a client a bill.
        """

        from django.utils import timezone as tz

        invoice_date = invoice_date or tz.localdate()
        client = self.client_org or self.organization
        # Phase 102.4: milestones can also go on a consolidated draft from the
        # Ready for Billing queue; both paths read them under the customer
        # billing lock, so a milestone is billed once.
        from psa.billing.billed import lock_customer
        with transaction.atomic():
            lock_customer(client)
            return self._generate_invoice_locked(client, created_by=created_by, invoice_date=invoice_date)

    def _fixed_fee_lines(self, change_lines):
        """(lines, milestones, error) for a fixed-fee project."""
        from decimal import Decimal
        from psa.billing import deposits as _deposits
        if not self.fixed_fee_amount:
            return None, [], 'This project has no fixed fee amount set.'
        lines = list(change_lines)
        if not self.already_fixed_fee_invoiced():
            # 104.2: scheduled installments already billed part of the fee.
            fee = Decimal(str(self.fixed_fee_amount))
            remaining = fee - _deposits.billed_installments(self)
            if remaining > 0:
                note = ' (remaining after scheduled installments)' if remaining != fee else ''
                lines.insert(0, {
                    'description': f'{self.name} — fixed fee{note}',
                    'quantity': Decimal(1),
                    'unit_price': remaining,
                    'source': 'manual',
                    'source_id': f'fixed_fee:{self.pk}',
                })
        if not lines:
            return None, [], 'The fixed fee for this project has already been invoiced.'
        return lines, [], ''

    def _milestone_lines(self, change_lines):
        from decimal import Decimal
        milestones = self.billable_milestones()
        if not milestones and not change_lines:
            return None, [], 'No completed, priced milestones are waiting to be billed.'
        lines = [{
            'description': f'{self.name} — {m.title}',
            'quantity': Decimal(1),
            'unit_price': Decimal(str(m.billing_amount)),
            'source': 'manual',
            'source_id': f'milestone:{m.pk}',
        } for m in milestones] + change_lines
        return lines, milestones, ''

    def _time_lines(self, change_lines):
        from decimal import Decimal
        entries = self.uninvoiced_time_entries()
        if not entries and not change_lines:
            return None, [], 'No unbilled billable time on this project.'
        rate = self.billing_rate()
        if rate is None and entries:
            return None, [], (
                "No hourly rate on this client's active contract, so this "
                'time cannot be priced. Set a contract rate first.')
        lines = [{
            'description': (
                f'{e.started_at:%Y-%m-%d} — {e.ticket.ticket_number}: '
                f'{(e.notes or e.ticket.subject)[:200]}'),
            'quantity': (Decimal(e.duration_minutes) / Decimal(60)
                         ).quantize(Decimal('0.01')),
            'unit_price': Decimal(str(rate)),
            'source': 'time',
            'source_id': str(e.pk),
        } for e in entries] + change_lines
        return lines, [], ''

    def _generate_invoice_locked(self, client, *, created_by=None, invoice_date=None):
        # 104.3: approved change orders not billed yet go on the next project invoice.
        from psa.billing import deposits as _deposits
        change_lines = _deposits.change_order_lines(self)
        build = {self.BILLING_FIXED_FEE: self._fixed_fee_lines,
                 self.BILLING_MILESTONE: self._milestone_lines}.get(self.billing_type, self._time_lines)
        lines, milestones, error = build(change_lines)
        if error:
            return None, error

        invoice = Invoice.objects.create(
            organization=self.organization,
            client_org=client,
            project=self,
            title=f'{self.name}',
            status='draft',
            invoice_date=invoice_date,
        )
        for position, line in enumerate(lines):
            InvoiceLineItem.objects.create(
                invoice=invoice, sort_order=position, **line)
        invoice.recompute_totals()
        invoice.save()
        from psa.billing.billed import assert_billed_once
        assert_billed_once(invoice)
        # 104.2: the fixed-fee invoice is the final one: paid deposits are
        # applied to it as credit lines (each at most once).
        if self.billing_type == self.BILLING_FIXED_FEE and any(
                ln.get('source_id') == f'fixed_fee:{self.pk}' for ln in lines):
            _deposits.apply_project_deposits(self, invoice, created_by)

        # Stamp the milestones only after the invoice exists, so a failure
        # above cannot mark work billed that was never put on a bill.
        for milestone in milestones:
            milestone.billed_on_invoice = invoice
            milestone.save(update_fields=['billed_on_invoice', 'updated_at'])
        if milestones:
            from psa.billing.billed import assert_milestones_once
            assert_milestones_once(invoice, [m.pk for m in milestones])

        return invoice, f'Draft invoice created with {len(lines)} line(s).'

    def budget_summary(self):
        """Everything the project page needs, in one call."""
        return {
            'state': self.budget_state(),
            'hours_actual': self.actual_hours(),
            'hours_billable': self.actual_hours(billable_only=True),
            'hours_budget': self.budget_hours,
            'hours_percent': self.hours_budget_percent(),
            'amount_actual': self.actual_amount(),
            'amount_budget': self.budget_amount,
            'amount_percent': self.amount_budget_percent(),
            'rate': self.billing_rate(),
        }

class RecurringTicketSchedule(models.Model):
    """
    Cron-driven creation of routine maintenance tickets.

    The `psa_run_recurring_tickets` management command (run hourly via
    cron / systemd timer) finds schedules whose next_run_at <= now and
    is_active=True, creates a fresh Ticket from the template, and rolls
    next_run_at forward by one frequency interval.
    """
    FREQUENCY_CHOICES = [
        ('daily', 'Daily'),
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_recurring_schedules',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_client_recurring_schedules',
        help_text='Client the recurring ticket targets (null = internal/MSP)',
    )

    name = models.CharField(max_length=200, help_text='Internal name for this schedule')
    template_subject = models.CharField(max_length=300)
    template_body = models.TextField(blank=True)

    queue = models.ForeignKey(Queue, on_delete=models.PROTECT, related_name='recurring_schedules')
    priority = models.ForeignKey(TicketPriority, on_delete=models.PROTECT, related_name='recurring_schedules')
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name='recurring_schedules')
    assigned_to = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='recurring_schedules',
    )

    frequency = models.CharField(max_length=20, choices=FREQUENCY_CHOICES, default='monthly')
    interval = models.PositiveIntegerField(default=1,
        help_text='Run every N units (e.g. interval=2, frequency=weekly = every 2 weeks)')

    is_active = models.BooleanField(default=True)
    next_run_at = models.DateTimeField()
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_recurring_schedules',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_recurring_schedules'
        ordering = ['next_run_at']
        indexes = [
            models.Index(fields=['is_active', 'next_run_at']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_frequency_display()} ×{self.interval})'

    def advance_next_run(self):
        """Advance `next_run_at` by one frequency-interval step."""
        from datetime import timedelta
        from dateutil.relativedelta import relativedelta  # already in deps via icalendar
        base = self.next_run_at or timezone.now()
        if self.frequency == 'daily':
            self.next_run_at = base + timedelta(days=self.interval)
        elif self.frequency == 'weekly':
            self.next_run_at = base + timedelta(weeks=self.interval)
        elif self.frequency == 'monthly':
            self.next_run_at = base + relativedelta(months=self.interval)
        elif self.frequency == 'quarterly':
            self.next_run_at = base + relativedelta(months=3 * self.interval)
        elif self.frequency == 'yearly':
            self.next_run_at = base + relativedelta(years=self.interval)


# ---------------------------------------------------------------------------
# Knowledge Base linking — the docs app already provides KB-style articles
# (docs.Document with is_global=True), but ticket↔article was a single FK.
# This through model lets a ticket attach to multiple KB articles.
# ---------------------------------------------------------------------------

class TicketKBLink(models.Model):
    """Many-to-many linkage between PSA tickets and docs.Document KB articles."""
    ticket = models.ForeignKey('Ticket', on_delete=models.CASCADE, related_name='kb_links')
    article = models.ForeignKey('docs.Document', on_delete=models.CASCADE,
                                related_name='psa_ticket_links')
    linked_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='kb_links_created',
    )
    note = models.CharField(max_length=300, blank=True,
        help_text='Optional context on why this article was linked')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_kb_links'
        unique_together = [['ticket', 'article']]
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.ticket.ticket_number} ↔ {self.article_id}'


# ---------------------------------------------------------------------------
# Approvals — generic manager-approval gate for time, expenses, quotes,
# AI actions, distributor orders, etc.
# ---------------------------------------------------------------------------

class ApprovalAlreadyDecided(ValueError):
    """PSAApproval.decide on a row that is no longer pending."""


class PSAApproval(models.Model):
    """
    Generic approval record. Any PSA workflow that needs a manager sign-off
    can create one of these and reference it by (object_type, object_id).
    """
    KIND_CHOICES = [
        ('time', 'Time entry'),
        ('expense', 'Expense'),
        ('quote', 'Quote / estimate'),
        ('order', 'Distributor order'),
        ('action', 'AI action'),
        ('change', 'Change / scope'),
        ('other', 'Other'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('denied', 'Denied'),
        ('cancelled', 'Cancelled'),
        # Phase 20 v3 (v3.17.265): chained approvals — a blocked stage is
        # waiting for an earlier stage in the chain to be approved.
        ('blocked', 'Blocked (waiting on prior stage)'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_approvals',
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    object_type = models.CharField(max_length=80,
        help_text='app_label.ModelName of the thing being approved')
    object_id = models.PositiveIntegerField()
    object_repr = models.CharField(max_length=300, blank=True)

    requested_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_approvals_requested',
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    request_comment = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    decided_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_approvals_decided',
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_comment = models.TextField(blank=True)

    related_ticket = models.ForeignKey(
        'Ticket', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='approvals',
        help_text='If the approval is tied to a specific ticket',
    )

    # Phase 12 v9 (v3.17.239): customer approval workflow.
    # When True, this approval is routed to the client (via the portal)
    # rather than to internal staff. Examples: customer-side sign-off on
    # a SOW, approval to spend over an MSA cap, etc.
    is_client_approval = models.BooleanField(default=False)

    # Phase 20 v1 (v3.17.256): escalation-on-idle cron.
    escalation_threshold_hours = models.PositiveIntegerField(
        default=48,
        help_text='Approvals still pending after this many hours get '
                  'flagged in the daily escalation digest. 0 = never '
                  'escalate.',
    )
    escalated_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the escalation digest mentioned this approval. '
                  'Set by `psa_escalate_idle_approvals` so an approval '
                  'isn\'t escalated repeatedly.',
    )

    # Phase 20 v3 (v3.17.265): multi-stage / chained approval support.
    parent_approval = models.ForeignKey(
        'self', on_delete=models.CASCADE,
        null=True, blank=True, related_name='next_stages',
        help_text='When set, this approval is a stage in a chain — it '
                  'cannot leave `blocked` until the parent is approved.',
    )
    stage_index = models.PositiveSmallIntegerField(
        default=0,
        help_text='0 for stand-alone approvals; 1+ for chain stages '
                  '(stage 1 starts as "pending", later stages start "blocked").',
    )

    class Meta:
        db_table = 'psa_approvals'
        ordering = ['-requested_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-requested_at']),
            models.Index(fields=['object_type', 'object_id']),
            models.Index(fields=['is_client_approval', 'status']),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} #{self.pk} — {self.get_status_display()}'

    def decide(self, *, user, approved: bool, comment: str = ''):
        if self.status == 'blocked':
            raise ValueError('This approval is waiting on an earlier stage; '
                             'approve the prior stage first.')
        status = 'approved' if approved else 'denied'
        decided_at = timezone.now()
        # One conditional UPDATE: of two decisions sent at the same time (an
        # approve and a deny, or two approvers), only the first is recorded
        # and only that one runs the follow-ups below and in the callers.
        claimed = type(self).objects.filter(pk=self.pk, status='pending').update(
            status=status, decided_by=user, decided_at=decided_at, decision_comment=comment[:5000])
        if not claimed:
            raise ApprovalAlreadyDecided('This approval has already been decided.')
        self.status = status
        self.decided_by = user
        self.decided_at = decided_at
        self.decision_comment = comment[:5000]

        # Phase 20 v6 (v3.17.274): write the decision to AuditLog so the
        # trail is complete regardless of caller (UI / API / signal).
        self._log_audit('update',
                        f'{self.get_status_display()} {self.get_kind_display()} '
                        f'approval #{self.pk} (stage {self.stage_index})',
                        user=user)

        # Phase 20 v3: cascade through the chain.
        if approved:
            # Unblock the next blocked stage in this chain (lowest
            # stage_index among children of THIS row).
            nxt = (self.next_stages.filter(status='blocked')
                   .order_by('stage_index').first())
            if nxt is not None:
                nxt.status = 'pending'
                nxt.save(update_fields=['status'])
                nxt._log_audit('update',
                               f'Auto-unblocked approval #{nxt.pk} '
                               f'(stage {nxt.stage_index}) after parent '
                               f'#{self.pk} approved',
                               user=user)
        else:
            # Denial cancels all downstream blocked stages so they
            # don't sit in the queue forever.
            self._cancel_downstream_blocked(triggered_by_user=user)

    def _cancel_downstream_blocked(self, *, triggered_by_user=None):
        for child in self.next_stages.filter(status='blocked'):
            child.status = 'cancelled'
            child.decision_comment = (
                f'Auto-cancelled — prior stage #{self.pk} was denied'
            )[:5000]
            child.save(update_fields=['status', 'decision_comment'])
            child._log_audit('update',
                             f'Auto-cancelled stage {child.stage_index} '
                             f'(approval #{child.pk}) after prior stage '
                             f'#{self.pk} denied',
                             user=triggered_by_user)
            child._cancel_downstream_blocked(triggered_by_user=triggered_by_user)

    def _log_audit(self, action: str, description: str, *, user=None):
        """Phase 20 v6 helper — best-effort write to `audit.AuditLog`.
        Failures are swallowed so an audit-store outage can't block an
        approval decision."""
        try:
            from audit.models import AuditLog
            AuditLog.log(
                user=user, action=action,
                organization=self.organization,
                object_type='psa.PSAApproval', object_id=self.pk,
                object_repr=str(self),
                description=description[:500],
            )
        except Exception:
            import logging
            logging.getLogger('psa').exception('PSAApproval audit log failed')

    def history(self):
        """Return the AuditLog rows for this approval, newest-first.
        Useful on a per-approval audit page."""
        try:
            from audit.models import AuditLog
            return list(AuditLog.objects.filter(
                object_type='psa.PSAApproval',
                object_id=self.pk,
            ).order_by('-timestamp')[:200])
        except Exception:
            return []

    @classmethod
    def create_chain(cls, *, organization, kind, object_type, object_id,
                     object_repr='', requested_by=None, stages):
        """Phase 20 v3: factory that creates a multi-stage approval chain.

        ``stages`` is an ordered iterable of dicts; each dict may include
        any field on PSAApproval except parent_approval / stage_index /
        status (those are set by this method).

        Stage 1 is created as 'pending'; subsequent stages are 'blocked'
        and parented to the prior stage. Returns the list of created
        approvals in stage order.
        """
        if not stages:
            raise ValueError('Chain must have at least one stage')
        created = []
        for idx, stage_kwargs in enumerate(stages, start=1):
            kwargs = dict(stage_kwargs)
            kwargs.update({
                'organization': organization,
                'kind': kind,
                'object_type': object_type,
                'object_id': object_id,
                'object_repr': object_repr or kwargs.pop('object_repr', ''),
                'requested_by': requested_by,
                'parent_approval': created[-1] if created else None,
                'stage_index': idx,
                'status': 'pending' if idx == 1 else 'blocked',
            })
            created.append(cls.objects.create(**kwargs))
        # Phase 20 v6: log the chain creation against the FIRST stage so
        # there's a single anchor row for the chain in AuditLog.
        if created:
            created[0]._log_audit(
                'create',
                f'Created {len(created)}-stage approval chain for '
                f'{object_type}#{object_id}',
                user=requested_by,
            )
        return created


# ---------------------------------------------------------------------------
# Workstream 5 — Contracts (block hours, retainer, managed services)
# ---------------------------------------------------------------------------

def local_midnight(day):
    """The start of `day` (a date, or its ISO text on an object not read back yet) in the active timezone."""
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return timezone.make_aware(datetime.combine(day, time.min))


def _day_in_month(on, day):
    """`day` in the month of `on`, or that month's last day when it has fewer days."""
    return on.replace(day=min(day, monthrange(on.year, on.month)[1]))


class Contract(models.Model):
    """
    MSP contract with a client. Tracks an hours allowance + per-priority
    SLA overrides. The PSA SLA engine consults the active contract for
    a ticket's organization before falling back to the global queue
    SLA defaults.

    `hours_used_minutes` is derived data: the sum of the qualifying time
    entries in the contract's window (see `qualifying_time_entries`),
    recomputed by `TicketTimeEntry.save()` / delete and by
    `manage.py psa_recompute_contract_hours`.
    """
    CONTRACT_TYPES = [
        ('block_hours', 'Block of Hours'),
        ('retainer', 'Monthly Retainer'),
        ('managed_services', 'Managed Services'),
        ('per_incident', 'Per-Incident'),
    ]
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('expired', 'Expired'),
        ('cancelled', 'Cancelled'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_msp_contracts',
        help_text='MSP tenant that owns the contract',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_client_contracts',
        help_text='Client the contract is with',
    )
    name = models.CharField(max_length=200)
    contract_type = models.CharField(max_length=30, choices=CONTRACT_TYPES, default='block_hours')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')

    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True,
        help_text='Open-ended if blank')

    total_hours = models.DecimalField(max_digits=10, decimal_places=2, default=0,
        help_text='Allowance for block_hours / retainer; 0 for unlimited')
    hours_used_minutes = models.PositiveIntegerField(default=0,
        help_text='Minutes of qualifying time logged in this contract\'s '
                  'window. Recomputed from time entries; do not edit by hand.')
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0,
        help_text='Effective rate when consuming or overaging')
    overage_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0,
        help_text='Rate for hours beyond total_hours (defaults to hourly_rate when 0)')

    # --- Phase 1: rollover, auto-renew, role gates, parent linkage --------
    rollover_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text='% of unused hours that roll into the next period when this '
                  'contract auto-renews (0–100). 0 = no rollover.',
    )
    rollover_expiry_days = models.PositiveIntegerField(
        default=0,
        help_text='Days after the new period start that rolled-over hours '
                  'expire. 0 = never expire.',
    )
    rolled_over_minutes = models.PositiveIntegerField(
        default=0,
        help_text='Minutes carried over from the prior period (auto-set by '
                  'the renewal cron). Consumed before total_hours.',
    )
    rollover_expires_at = models.DateField(
        null=True, blank=True,
        help_text='Date when carried-over minutes expire (set by renewal '
                  'cron from rollover_expiry_days).',
    )
    auto_renew = models.BooleanField(
        default=False,
        help_text='When true, the renewal cron auto-creates the next period '
                  'on end_date and applies rollover/proration.',
    )
    auto_renew_period_months = models.PositiveSmallIntegerField(
        default=12,
        help_text='Length of each auto-renewed period in months.',
    )
    # --- Contract term and the e-signature rule (psa.contract_terms) ---------
    term_type = models.CharField(
        max_length=20, default='month_to_month',
        choices=[('month_to_month', 'Month-to-month'), ('annual', 'Annual (12 months)'),
                 ('multi_year', 'Multi-year'), ('fixed', 'Custom fixed term')],
        help_text='Month-to-month, annual, multi-year or a custom fixed term. Anything but month-to-month '
                  'needs the customer\'s e-signature before the contract is activated or billed.')
    term_months = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text='Length of the term in months (blank for month-to-month).')
    notice_period_days = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text='Days of written notice either party gives to end the contract.')
    legacy_terms_hash = models.CharField(
        max_length=64, blank=True, editable=False,
        help_text='Set once by the upgrade for contracts that existed before e-signatures were required: '
                  'a fingerprint of their commercial terms then. They keep billing as before while those '
                  'terms are unchanged.')

    # Phase 15 v1 (v3.17.291) — recurring billing schedule. When the
    # cadence is non-`none`, `psa_generate_recurring_invoices` cron
    # auto-generates a draft Invoice for the period on `next_billing_date`.
    BILLING_FREQUENCY_CHOICES = [
        ('none', 'No recurring billing'),
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ]
    billing_frequency = models.CharField(
        max_length=20, choices=BILLING_FREQUENCY_CHOICES, default='none',
        help_text='How often a draft Invoice is auto-generated for this '
                  'contract. Set to "none" to disable recurring billing.',
    )
    next_billing_date = models.DateField(
        null=True, blank=True,
        help_text='Next date the recurring-invoice cron should fire. '
                  'Auto-advanced after each generation.',
    )
    # Roadmap 102.17: the day of the month billing was agreed for. A month
    # without that day is billed on its last day, and the next one on this day again.
    billing_day = models.PositiveSmallIntegerField(
        null=True, blank=True, editable=False,
        help_text='Day of the month this contract is billed on. Follows the next billing date.',
    )
    recurring_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Per-period billing amount. When 0, derived from '
                  '`total_hours * hourly_rate` for retainer-style contracts.',
    )
    last_billed_at = models.DateField(
        null=True, blank=True,
        help_text='Date of the most recent recurring-invoice generation.',
    )
    # Roadmap 70.1: the accepted quote whose recurring lines this draft was
    # created from (psa.quote_contracting). One billing contract per quote.
    source_quote = models.ForeignKey(
        'Quote', on_delete=models.SET_NULL, null=True, blank=True, related_name='billing_contracts',
        help_text='Accepted quote this contract was created from, if any.')
    # Roadmap 68.2: the service plan this contract sells (pricing.ServicePlan).
    service_plan = models.ForeignKey(
        'pricing.ServicePlan', on_delete=models.SET_NULL, null=True, blank=True, related_name='contracts',
        help_text='Service plan this contract sells, if any (pricing app).')
    # Roadmap 70.1 / 70.3: terms carried from the accepted quote or the signed document.
    payment_terms_days = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text='Recurring invoices are due this many days after the invoice date. Blank = no due date.')
    inclusions = models.TextField(blank=True, help_text='What the contract includes (customer-facing).')
    exclusions = models.TextField(blank=True, help_text='What the contract excludes (customer-facing).')
    # Roadmap 70.4: bill the bundle items on each recurring invoice. Off for
    # contracts that existed before (their recurring amount may already
    # include the bundle, so turning it on would bill the bundle twice).
    bill_bundle_items = models.BooleanField(
        default=False,
        help_text='Bill each bundled service as its own line on the recurring invoice, in addition to the '
                  'recurring amount. When off, bundled services are informational only.')

    # Phase 15 v13 (v3.17.298) — subscription lifecycle. `paused_at` /
    # `paused_until` are non-null when the contract is paused; the
    # recurring-invoice cron skips paused contracts. `cancel_at_period_end`
    # flips the contract to `cancelled` after the next billing date,
    # giving the customer their full paid-up period without renewal.
    paused_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the contract was paused. Non-null = paused.',
    )
    paused_until = models.DateField(
        null=True, blank=True,
        help_text='Optional auto-resume date — `psa_advance_subscription_lifecycle` '
                  'cron clears the pause when today >= this date.',
    )
    cancel_at_period_end = models.BooleanField(
        default=False,
        help_text='When True, the contract is not billed again and the '
                  'lifecycle cron transitions it to `cancelled` on the next '
                  'billing date (the end of the paid-up period).',
    )
    # Phase 102.6: bill each period after it ends (the invoice for the
    # period starting `next_billing_date` is created on the next period's
    # start) instead of at its start.
    bill_in_arrears = models.BooleanField(
        default=False,
        help_text='Bill each period after it ends instead of in advance.',
    )
    proration_enabled = models.BooleanField(
        default=False,
        help_text='When true, mid-month start/cancel prorates the allowance '
                  'based on days active in the period.',
    )
    billable_role_codes = models.JSONField(
        default=list, blank=True,
        help_text='List of role codes whose time entries count against this '
                  'contract\'s allowance. Empty list = all roles count.',
    )
    excluded_role_codes = models.JSONField(
        default=list, blank=True,
        help_text='List of role codes whose time entries bypass this contract '
                  '(e.g. project work). Wins over billable_role_codes.',
    )
    parent_contract = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='renewals',
        help_text='Previous-period contract this one rolled forward from.',
    )

    # --- Phase 101: agreement precedence and prepaid-hour ledger -----------
    billing_priority = models.SmallIntegerField(
        default=0,
        help_text='When several agreements of a customer cover the same time, '
                  'the highest priority wins. Equal priorities need a person '
                  'to choose (the time is not counted until then).',
    )
    allow_negative_balance = models.BooleanField(
        default=False,
        help_text='Let approved time take the prepaid balance below zero '
                  'instead of becoming overage.',
    )
    low_balance_threshold_hours = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text='Warn when the prepaid balance falls to this many hours. '
                  'Blank = 20% of the hours purchased.',
    )

    # Per-priority SLA matrix overrides queue defaults.
    # Schema: {"priority_slug": {"response_minutes": int, "resolution_minutes": int}, ...}
    sla_matrix = models.JSONField(default=dict, blank=True)
    # Roadmap 93.1: working hours this contract's SLA clocks run on (beats the
    # customer's and the install default). Per-priority coverage (93.5) is
    # ContractSLACoverage.
    sla_calendar = models.ForeignKey(
        'psa.SLACalendar', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='contracts')

    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_psa_contracts',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_contracts'
        ordering = ['-start_date']
        indexes = [
            models.Index(fields=['organization', 'client_org', 'status']),
        ]

    def __str__(self):
        return f'{self.client_org.name} — {self.name} ({self.get_contract_type_display()})'

    # --- e-signature (psa.contract_terms) -------------------------------------

    @property
    def term_label(self):
        from .contract_terms import label
        return label(self.term_type, self.term_months)

    def signed_documents(self):
        """Contract documents linked to this billing contract that every
        party has signed (contracts.ContractDocument.billing_contract)."""
        try:
            from contracts.models import ContractDocument
        except Exception:  # noqa: BLE001
            return []
        if not self.pk:
            return []
        read = getattr(self, '_signed_documents_read', None)
        if read is not None:   # read for many agreements at once (preload_signed_documents)
            return list(read)
        return list(ContractDocument.objects.filter(
            billing_contract_id=self.pk, status=ContractDocument.SIGNED,
            current_version__completed_at__isnull=False).select_related('current_version')
            .order_by('-signed_at', '-pk'))

    @staticmethod
    def preload_signed_documents(contracts):
        """Read signed_documents() of many agreements in one query (same
        filter, and the same '-signed_at, -pk' order within each agreement),
        for a read-only pass such as the Ready for Billing queue."""
        try:
            from contracts.models import ContractDocument
        except Exception:  # noqa: BLE001
            return
        contracts = [c for c in contracts if c.pk]
        if not contracts:
            return
        by_pk = {c.pk: [] for c in contracts}
        for doc in (ContractDocument.objects.filter(
                billing_contract_id__in=list(by_pk), status=ContractDocument.SIGNED,
                current_version__completed_at__isnull=False).select_related('current_version')
                .order_by('billing_contract_id', '-signed_at', '-pk')):
            by_pk[doc.billing_contract_id].append(doc)
        for c in contracts:
            c._signed_documents_read = by_pk[c.pk]

    def document_mismatch(self, document) -> str:
        """'' when this billing contract carries the commercial terms the
        customer signed in `document` (its frozen, signed version); otherwise
        what differs. A change after signing needs a new signature."""
        from decimal import Decimal as _D
        from .contract_terms import DOC_TO_BILLING_FREQUENCY, normalize
        v = document.current_version
        content = (v.content if v is not None else None) or {}
        terms = content.get('terms') or {}
        signed_type, signed_months = normalize(terms.get('term_type') or 'month_to_month',
                                               terms.get('duration_months'))
        own_type, own_months = normalize(self.term_type, self.term_months)
        diffs = []
        if self.client_org_id != (content.get('client') or {}).get('id'):
            diffs.append('customer')
        if (signed_type, signed_months) != (own_type, own_months):
            diffs.append('term')
        freq = DOC_TO_BILLING_FREQUENCY.get(terms.get('billing_frequency'), 'none')
        if freq != self.billing_frequency:
            diffs.append('billing frequency')
        try:
            signed_recurring = _D(str(((content.get('totals') or {}).get('recurring') or {}).get('total') or '0'))
        except Exception:  # noqa: BLE001
            signed_recurring = _D('0')
        if signed_recurring.quantize(_D('0.01')) != self.effective_recurring_amount.quantize(_D('0.01')):
            diffs.append('recurring amount')
        if bool(terms.get('auto_renew')) != bool(self.auto_renew):
            diffs.append('auto-renewal')
        return ', '.join(diffs)

    def esign_status(self, _depth=0, for_billing=False) -> dict:
        """Whether this contract may be activated and billed.

        {required, satisfied, basis, document, message}. `basis` is one of
        not_required (month-to-month and the exemption is on), signed (a
        signed contract document with these exact commercial terms), renewal
        (an automatic renewal of a contract that is itself satisfied, on the
        same terms), legacy (existed before the rule, terms unchanged) or ''.

        `for_billing`: billing an already-active month-to-month contract is
        never blocked, so switching the month-to-month exemption off in
        Settings → Billing gates new activations only and never stops
        billing that was running.
        """
        from .contract_terms import MONTH_TO_MONTH, requires_signature, terms_hash
        required = requires_signature(self.term_type)
        if for_billing and self.term_type == MONTH_TO_MONTH:
            required = False
        out = {'required': required, 'satisfied': False, 'basis': '',
               'document': None, 'message': ''}
        if not out['required']:
            out.update(satisfied=True, basis='not_required')
            return out
        # Billing the bundle (70.4) is not part of the legacy fingerprint, so a
        # legacy contract with it switched on needs a signature.
        if (self.legacy_terms_hash and self.legacy_terms_hash == terms_hash(self)
                and not self.bill_bundle_items):
            out.update(satisfied=True, basis='legacy',
                       message='Created before e-signatures were required; its terms are unchanged.')
            return out
        mismatches = []
        for doc in self.signed_documents():
            diff = self.document_mismatch(doc)
            if not diff:
                out.update(satisfied=True, basis='signed', document=doc,
                           message=f'Signed by the customer ({doc.reference}).')
                return out
            mismatches.append(f'{doc.reference} differs in {diff}')
        parent = self.parent_contract if self.parent_contract_id else None
        if (parent is not None and _depth < 50 and terms_hash(parent) == terms_hash(self)
                and parent.bundle_terms_key() == self.bundle_terms_key()):
            ps = parent.esign_status(_depth + 1, for_billing=for_billing)
            if ps['satisfied']:
                out.update(satisfied=True, basis='renewal', document=ps['document'],
                           message='Automatic renewal of an accepted contract on the same terms.')
                return out
        if mismatches:
            out['message'] = ('The billing terms no longer match what the customer signed ('
                              + '; '.join(mismatches) + '). Send an amendment for e-signature.')
        else:
            out['message'] = (f'A {self.term_label.lower()} contract needs the customer\'s e-signature before it '
                              'is activated or billed. Send the agreement from Contracts and create or link '
                              'this billing contract once it is signed.')
        return out

    def require_esign(self, action='activated'):
        st = self.esign_status(for_billing=(action == 'billed'))
        if not st['satisfied']:
            from .contract_terms import ESignatureRequired
            raise ESignatureRequired(f'Contract "{self.name}" cannot be {action}: {st["message"]}')
        return st

    def save(self, *args, **kwargs):
        # Activation needs a completed e-signature unless the term is exempt
        # (psa.contract_terms). Checked on every path that saves the model —
        # forms, admin, management commands, services.
        if self.status == 'active':
            was_active = bool(self.pk) and type(self).objects.filter(pk=self.pk, status='active').exists()
            if not was_active:
                self.require_esign('activated')
        if self._follow_billing_day() and kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = {*kwargs['update_fields'], 'billing_day'}
        super().save(*args, **kwargs)

    def _follow_billing_day(self):
        """Keep `billing_day` in step with a next billing date someone set
        (102.17). True when it changed. A date that is the billing day of its
        month, or the last day of a month without it, changes nothing."""
        nxt = self.next_billing_date
        if not isinstance(nxt, date):
            return False
        day = self.billing_day
        if day is None and self._state.adding and isinstance(self.start_date, date):
            day = self.start_date.day      # starts on the 31st, first billed 28 February
        if day is None or _day_in_month(nxt, day) != nxt:
            day = nxt.day
        changed, self.billing_day = day != self.billing_day, day
        return changed

    @property
    def hours_used(self):
        return round(self.hours_used_minutes / 60.0, 2)

    @property
    def hours_remaining(self):
        if not self.total_hours:
            return None  # unlimited
        return max(0, float(self.total_hours) - self.hours_used)

    @property
    def is_currently_active(self):
        if self.status != 'active':
            return False
        today = timezone.localdate()
        if self.start_date and self.start_date > today:
            return False
        if self.end_date and self.end_date < today:
            return False
        return True

    @property
    def effective_recurring_amount(self):
        """Phase 15 v1 (v3.17.291): the dollar amount for this billing
        period. If `recurring_amount` is set explicitly, use that;
        otherwise fall back to `total_hours * hourly_rate` for
        retainer/managed-services contracts.

        Roadmap 70.4: with `bill_bundle_items` on, the bundled services billed
        every period are added (`bundle_period_total`)."""
        amount = self.base_recurring_amount
        if self.bill_bundle_items and self.pk:
            amount += self.bundle_period_total()
        return amount

    @property
    def base_recurring_amount(self):
        """The period fee without bundled services: `recurring_amount`, else
        `total_hours * hourly_rate`. With `bill_bundle_items` on and no
        recurring amount the bundle lines ARE the fee, so the hours x rate
        fallback does not apply (it would bill the hours on top)."""
        from decimal import Decimal as _D, ROUND_HALF_UP
        if self.recurring_amount and self.recurring_amount > 0:
            return _D(str(self.recurring_amount))
        if self.bill_bundle_items:
            return _D('0')
        if self.total_hours and self.hourly_rate:
            return (_D(str(self.total_hours)) * _D(str(self.hourly_rate))).quantize(
                _D('0.01'), rounding=ROUND_HALF_UP)
        return _D('0')

    def billing_due_on(self, period_start):
        """Phase 102.6: the date the period starting `period_start` is
        invoiced: its start (in advance), or the next period's start for an
        agreement billed in arrears."""
        if period_start is None or not self.bill_in_arrears:
            return period_start
        return self.next_period_start(period_start)

    def billing_periods_due(self, today, limit=1000):
        """Billing periods whose invoice date has come: 1 for an agreement in
        its current period, more when whole periods were missed."""
        due, nxt = 0, self.next_billing_date
        while nxt is not None and due < limit:
            on = self.billing_due_on(nxt)
            if on is None or on > today:
                break
            due += 1
            nxt = self.next_period_start(nxt)
        return due

    # --- Roadmap 70.4: billing bundled services ------------------------------

    PERIOD_MONTHS = {'monthly': 1, 'quarterly': 3, 'yearly': 12}

    def _months_since_start(self, on_date):
        anchor = self.start_date or on_date
        return (on_date.year - anchor.year) * 12 + (on_date.month - anchor.month)

    def bundle_billing_plan(self, on_date):
        """[(bundle item, multiplier)] of the recurring bundle items billed in
        the period starting `on_date`, under this contract's frequency.

        * an item billed as often as the contract: x1;
        * a shorter item (monthly on a quarterly contract): x3 (whole months,
          exact);
        * a longer item (yearly on a monthly contract): x1 in the periods on
          its anniversary from the contract start, otherwise not billed.
        One-time items are not here (see `unbilled_one_time_items`)."""
        from decimal import Decimal as _D
        months = self.PERIOD_MONTHS.get(self.billing_frequency)
        if not months or not self.pk:
            return []
        out = []
        for b in self.bundle_items.all():
            item_months = self.PERIOD_MONTHS.get(b.recurring_period)
            if not item_months:
                continue
            if item_months <= months:
                if months % item_months:
                    continue
                out.append((b, _D(months // item_months)))
            elif self._months_since_start(on_date) % item_months == 0:
                out.append((b, _D(1)))
        return out

    def bundle_period_total(self):
        """Per-period amount of the bundle items billed EVERY period (items
        with a longer period than the contract are billed on anniversaries
        and are not part of the regular period amount)."""
        from decimal import Decimal as _D, ROUND_HALF_UP
        months = self.PERIOD_MONTHS.get(self.billing_frequency)
        if not months or not self.pk:
            return _D('0')
        total = _D('0')
        for b in self.bundle_items.all():
            item_months = self.PERIOD_MONTHS.get(b.recurring_period)
            if not item_months or item_months > months or months % item_months:
                continue
            total += (_D(str(b.quantity or 0)) * _D(str(b.unit_price or 0))
                      * _D(months // item_months)).quantize(_D('0.01'), rounding=ROUND_HALF_UP)
        return total

    def unbilled_one_time_items(self):
        """One-time bundle items not yet on a live invoice (void releases)."""
        if not self.pk:
            return []
        from psa.billing.billed import live_lines
        billed = set(live_lines('contract').filter(source_id__startswith='bundle:')
                     .values_list('source_id', flat=True))
        return [b for b in self.bundle_items.filter(recurring_period='one_time')
                if f'bundle:{b.pk}' not in billed]

    def bundle_period_lines(self, on_date, proration=1.0):
        """InvoiceLineItem field dicts for the bundled services of the period
        starting `on_date`. [] unless `bill_bundle_items` is on. Recurring
        items are prorated with the base fee; one-time items are billed once
        (the first period after they were added) and never prorated."""
        from decimal import Decimal as _D, ROUND_HALF_UP
        if not self.bill_bundle_items:
            return []
        cent = _D('0.01')
        lines = []

        def snap(b):
            return {'price_book_item_id': b.price_book_item_id, 'unit_cost': b.unit_cost,
                    'list_price_snapshot': b.list_price_snapshot, 'price_source': b.price_source,
                    'price_resolved_at': b.price_resolved_at}

        for b, mult in self.bundle_billing_plan(on_date):
            qty = _D(str(b.quantity or 0)) * mult
            price = _D(str(b.unit_price or 0))
            if qty <= 0 or price == 0:
                continue
            unit = f' {b.unit_label}' if b.unit_label else ''
            descr = f'{b.name} — {b.quantity}{unit}'
            if mult != 1:
                descr += f' × {mult} {b.get_recurring_period_display().lower()} periods'
            row = {'source': 'contract', 'source_id': f'bundle:{b.pk}', **snap(b)}
            if proration < 1.0:
                amount = (qty * price * _D(str(proration))).quantize(cent, rounding=ROUND_HALF_UP)
                if amount <= 0:
                    continue
                row.update(description=f'{descr} (prorated {proration:.2%})'[:300], quantity=_D('1'),
                           unit_price=amount)
            else:
                row.update(description=descr[:300], quantity=qty, unit_price=price)
            lines.append(row)
        for b in self.unbilled_one_time_items():
            if (b.quantity or 0) <= 0 or (b.unit_price or 0) == 0:
                continue
            unit = f' {b.unit_label}' if b.unit_label else ''
            lines.append({'description': f'{b.name} — one-time, {b.quantity}{unit}'[:300],
                          'quantity': _D(str(b.quantity)), 'unit_price': _D(str(b.unit_price)),
                          'source': 'contract', 'source_id': f'bundle:{b.pk}', **snap(b)})
        return lines

    def bundle_terms_key(self):
        """What the bundle bills, for comparing a renewal with its parent."""
        if not self.bill_bundle_items or not self.pk:
            return ()
        return tuple(sorted((b.name, f'{b.quantity:.2f}', f'{b.unit_price:.2f}', b.recurring_period)
                            for b in self.bundle_items.exclude(recurring_period='one_time')))

    def next_period_start(self, period_start, frequency=None):
        """The start of the billing period after the one starting
        `period_start`, on this contract's billing day: 31 January, 28
        February, 31 March (102.17). None without recurring billing."""
        nxt = Contract._advance_billing(period_start, frequency or self.billing_frequency)
        day = self.billing_day
        if nxt is None or not day or _day_in_month(period_start, day) != period_start:
            return nxt
        return _day_in_month(nxt, day)

    @staticmethod
    def _advance_billing(date_in, frequency: str):
        from dateutil.relativedelta import relativedelta as _rd
        if frequency == 'monthly':
            return date_in + _rd(months=1)
        if frequency == 'quarterly':
            return date_in + _rd(months=3)
        if frequency == 'yearly':
            return date_in + _rd(years=1)
        return None  # 'none' — billing disabled

    def _proration_factor(self, period_start, frequency: str):
        """Share of the billing period starting `period_start` that the
        contract is active, when `proration_enabled=True`; 1.0 otherwise.

        - Start (Phase 15 v4, v3.17.293): on the first invoice
          (last_billed_at is None) of a contract that started mid-period,
          the period counts from `start_date`.
        - End (1.5, v3.17.828): a contract whose `end_date` falls inside the
          period counts up to and including `end_date` (the contract is
          active on its end date, as the recurring generator's
          `end_date >= today` filter has it). A period that starts after
          `end_date` gets 0.

        Factor = active days / days in the period, between 0 and 1. An
        `end_date` set after a period was already billed in full is not
        credited here.
        """
        from datetime import timedelta as _td
        if not self.proration_enabled:
            return 1.0
        # The period is [period_start, period_end)
        period_end = self.next_period_start(period_start, frequency)
        if period_end is None:
            return 1.0
        active_start, active_end = period_start, period_end
        if not self.last_billed_at and self.start_date and self.start_date > period_start:
            active_start = self.start_date
        if self.end_date and self.end_date + _td(days=1) < period_end:
            active_end = max(period_start, self.end_date + _td(days=1))
        if (active_start, active_end) == (period_start, period_end):
            return 1.0
        total_days = (period_end - period_start).days
        if total_days <= 0:
            return 1.0
        active_days = (active_end - active_start).days
        return max(0.0, min(1.0, active_days / total_days))

    def generate_invoice(self, *, on_date=None, user=None):
        """Phase 15 v1 (v3.17.291) + v2 (v3.17.292) + v4 (v3.17.293):
        create a draft Invoice for this contract's current billing
        period. Returns the new invoice (or None when billing is
        disabled AND no usage-based meters have positive quantity).
        Includes:

        - Base recurring line item, prorated when proration_enabled
          and this is the first invoice for a mid-period start
        - One line item per active `ContractMeter` with
          `current_quantity > 0` (NOT prorated — usage is what it is)

        After successful generation the meters' `current_quantity` is
        zeroed and both the meters' and this contract's `last_billed_at`
        are stamped.

        The contract stamp used to be the caller's job, and
        `psa_generate_recurring_invoices` — the only caller — did it inside
        the same transaction, so the field was correct in practice. It was
        correct only because there was one caller: a second one, a "bill this
        now" button say, would have skipped it silently, and
        `_proration_factor` reads that field to decide whether to prorate. The
        method now stamps what it is responsible for, the way it already does
        for meters.
        """
        from datetime import timedelta as _td
        if self.billing_frequency == 'none':
            return None
        on_date = on_date or timezone.localdate()
        # A contract that needs the customer's e-signature is never billed
        # without one (psa.contract_terms). Raises ESignatureRequired.
        self.require_esign('billed')

        # v3.17.564 — do not bill the same period twice.
        #
        # Previously this method created an Invoice unconditionally, and the
        # daily generator relied on advancing `next_billing_date` afterwards to
        # stay idempotent. Those are two separate writes: anything that
        # interrupted the run in between left the invoice committed and the
        # cursor unmoved, and the next run billed the customer again. A manual
        # re-run did the same thing with no interruption needed.
        #
        # Returning the existing invoice rather than raising keeps the caller's
        # retry path working: a re-run reports the invoice it already made
        # instead of failing or duplicating. `Project.generate_invoice` has
        # guarded this way since it was written; this brings the contract path
        # in line.
        existing = Invoice.objects.filter(
            source_contract=self, billing_period_start=on_date,
            is_credit_memo=False).first()
        if existing is not None:
            return existing

        # v3.17.600 — a contract flagged cancel-at-period-end is paid up to
        # `next_billing_date` and is cancelled on that date by
        # `psa_advance_subscription_lifecycle`; nothing from that date on is
        # billed, whoever the caller is.
        # Phase 102.6: billed in arrears, the period starting
        # `next_billing_date` is the one the customer is in (or just
        # finished); it is billed once it ends, then the agreement is
        # cancelled (psa_generate_recurring_invoices).
        if (self.cancel_at_period_end and self.next_billing_date and not self.bill_in_arrears
                and on_date >= self.next_billing_date):
            return None

        lines = self.recurring_period_lines(on_date)
        if not lines:
            return None

        # The lookup above is check-then-act; two concurrent runs can both
        # pass it. The unique contract_period_key (and, where supported, the
        # conditional constraint) stops the second insert — treat that as
        # "already generated" and return the winner's invoice. A savepoint so
        # an outer transaction (the recurring generator's) is not poisoned.
        try:
            with transaction.atomic():
                inv = Invoice.objects.create(
                    organization=self.organization,
                    client_org=self.client_org,
                    title=f'{self.name} — {self.get_billing_frequency_display()} {on_date:%Y-%m}'
                          + (' (in arrears)' if self.bill_in_arrears else ''),
                    invoice_date=self.billing_due_on(on_date) or on_date,
                    billing_period_start=on_date,
                    currency='USD',
                    source_contract=self,
                    created_by=user,
                    # Roadmap 70.1: payment terms carried from the quote.
                    due_date=(on_date + _td(days=self.payment_terms_days)
                              if self.payment_terms_days is not None else None),
                )
        except IntegrityError:
            existing = Invoice.objects.filter(
                source_contract=self, billing_period_start=on_date,
                is_credit_memo=False).first()
            if existing is not None:
                return existing
            raise
        for line in lines:
            InvoiceLineItem.objects.create(invoice=inv, **line)
        inv.recompute_totals()
        self.mark_period_billed(on_date)
        return inv

    def recurring_period_lines(self, on_date):
        """InvoiceLineItem field dicts for the billing period starting
        `on_date`: the base recurring line (prorated when applicable) and
        one line per active meter with usage. [] when there is nothing to
        bill. Read-only; shared by `generate_invoice` and the consolidated
        invoice (psa.billing.consolidated, Phase 102.4) so the period fee is
        priced one way."""
        from decimal import Decimal as _D, ROUND_HALF_UP
        amount = self.base_recurring_amount
        usage = self.usage_line_items()
        # Phase 15 v4: prorate the base amount when applicable
        proration = self._proration_factor(on_date, self.billing_frequency)
        # Roadmap 70.4: bundled services (only with bill_bundle_items on).
        bundle = self.bundle_period_lines(on_date, proration)
        if amount <= 0 and not usage and not bundle:
            return []
        prorated_amount = (_D(str(amount)) * _D(str(proration))).quantize(
            _D('0.01'), rounding=ROUND_HALF_UP)
        lines = []
        if prorated_amount > 0:
            descr = (f'{self.get_contract_type_display()} — '
                     f'{self.get_billing_frequency_display()} period '
                     f'{on_date:%Y-%m-%d}')
            if proration < 1.0:
                descr += f' (prorated {proration:.2%})'
            lines.append({'description': descr, 'quantity': 1, 'unit_price': prorated_amount,
                          'source': 'contract', 'source_id': str(self.pk)})
        # Phase 15 v2: usage-based line items
        for u in usage:
            lines.append({'description': u['description'][:300], 'quantity': u['quantity'],
                          'unit_price': u['unit_price'], 'source': 'contract',
                          'source_id': f'meter:{u["meter_id"]}'})
        lines.extend(bundle)
        self._attach_provenance(lines, on_date, proration)
        return lines

    def _attach_provenance(self, lines, on_date, proration):
        """Phase 102.10: each recurring line records where it came from (the
        agreement and period, the usage count with its source and when it
        was read, the bundled line's quantity) on the invoice line, so the
        invoice still shows it after the meter is reset or the agreement
        changes. Read-only."""
        from psa.billing import integrity
        meter_ids, bundle_ids = [], []
        for ln in lines:
            sid = str(ln.get('source_id', ''))
            if sid.startswith('meter:'):
                meter_ids.append(int(sid.split(':', 1)[1]))
            elif sid.startswith('bundle:'):
                bundle_ids.append(int(sid.split(':', 1)[1]))
        meters = {m.pk: m for m in ContractMeter.objects.filter(pk__in=meter_ids)} if meter_ids else {}
        bundles = {b.pk: b for b in ContractBundleItem.objects.filter(pk__in=bundle_ids)} if bundle_ids else {}
        for ln in lines:
            if ln.get('provenance'):
                continue
            sid = str(ln.get('source_id', ''))
            if sid.startswith('meter:') and int(sid.split(':', 1)[1]) in meters:
                ln['provenance'] = integrity.meter_snapshot(meters[int(sid.split(':', 1)[1])], ln['quantity'])
            elif sid.startswith('bundle:') and int(sid.split(':', 1)[1]) in bundles:
                ln['provenance'] = integrity.bundle_snapshot(bundles[int(sid.split(':', 1)[1])])
            else:
                ln['provenance'] = integrity.contract_snapshot(self, on_date, proration)

    def mark_period_billed(self, on_date):
        """After the period's lines are on an invoice: reset the meters that
        were billed and stamp `last_billed_at`."""
        # Reset meter counters after billing them
        from django.utils import timezone as _tz
        for meter in self.meters.filter(is_active=True):
            if (meter.current_quantity or 0) > 0:
                meter.current_quantity = 0
                meter.last_billed_at = _tz.now()
                meter.save(update_fields=['current_quantity',
                                            'last_billed_at', 'updated_at'])

        # Stamped here rather than left to the caller. Safe to do after the
        # fact: `_proration_factor` has already read the pre-billing value,
        # so this cannot change the amount just invoiced.
        #
        # `psa_generate_recurring_invoices` overwrites this with its run date
        # immediately afterwards in the same transaction, which differs from
        # `on_date` when it is catching up on missed periods. Both are true
        # statements about recent billing and the field's only reader,
        # `_proration_factor`, tests it for None rather than reading the date,
        # so the cron's value is left to win rather than churn a field whose
        # help_text calls it the generation date.
        self.last_billed_at = on_date
        self.save(update_fields=['last_billed_at', 'updated_at'])

    def pause(self, *, until=None):
        """Phase 15 v13 (v3.17.298): pause the contract. The recurring-
        invoice cron skips paused contracts. `until` (optional Date)
        gates auto-resume by `psa_advance_subscription_lifecycle`."""
        from django.utils import timezone as _tz
        if self.paused_at:
            return False  # already paused
        self.paused_at = _tz.now()
        self.paused_until = until
        self.save(update_fields=['paused_at', 'paused_until', 'updated_at'])
        return True

    def resume(self):
        """Phase 15 v13 (v3.17.298): resume a paused contract. Idempotent
        — returns False if not paused."""
        if not self.paused_at:
            return False
        self.paused_at = None
        self.paused_until = None
        self.save(update_fields=['paused_at', 'paused_until', 'updated_at'])
        return True

    def cancel_at_end_of_period(self):
        """Phase 15 v13 (v3.17.298): flag for auto-cancel at the next
        billing date. Customer keeps the paid-up period."""
        self.cancel_at_period_end = True
        self.save(update_fields=['cancel_at_period_end', 'updated_at'])

    def usage_line_items(self):
        """Phase 15 v2 (v3.17.292): generate one InvoiceLineItem-spec
        dict per active ContractMeter for this contract — used by
        `generate_invoice()` to add usage-based line items alongside
        the base recurring amount."""
        from decimal import Decimal as _D
        out = []
        for meter in self.meters.filter(is_active=True):
            counted = _D(str(meter.current_quantity or 0))
            qty = meter.billable_quantity(counted)
            if qty <= 0:
                continue
            terms = ''
            if qty != counted:
                terms = f' (counted {counted:g}; {meter.included_quantity:g} included, minimum {meter.minimum_quantity:g})'
            out.append({
                'description': f'{meter.name} ({meter.get_unit_display()}) — '
                               f'{qty:g} × ${meter.unit_price}{terms}',
                'quantity': qty,
                'unit_price': meter.unit_price,
                'meter_id': meter.pk,
            })
        return out

    @classmethod
    def for_ticket(cls, ticket):
        """Return the active contract for a ticket's client (None if none)."""
        if not ticket or not ticket.organization_id:
            return None
        today = timezone.localdate()

        def read():
            return cls.objects.filter(
                client_org=ticket.organization,
                status='active',
                start_date__lte=today,
            ).filter(
                models.Q(end_date__isnull=True) | models.Q(end_date__gte=today)
            ).first()
        # Read once per request (the ticket page asks twice); a save in the
        # psa app drops it (tech_access.request_cache).
        from tech_access import request_cache
        return request_cache.memo(('contract_for_ticket', ticket.organization_id, today), read)

    # ----- Phase 1 helpers -------------------------------------------------

    def effective_total_minutes(self):
        """Allowance + un-expired rolled-over minutes (in minutes)."""
        base = int(float(self.total_hours or 0) * 60)
        rolled = self.rolled_over_minutes or 0
        if self.rollover_expires_at and timezone.localdate() > self.rollover_expires_at:
            rolled = 0
        return base + rolled

    # Contract types whose recurring fee covers ticket time outright when no
    # hours allowance is set (see Ticket.uninvoiced_billing_lines).
    FLAT_FEE_TYPES = ('managed_services', 'retainer')

    def overage_minutes_invoiced(self):
        """Minutes of time already billed as overage against this contract.

        Counts priced `source='time'` lines on live (not void, not credit
        memo) invoices raised against this contract. Zero-priced lines are
        time the allowance covered, so they are not overage. Used by
        `Ticket.uninvoiced_billing_lines` so overage billed on one ticket's
        invoice is not billed again on the next.
        """
        from decimal import Decimal
        qtys = (InvoiceLineItem.objects
                .filter(invoice__source_contract=self, source='time',
                        unit_price__gt=0)
                .exclude(invoice__status='void')
                .exclude(invoice__is_credit_memo=True)
                .values_list('quantity', flat=True))
        hours = sum((Decimal(str(q or 0)) for q in qtys), Decimal('0'))
        return int((hours * 60).to_integral_value())

    def effective_hours_remaining(self):
        """Hours remaining after considering rollover + expiry. None=unlimited."""
        if not self.total_hours and not self.rolled_over_minutes:
            return None
        avail = self.effective_total_minutes() - (self.hours_used_minutes or 0)
        return round(max(0, avail) / 60.0, 2)

    @property
    def prepaid(self):
        """Prepaid-hour balance from the ledger (Phase 101), for display.

        `psa.billing.ledger.PrepaidSummary`: purchased / used / remaining
        hours of the blocks valid today (the current cycle for a retainer
        billed per cycle), `unlimited` when the contract has no allowance,
        `tracked=False` when the contract has no ledger yet (the figures then
        come from the old counter). Invoicing does not read this yet."""
        cached = getattr(self, '_prepaid_summary', None)
        if cached is None:
            from psa.billing import ledger
            cached = ledger.summary(self)
            self._prepaid_summary = cached
        return cached

    def is_role_billable(self, role_code: str) -> bool:
        """
        Decide whether a time entry from a tech with `role_code` should count
        against this contract.

        Excluded list wins over included; an empty included list means "all".
        Role codes are user-supplied tags (e.g. "T1", "T2", "T3", "project")
        — they're not modelled as a foreign key on purpose, so MSPs can carve
        their own tiers without schema churn.
        """
        if role_code in (self.excluded_role_codes or []):
            return False
        included = self.billable_role_codes or []
        if not included:
            return True
        return role_code in included

    # ----- hour usage (v3.17.600) -----------------------------------------

    def qualifying_time_entries(self):
        """Time entries that consume this contract's allowance.

        An entry qualifies when it is:
          - on a ticket of this contract's client (`ticket.organization`),
          - stopped (`ended_at` set) with a positive duration,
          - billable (`is_billable=True`),
          - started inside the contract window (`start_date`..`end_date`,
            open-ended when `end_date` is blank; dates in the active
            timezone), and
          - allowed by the role gates (`is_role_billable`): an entry whose
            `role_code` is in `excluded_role_codes` never counts; when
            `billable_role_codes` is non-empty, a tagged entry counts only
            if its code is listed.

        Untagged entries (blank `role_code`) count. Role codes were added to
        time entries in v3.17.600; before that no entry carried one, so
        excluding untagged entries whenever a billable list is set would zero
        the usage of every contract that already has one.
        """
        qs = TicketTimeEntry.objects.filter(
            ticket__organization_id=self.client_org_id,
            ended_at__isnull=False,
            duration_minutes__gt=0,
            is_billable=True,
        )
        # A range, not started_at__date: that is converted row by row.
        if self.start_date:
            qs = qs.filter(started_at__gte=local_midnight(self.start_date))
        if self.end_date:
            qs = qs.filter(started_at__lt=local_midnight(self.end_date + timedelta(days=1)))
        excluded = [c for c in (self.excluded_role_codes or []) if c]
        if excluded:
            qs = qs.exclude(role_code__in=excluded)
        included = [c for c in (self.billable_role_codes or []) if c]
        if included:
            qs = qs.filter(models.Q(role_code='') | models.Q(role_code__in=included))
        return qs

    def compute_hours_used_minutes(self) -> int:
        total = self.qualifying_time_entries().aggregate(
            m=models.Sum('duration_minutes'))['m']
        return int(total or 0)

    def recompute_hours_used(self) -> int:
        """Recompute `hours_used_minutes` from the time entries and store it.

        Written with a queryset update so it cannot clobber (or be clobbered
        by) a concurrent save of the contract's other fields. Returns the
        new value."""
        minutes = self.compute_hours_used_minutes()
        Contract.objects.filter(pk=self.pk).update(hours_used_minutes=minutes)
        self.hours_used_minutes = minutes
        return minutes

    @classmethod
    def contracts_covering(cls, client_org_id, on_date):
        """Contracts (any status) for this client whose window contains
        `on_date` — the ones a time entry on that date can count toward."""
        return cls.objects.filter(
            client_org_id=client_org_id, start_date__lte=on_date,
        ).filter(models.Q(end_date__isnull=True) | models.Q(end_date__gte=on_date))

    @classmethod
    def recompute_for_time_entry_scopes(cls, scopes):
        """Recompute every contract a time entry at `(ticket_id, started_at)`
        could count toward, for each scope given. Unknown tickets (e.g.
        mid-cascade delete) are skipped."""
        seen = set()
        for ticket_id, started_at in scopes:
            if not ticket_id or not started_at:
                continue
            org_id = (Ticket.objects.filter(pk=ticket_id)
                      .values_list('organization_id', flat=True).first())
            if not org_id:
                continue
            # started_at may arrive as a plain date from callers that
            # haven't been through the DateTimeField's conversion yet.
            from datetime import datetime as _datetime
            if not isinstance(started_at, _datetime):
                on_date = started_at
            elif timezone.is_aware(started_at):
                on_date = timezone.localtime(started_at).date()
            else:
                on_date = started_at.date()
            for contract in cls.contracts_covering(org_id, on_date):
                if contract.pk in seen:
                    continue
                seen.add(contract.pk)
                contract.recompute_hours_used()

    def bundled_subtotal(self):
        """Sum of the bundle items' line totals, each rounded to the cent
        half-up as billing rounds it (153.32; it summed unrounded products, so
        the page could show a subtotal a cent off its own lines)."""
        from decimal import Decimal
        total = Decimal('0.00')
        for it in self.bundle_items.all():
            total += it.line_total
        return total

    def profitability_snapshot(self):
        """
        Operational profitability estimate for the contract window, from
        the contract's terms ("contract-terms estimate"; not billed revenue,
        which is `billed_revenue` here — see reports.financials).

        Revenue = bundled subtotal + allowance hours × hourly_rate + overage
        hours × overage_rate (approximated from the contract's terms, not
        from invoices). Cost = each qualifying time entry × the technician's
        cost rate on the day of the work (`reports.costing`: entry snapshot,
        else effective-dated TechCostRate, else unknown — never an assumed
        share of the bill rate).

        When any hour has no cost rate, `cost` is the known part only,
        `is_complete` is False and `margin` / `margin_pct` are None.
        """
        from decimal import Decimal
        from reports.costing import LaborTally, RateBook, entry_hours, margin_fields

        bundled = self.bundled_subtotal()
        # Phase 101.4: allowance contracts count approved time from the
        # prepaid-hour ledger (covered + overage); others the old counter.
        from psa.billing.ledger import totals as _ledger_totals
        lt = _ledger_totals(self)
        if lt is not None:
            hours_used = (lt['consumed'] + lt['overage']).quantize(Decimal('0.01'))
        else:
            hours_used = Decimal(str(self.hours_used or 0))
        billed_hours = min(hours_used, self.total_hours or hours_used)
        overage_hours = max(Decimal('0'), hours_used - (self.total_hours or hours_used))
        revenue = (
            bundled
            + billed_hours * (self.hourly_rate or Decimal('0'))
            + overage_hours * ((self.overage_rate or self.hourly_rate) or Decimal('0'))
        )

        book = RateBook()
        tally = LaborTally()
        for entry in self.qualifying_time_entries().select_related('user', 'ticket'):
            tally.add_cost(entry_hours(entry), book.entry_cost_rate(entry))
        cost_fields = tally.cost_fields()
        out = {
            'revenue': float(revenue),
            'cost': cost_fields['cost'],
            'hours_used': float(hours_used),
            'overage_hours': float(overage_hours),
            'unknown_cost_hours': cost_fields['unknown_cost_hours'],
            'unknown_cost_entries': cost_fields['unknown_cost_entries'],
        }
        out.update(margin_fields(out['revenue'], out['cost'],
                                 cost_complete=tally.cost_complete))
        # Phase 102.7: what was actually billed from the contract over its
        # window, under the one billed-revenue definition (reports.financials),
        # so the terms estimate above is never read as revenue.
        from datetime import date as _date
        from reports.financials import contract_billed
        since = self.start_date or _date(2000, 1, 1)
        until = max(self.end_date or timezone.localdate(), timezone.localdate())
        out['billed_revenue'] = float(contract_billed(self, since, until))
        out['billed_since'] = self.start_date
        return out


class ContractMeter(models.Model):
    """Phase 15 v2 (v3.17.292): usage-based billing meter attached to a
    Contract. Common patterns:
      - Per-seat (M365 / VOIP / RMM): `unit='seat'`, increment when a
        new user is provisioned.
      - Per-device (RMM agents, network ports): `unit='device'`.
      - Per-GB (backup storage, log archive): `unit='gb'`, increment by
        actual usage from monitoring.

    `current_quantity` accumulates between billings. After
    `Contract.generate_invoice()` adds the meter as a line item, the
    counter resets to 0 and `last_billed_at` is stamped.
    """
    UNIT_CHOICES = [
        ('seat', 'Seat / user'),
        ('device', 'Device / endpoint'),
        ('gb', 'GB (storage / bandwidth)'),
        ('hour', 'Hour'),
        ('item', 'Generic item'),
    ]

    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE,
        related_name='meters',
    )
    name = models.CharField(max_length=200)
    unit = models.CharField(max_length=20, choices=UNIT_CHOICES, default='seat')
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    current_quantity = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Accumulated since last billing. Reset after invoice generation.',
    )
    # Phase 102.12: where the count comes from and when it was last read.
    # A count older than Settings -> Billing "Count is stale after" is
    # flagged before billing (psa.billing.integrity); the invoice line keeps
    # both as they were when it was written.
    count_source = models.CharField(
        max_length=20, default='manual',
        choices=[('manual', 'Entered by hand'), ('rmm', 'RMM device sync'), ('mdm', 'MDM device sync'),
                 ('psa', 'PSA sync'), ('directory', 'Directory / user sync'), ('import', 'Import'),
                 ('api', 'API'), ('backup', 'Backup system sync'), ('license', 'Licence sync'),
                 ('inventory', 'Endpoint inventory (RMM, MDM and backup)')],
        help_text='Where the count comes from.')
    count_as_of = models.DateTimeField(
        null=True, blank=True, help_text='When the count was last read from its source (or entered).')
    is_active = models.BooleanField(default=True)
    last_billed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    # 92.2/92.4: what the count is checked against. 'manual' meters are
    # counted by hand as before; every other basis is counted independently
    # from the customer's synced inventory (psa.billing.usage) into a
    # UsageSnapshot. A snapshot never changes the meter: a difference becomes
    # an adjustment request a person approves (owner decision 2026-12-10).
    COUNT_BASIS_CHOICES = [
        ('manual', 'Entered by hand (not checked)'),
        ('endpoints', 'Managed endpoints (RMM, MDM and backup, each device once)'),
        ('rmm_devices', 'RMM devices'),
        ('mdm_devices', 'MDM-managed devices'),
        ('backup_systems', 'Backup-protected systems'),
        ('license_consumed', 'Licence seats in use (Microsoft 365, Google Workspace, Pax8)'),
        ('license_purchased', 'Licence seats purchased (Microsoft 365, Google Workspace, Pax8)'),
    ]
    count_basis = models.CharField(max_length=20, choices=COUNT_BASIS_CHOICES, default='manual',
                                   help_text='Where the count is independently checked from.')
    count_filter = models.JSONField(
        default=dict, blank=True,
        help_text='Narrows the count: {"product_ids": [..]} for licences, {"device_types": [..]} for RMM, '
                  '{"exclude": ["serial:..", "asset:.."]} for devices the customer is not billed for.')
    included_quantity = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Units included in the agreement fee; only units above this are billed.')
    minimum_quantity = models.DecimalField(
        max_digits=12, decimal_places=2, default=0,
        help_text='Minimum commitment: at least this many units are billed.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_contract_meters'
        ordering = ['name']
        indexes = [
            models.Index(fields=['contract', 'is_active']),
        ]

    def __str__(self):
        return f'{self.contract.name} — {self.name} ({self.get_unit_display()})'

    def billable_quantity(self, counted):
        """Units billed for `counted` units: at least the minimum
        commitment, less the units included in the agreement fee, never
        below zero (92.2)."""
        from decimal import Decimal as _D
        counted = _D(str(counted or 0))
        floor = max(counted, _D(str(self.minimum_quantity or 0)))
        return max(floor - _D(str(self.included_quantity or 0)), _D(0))

    def increment(self, amount):
        """Add `amount` units to `current_quantity` atomically."""
        from decimal import Decimal as _D
        from django.db.models import F
        ContractMeter.objects.filter(pk=self.pk).update(
            current_quantity=F('current_quantity') + _D(str(amount)),
            count_as_of=timezone.now(),
        )
        self.refresh_from_db(fields=['current_quantity', 'count_as_of'])

    def record_count(self, quantity, *, source='manual', as_of=None):
        """Phase 102.12: set the count read from `source` (a device / seat
        sync, an import, a person) at `as_of` (now by default)."""
        from decimal import Decimal as _D
        valid = {k for k, _ in self._meta.get_field('count_source').choices}
        self.current_quantity = _D(str(quantity))
        self.count_source = source if source in valid else 'manual'
        self.count_as_of = as_of or timezone.now()
        self.save(update_fields=['current_quantity', 'count_source', 'count_as_of', 'updated_at'])


class ContractBundleItem(models.Model):
    """
    A line item bundled into a Contract — e.g. "Managed AV (per seat)" or
    "M365 backup (per mailbox)". One contract has many bundle items;
    `bundled_subtotal()` rolls them up for billing + profitability views.

    Recurring period drives forecasting (Phase 3 will use it for monthly
    revenue projection). For now it's just metadata.
    """
    PERIOD_CHOICES = [
        ('one_time', 'One-time'),
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ]
    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, related_name='bundle_items',
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_label = models.CharField(
        max_length=40, blank=True,
        help_text='e.g. "seat", "device", "mailbox" — display only.',
    )
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    recurring_period = models.CharField(
        max_length=20, choices=PERIOD_CHOICES, default='monthly',
    )
    sort_order = models.PositiveIntegerField(default=0)

    # Pricing snapshot (pricing app): the price book item this line came
    # from and what it cost / listed at when added. Nullable; lines typed
    # by hand keep working as before, and nothing re-prices a line later.
    price_book_item = models.ForeignKey(
        'pricing.PriceBookItem', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='%(class)s_lines')
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Internal unit cost when the line was priced (snapshot).')
    list_price_snapshot = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Price book list price when the line was priced (snapshot).')
    price_source = models.CharField(max_length=40, blank=True, default='',
        help_text='How the price was resolved, e.g. pricing:price_book.')
    price_resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_contract_bundle_items'
        ordering = ['sort_order', 'pk']

    def __str__(self):
        return f'{self.name} × {self.quantity}'

    @property
    def line_total(self):
        # 153.32: rounded like an invoice line (core.money), as bundle billing
        # rounds every line it bills; it was the unrounded product (4 places).
        from core.money import line_total
        return line_total(self.quantity, self.unit_price)


# ---------------------------------------------------------------------------
# Email ingestion — Workstream 1 queued: email-to-ticket
# ---------------------------------------------------------------------------

class BillingEngineSettings(models.Model):
    """Phase 101.4: install-wide switches of the ticket billing engine (one row, pk=1).

    `ticket_pricing_from` is the upgrade cutoff: ticket time worked before it
    is invoiced exactly as before 101.4 (time without an agreement at $0, no
    billing rules), so upgrading never back-bills old time. Time worked from
    the cutoff on is priced from the rate cards and billing rules. Someone
    invoicing a ticket can include earlier unbilled time on purpose.
    """
    ticket_pricing_from = models.DateTimeField(
        null=True, blank=True,
        help_text='Ticket time worked before this is invoiced the old way (no back-billing).')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_billing_engine_settings'

    def __str__(self):
        return f'billing engine settings (pricing from {self.ticket_pricing_from})'

    @classmethod
    def get(cls):
        obj = cls.objects.filter(pk=1).first()
        if obj is None:
            obj, _ = cls.objects.get_or_create(pk=1, defaults={'ticket_pricing_from': timezone.now()})
        return obj


class LedgerImmutable(ValueError):
    """A prepaid ledger posting was edited or deleted. Postings are
    append-only: corrections are reversals or adjustments."""


class PrepaidLedgerAccount(models.Model):
    """Phase 101.2: one per contract that holds prepaid hours.

    The row every ledger write for the contract locks first
    (psa.billing.ledger.lock_account), so concurrent approvals, retries and
    scheduled jobs post one at a time. `cached_remaining_hours` is a cache of
    the balance derived from the postings (recomputable:
    `manage.py prepaid_ledger_reconcile`). `mode` is fixed when the account
    is opened: 'window' = one allowance for the contract window, 'cycle' = a
    retainer allowance that resets every billing cycle.
    """
    MODE_CHOICES = [('window', 'Contract window'), ('cycle', 'Each billing cycle')]

    contract = models.OneToOneField('psa.Contract', on_delete=models.CASCADE,
                                    related_name='prepaid_account')
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default='window')
    revision = models.PositiveIntegerField(default=0)
    cached_remaining_hours = models.DecimalField(max_digits=14, decimal_places=6, null=True, blank=True)
    low_since = models.DateField(null=True, blank=True,
                                 help_text='When the balance fell to the low-balance threshold.')
    migrated_at = models.DateTimeField(null=True, blank=True,
                                       help_text='Opened from the pre-ledger hour counter (upgrade).')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_prepaid_ledger_accounts'

    def __str__(self):
        return f'ledger for contract {self.contract_id}'


class PrepaidBlock(models.Model):
    """Phase 101.2: a lot of prepaid hours belonging to one agreement.

    Its balance is the sum of its postings (never stored here). Blocks valid
    on a work date are consumed earliest expiry first. Kinds: the contract's
    own allowance, one per billing cycle for a retainer billed per cycle,
    rolled-over hours from the previous period, and extra blocks bought.
    """
    KIND_CHOICES = [
        ('allowance', 'Contract allowance'),
        ('cycle', 'Billing-cycle allowance'),
        ('rollover', 'Rolled-over hours'),
        ('purchase', 'Additional block'),
    ]
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    contract = models.ForeignKey('psa.Contract', on_delete=models.CASCADE, related_name='prepaid_blocks')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    label = models.CharField(max_length=200, blank=True)
    starts_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True, help_text='Blank = does not expire.')
    source_invoice = models.ForeignKey(
        'psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text='Invoice that billed this block (the purchase is the revenue, once).')
    key = models.CharField(max_length=160, unique=True, help_text='Idempotency key.')
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_prepaid_blocks'
        ordering = ['contract_id', 'starts_on', 'pk']
        indexes = [models.Index(fields=['contract', 'starts_on'])]

    def __str__(self):
        return self.label or f'{self.get_kind_display()} from {self.starts_on}'

    def covers(self, on_date):
        return self.starts_on <= on_date and (self.expires_on is None or on_date <= self.expires_on)


class PrepaidPosting(models.Model):
    """Phase 101.2: one immutable line of the prepaid-hour ledger.

    `hours` is signed and is the effect on the block's balance: purchase +,
    consumption -, expiry -, reversal = minus the posting it reverses,
    adjustment +/-. `overage` postings record approved time beyond the
    prepaid hours (block blank, positive chargeable hours); they never move
    a balance. Consumption is not revenue: a block is revenue once, when it
    is bought and invoiced.

    Rows are never edited or deleted (save/delete refuse); a correction is a
    reversal (`reverses`, at most one per posting) or an adjustment.
    `idempotency_key` is unique, so a retried approval, a scheduled job run
    twice or two concurrent workers cannot post the same thing twice.
    """
    KIND_CHOICES = [
        ('purchase', 'Purchase'),
        ('consumption', 'Consumption'),
        ('overage', 'Overage'),
        ('expiry', 'Expiry'),
        ('reversal', 'Reversal'),
        ('adjustment', 'Manual adjustment'),
        # Phase 1.3: unused hours carried from a closed billing cycle into a
        # rollover block (- on the cycle block, + on the rollover block).
        ('rollover', 'Rollover'),
    ]
    STATUS_CHOICES = [
        ('posted', 'Posted'),
        ('migrated', 'Opening balance from the upgrade'),
    ]
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    contract = models.ForeignKey('psa.Contract', on_delete=models.CASCADE, related_name='prepaid_postings')
    block = models.ForeignKey(PrepaidBlock, on_delete=models.CASCADE, null=True, blank=True,
                              related_name='postings')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='posted')
    hours = models.DecimalField(max_digits=14, decimal_places=6)
    effective_date = models.DateField(help_text='Work date for time; posting date otherwise.')
    time_entry = models.ForeignKey(TicketTimeEntry, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='prepaid_postings')
    time_entry_ref = models.PositiveIntegerField(null=True, blank=True, db_index=True,
                                                 help_text='Time entry id, kept after the entry is deleted.')
    allocation = models.PositiveIntegerField(
        default=0, help_text='Which allocation of the time entry (1, 2, ... after each re-allocation).')
    reverses = models.OneToOneField('self', on_delete=models.CASCADE, null=True, blank=True,
                                    related_name='reversed_by')
    actor = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name='+')
    reason = models.TextField(blank=True)
    idempotency_key = models.CharField(max_length=160, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_prepaid_postings'
        ordering = ['created_at', 'pk']
        indexes = [
            models.Index(fields=['contract', 'block']),
            models.Index(fields=['time_entry_ref', 'allocation']),
        ]

    def __str__(self):
        return f'{self.kind} {self.hours}h on contract {self.contract_id}'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise LedgerImmutable('Prepaid ledger postings cannot be changed; post a reversal or adjustment.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise LedgerImmutable('Prepaid ledger postings cannot be deleted; post a reversal or adjustment.')


def _portal_url_field():
    from integrations.portal_links import portal_url_field
    return portal_url_field()


class EmailIngestionConfig(models.Model):
    """
    Per-organization IMAP mailbox. The `psa_poll_email` management command
    connects, parses unread messages, creates tickets (or appends comments
    to existing tickets when the subject contains a ticket number), and
    marks messages as read.

    Password is encrypted at rest using the same vault.encryption helpers
    as integrations/RMM credentials.
    """
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='email_ingestion_configs',
    )
    name = models.CharField(max_length=200)
    # 152.50: the console this mailbox is managed in (the dashboard opens it);
    # blank = the provider's console (Microsoft 365: Exchange admin center)
    # or none (integrations.portal_links).
    management_portal_url = _portal_url_field()

    # Message source (issue #142). 'imap' = classic IMAP polling (fields below);
    # 'graph' = Microsoft 365 mailbox via Graph API (reuses an M365Connection's
    # app-registration credentials — for tenants that can't enable IMAP).
    SOURCE_IMAP = 'imap'
    SOURCE_GRAPH = 'graph'
    SOURCE_CHOICES = [
        (SOURCE_IMAP, 'IMAP'),
        (SOURCE_GRAPH, 'Microsoft 365 (Graph API)'),
    ]
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=SOURCE_IMAP)

    # IMAP fields (blank when source='graph').
    imap_host = models.CharField(max_length=255, blank=True)
    imap_port = models.PositiveIntegerField(default=993)
    use_ssl = models.BooleanField(default=True)
    username = models.CharField(max_length=255, blank=True)
    encrypted_password = SealedTextField(blank=True, legacy='v1_json_key:p')
    folder = models.CharField(max_length=100, default='INBOX')

    # Graph fields (used when source='graph').
    m365_connection = models.ForeignKey(
        'integrations.M365Connection', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='email_ingestion_configs',
        help_text='M365 tenant connection whose app registration is used for '
                  'mailbox access (needs the Mail.Read application permission).',
    )
    graph_mailbox = models.CharField(
        max_length=320, blank=True,
        help_text='Shared mailbox / user UPN to poll via Graph, e.g. support@contoso.com',
    )

    # Outbound transport (issue #142 outbound). 'smtp' keeps the existing
    # Django email-backend send (default — no existing customer changes).
    # 'graph' sends via Microsoft Graph sendMail/reply on the same M365
    # connection + mailbox (needs the Mail.Send application permission,
    # scoped via Exchange Online RBAC for Applications).
    OUTBOUND_SMTP = 'smtp'
    OUTBOUND_GRAPH = 'graph'
    OUTBOUND_CHOICES = [
        (OUTBOUND_SMTP, 'SMTP (existing)'),
        (OUTBOUND_GRAPH, 'Microsoft Graph'),
    ]
    outbound_method = models.CharField(
        max_length=10, choices=OUTBOUND_CHOICES, default=OUTBOUND_SMTP,
        help_text='How staff replies are sent. Graph requires an M365 connection + mailbox.',
    )
    # Set when a Test Outbound send returns HTTP 202 — drives the "send
    # authorization" status indicator without re-sending on every page load.
    graph_send_verified_at = models.DateTimeField(null=True, blank=True)
    graph_send_last_error = models.CharField(max_length=300, blank=True)
    # Only used when outbound_method='graph': permit a pre-submission fall back
    # to SMTP when Graph is known-unavailable (never AFTER a Graph submission —
    # that risks duplicates).
    smtp_fallback_enabled = models.BooleanField(
        default=False,
        help_text='If Graph is known-unavailable before sending, fall back to SMTP.',
    )

    # Defaults applied when creating a new ticket.
    default_queue = models.ForeignKey(Queue, on_delete=models.PROTECT,
                                      related_name='email_configs')
    default_priority = models.ForeignKey(TicketPriority, on_delete=models.PROTECT,
                                         related_name='email_configs')
    default_type = models.ForeignKey(TicketType, on_delete=models.PROTECT,
                                     related_name='email_configs')

    # Subject regex that captures a ticket number for reply-threading.
    # Default matches "PSA-YYYY-NNNNNN" anywhere in the subject.
    subject_ticket_pattern = models.CharField(
        max_length=200, default=r'PSA-\d{4}-\d{6}',
        help_text='Regex; first match in the subject is treated as a reply to that ticket',
    )
    # Phase 10.3 gates, settable since 117.178 (the poller read them before
    # the fields existed). Both off by default.
    enforce_dmarc = models.BooleanField(
        default=False, help_text='Quarantine messages the receiving mail server marked as failing DMARC.')
    spam_keyword_threshold = models.PositiveSmallIntegerField(
        default=0, help_text='Quarantine a message with this many spam phrases; 0 = off.')

    is_active = models.BooleanField(default=True)
    poll_interval_minutes = models.PositiveIntegerField(default=5)
    last_poll_at = models.DateTimeField(null=True, blank=True)
    last_poll_status = models.CharField(max_length=50, blank=True)
    last_error = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_email_ingestion_configs'
        ordering = ['name']

    def __str__(self):
        if self.source == self.SOURCE_GRAPH:
            return f'{self.name} (Graph: {self.graph_mailbox})'
        return f'{self.name} ({self.username}@{self.imap_host})'

    def set_password(self, password: str):
        if not password:
            self.encrypted_password = ''
            return
        self.encrypted_password = self._meta.get_field('encrypted_password').seal(password)

    def get_password(self) -> str:
        if not self.encrypted_password:
            return ''
        try:
            return self._meta.get_field('encrypted_password').unseal_text(self.encrypted_password)
        except Exception:
            return ''


# ---------------------------------------------------------------------------
# Time-entry hook — increment Contract.hours_used_minutes on save
# ---------------------------------------------------------------------------

# This is attached as a Django signal in psa/apps.py to keep models.py
# free of side effects on import.


# ---------------------------------------------------------------------------
# Quotes / Estimates (Workstream 5 — sales pipeline)
# ---------------------------------------------------------------------------

class SignedQuoteLocked(ValueError):
    """An edit would change the content of a quote the customer signed."""


class QuoteSendBlocked(ValueError):
    """The quote needs an internal approval before it can be sent (103.5 / 103.6)."""


class Quote(models.Model):
    """
    Sales quote / estimate. Goes through draft → sent → accepted/rejected,
    and on acceptance optionally converts into a Ticket. Line items are
    stored on QuoteLineItem.

    The `quote_number` is auto-assigned `Q-YYYY-NNNNN` per year.
    """
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('sent', 'Sent'),
        ('accepted', 'Accepted'),
        ('rejected', 'Rejected'),
        ('expired', 'Expired'),
        # 103.5: replaced by a later revision before it was accepted.
        ('superseded', 'Superseded by a revision'),
    ]

    quote_number = models.CharField(max_length=32, unique=True, db_index=True, blank=True)
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_quotes',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_client_quotes',
    )
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')

    valid_until = models.DateField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=4, default=0,
        help_text='e.g. 0.0875 for 8.75%')
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    converted_ticket = models.ForeignKey(
        Ticket, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='source_quotes',
        help_text='Set when the quote was converted to a ticket on acceptance',
    )
    converted_project = models.ForeignKey(
        'Project', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='source_quotes',
    )
    # Roadmap 68.2 / 70.1: the plan sold and the contract terms the customer
    # signs with the quote (part of the signed content when set), carried to
    # the billing contract (psa.quote_contracting). Keys of contract_terms:
    # included_hours, hourly_rate, overage_rate (decimal strings),
    # payment_terms_days (int), inclusions, exclusions (text), sla_matrix
    # (same shape as Contract.sla_matrix).
    service_plan = models.ForeignKey(
        'pricing.ServicePlan', on_delete=models.SET_NULL, null=True, blank=True, related_name='quotes')
    contract_terms = models.JSONField(default=dict, blank=True)

    # The sign link is embedded in the quote PDF and email every time staff
    # view, download or (re)send the quote, so it must stay re-displayable:
    # stored encrypted, plus an HMAC that the public sign page looks it up by.
    customer_token = EncryptedTextField(blank=True,
        help_text='Opaque token for the customer-facing sign-and-accept URL (encrypted at rest)')
    customer_token_hash = models.CharField(max_length=64, blank=True, db_index=True,
        editable=False, help_text='HMAC-SHA256 of customer_token, for lookups')

    # Customer views of the sign link (psa.doc_views): recorded by the page's
    # interaction beacon, never by the bare GET, and never for staff or bots.
    first_viewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_viewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    view_count = models.PositiveIntegerField(default=0, editable=False)

    # 103.5: revisions. A revision is a new quote linked to the one it
    # replaces; the replaced one is frozen (frozen_content_hash) and, unless it
    # was accepted, marked superseded.
    revision = models.PositiveIntegerField(default=1)
    previous_revision = models.OneToOneField(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='next_revision')
    superseded_at = models.DateTimeField(null=True, blank=True)
    frozen_content_hash = models.CharField(max_length=64, blank=True, default='', editable=False)
    # 103.3: the template version this quote was created from.
    template_version = models.ForeignKey('psa.QuoteTemplateVersion', on_delete=models.SET_NULL,
                                         null=True, blank=True, related_name='quotes')
    # 103.4: who recorded the customer's choice of packages and options.
    selection_recorded_at = models.DateTimeField(null=True, blank=True)
    selection_recorded_by = models.CharField(max_length=255, blank=True, default='')
    # 103.5 / 103.6: the internal approval a send needs (low margin, a revision
    # of a signed quote), bound to what was approved (psa.quote_options.fingerprint).
    send_approval = models.ForeignKey('psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='+')
    send_approval_fingerprint = models.CharField(max_length=64, blank=True, default='')
    # 103.5: multi-party signing through a contract document (contracts app):
    # sequential client signers and the MSP countersignature.
    signing_document = models.ForeignKey('contracts.ContractDocument', on_delete=models.SET_NULL,
                                         null=True, blank=True, related_name='quotes')
    signing_content_hash = models.CharField(max_length=64, blank=True, default='')
    expiry_reminder_sent_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_psa_quotes',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_quotes'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-created_at']),
            models.Index(fields=['client_org', 'status']),
        ]

    def __str__(self):
        return f'{self.quote_number} — {self.title}'

    def save(self, *args, **kwargs):
        if not self.quote_number:
            self.quote_number = self._next_number()
        if not self.customer_token or not self.customer_token_hash:
            import secrets as _secrets
            self.set_customer_token(self.customer_token or _secrets.token_urlsafe(32))
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = (set(kwargs['update_fields'])
                                           | {'customer_token', 'customer_token_hash'})
        if self.pk:
            self._refuse_signed_content_change()
            self._check_status_move()
        super().save(*args, **kwargs)

    def _moves_to(self, status) -> bool:
        return self.status == status and not type(self).objects.filter(pk=self.pk, status=status).exists()

    def _check_status_move(self):
        # Every quote is accepted by the customer's e-signature
        # (portal sign page); staff cannot move one to accepted without it.
        # A quote created already accepted (an import of history) is left
        # alone; mark_accepted / convert_to_project refuse it too.
        if self._moves_to('accepted'):
            self.require_esign('accepted')
        # 103.5 / 103.6: a quote that needs internal approval (margin below
        # the minimum, a revision of a signed quote) is not sent until the
        # approval of exactly this content is recorded.
        if self._moves_to('sent'):
            from .quote_options import send_refusal
            why = send_refusal(self)
            if why:
                raise QuoteSendBlocked(why)

    # --- e-signature acceptance ---------------------------------------------

    def esign_status(self) -> dict:
        """{satisfied, signature, message}: accepted only by a customer
        e-signature (QuoteSignature, made on the portal sign page) that is
        bound to the current content (or predates binding)."""
        if self.signing_document_id:
            return self._document_esign_status()
        sig = QuoteSignature.objects.filter(quote_id=self.pk).first() if self.pk else None
        if sig is None:
            return {'satisfied': False, 'signature': None,
                    'message': 'The customer has not signed it. Every quote is accepted by the customer\'s '
                               'e-signature: send them the quote\'s sign link.'}
        if sig.content_hash and sig.content_hash != self.content_hash():
            return {'satisfied': False, 'signature': sig,
                    'message': 'The quote changed after it was signed; a new signature is required.'}
        return {'satisfied': True, 'signature': sig, 'message': ''}

    def _document_esign_status(self) -> dict:
        """103.5: a quote signed through a contract document (sequential
        signers and the countersignature, contracts app) is accepted once every
        party signed it and the quote still has the content that was sent."""
        doc = self.signing_document
        if doc.status != 'signed':
            return {'satisfied': False, 'signature': None,
                    'message': f'Waiting for every signer and the countersignature on agreement {doc.reference} '
                               f'({doc.get_status_display()}).'}
        if self.signing_content_hash != self.content_hash():
            return {'satisfied': False, 'signature': None,
                    'message': 'The quote changed after it was sent for signing; a new signature is required.'}
        return {'satisfied': True, 'signature': None, 'message': ''}

    def require_esign(self, action='accepted'):
        st = self.esign_status()
        if not st['satisfied']:
            from .contract_terms import ESignatureRequired
            raise ESignatureRequired(f'Quote {self.quote_number} cannot be {action}: {st["message"]}')
        return st

    # --- signed-revision binding ------------------------------------------
    # A signature records the hash of exactly what was signed (number,
    # title, description, validity, client, tax rate, lines, totals). Once
    # a quote carries such a signature its content cannot change: status,
    # conversion and approval bookkeeping still save, anything else raises
    # SignedQuoteLocked. Signatures from before this binding have no hash
    # and lock nothing.

    CONTENT_SCHEMA = 'clientst0r.quote-content.v1'

    def content_snapshot(self, line_items=None) -> dict:
        from decimal import Decimal

        def money(v, places=2):
            return f'{Decimal(str(v if v is not None else 0)):.{places}f}'

        lines = line_items if line_items is not None else (
            list(self.line_items.order_by('sort_order', 'pk')) if self.pk else [])
        snap = {
            'schema': self.CONTENT_SCHEMA,
            'quote_number': self.quote_number or '',
            'title': self.title or '',
            'description': self.description or '',
            'valid_until': self.valid_until.isoformat() if self.valid_until else '',
            'client': {'id': self.client_org_id, 'name': getattr(self.client_org, 'name', '')},
            'tax_rate': money(self.tax_rate, 4),
            'subtotal': money(self.subtotal),
            'tax_amount': money(self.tax_amount),
            'total': money(self.total),
            'lines': [{'sort_order': li.sort_order, 'description': li.description,
                       'quantity': money(li.quantity), 'unit_price': money(li.unit_price),
                       'is_taxable': bool(li.is_taxable), 'line_total': money(li.line_total)}
                      for li in lines],
        }
        # 103.4: packages, optional lines and the customer's choice are part
        # of what is signed. Added only on quotes that have options, so the
        # hash of every other quote is unchanged.
        self._add_option_snapshot(snap, lines)
        # Added only when set, so quotes signed before these existed keep
        # their content hash.
        terms = self.normalized_contract_terms()
        if terms:
            snap['contract_terms'] = terms
        if self.service_plan_id:
            # The id only: renaming the plan later must not void a signature.
            snap['service_plan'] = {'id': self.service_plan_id}
        return snap

    @staticmethod
    def _add_option_snapshot(snap, lines):
        if any(li.group_name or li.is_optional for li in lines):
            for row, li in zip(snap['lines'], lines):
                row.update(li.option_snapshot())

    CONTRACT_TERM_MONEY = ('included_hours', 'hourly_rate', 'overage_rate')
    CONTRACT_TERM_TEXT = ('inclusions', 'exclusions')

    def normalized_contract_terms(self) -> dict:
        """contract_terms with blanks dropped and numbers in canonical form."""
        from decimal import Decimal, InvalidOperation
        raw = self.contract_terms if isinstance(self.contract_terms, dict) else {}
        out = {}
        for k in self.CONTRACT_TERM_MONEY:
            v = raw.get(k)
            if v in (None, ''):
                continue
            try:
                out[k] = f'{Decimal(str(v)):.2f}'
            except (InvalidOperation, ValueError):
                continue
        v = raw.get('payment_terms_days')
        if v not in (None, ''):
            try:
                out['payment_terms_days'] = int(v)
            except (TypeError, ValueError):
                pass
        for k in self.CONTRACT_TERM_TEXT:
            if (raw.get(k) or '').strip():
                out[k] = str(raw[k]).strip()
        if isinstance(raw.get('sla_matrix'), dict) and raw['sla_matrix']:
            out['sla_matrix'] = raw['sla_matrix']
        return out

    def content_json(self, line_items=None) -> bytes:
        import json as _json
        return _json.dumps(self.content_snapshot(line_items), sort_keys=True, ensure_ascii=False,
                           separators=(',', ':')).encode('utf-8')

    def content_hash(self, line_items=None) -> str:
        import hashlib
        return hashlib.sha256(self.content_json(line_items)).hexdigest()

    def signed_content_hash(self) -> str:
        """The content hash the quote's signature is bound to ('' if unsigned
        or signed before binding)."""
        if not self.pk:
            return ''
        if self.signing_document_id and self.signing_content_hash:
            # 103.5: once any party signed the contract document, the quote is
            # bound to the content that was sent for signing.
            from contracts.models import ContractDocument
            status = (ContractDocument.objects.filter(pk=self.signing_document_id)
                      .values_list('status', flat=True).first())
            if status in (ContractDocument.PARTIALLY_SIGNED, ContractDocument.SIGNED):
                return self.signing_content_hash
        return (QuoteSignature.objects.filter(quote_id=self.pk).values_list('content_hash', flat=True)
                .first() or '')

    @property
    def is_signature_locked(self) -> bool:
        return bool(self.signed_content_hash())

    def _refuse_signed_content_change(self):
        bound = self.signed_content_hash()
        if bound and self.content_hash() != bound:
            raise SignedQuoteLocked(
                f'Quote {self.quote_number} was signed; its content cannot change. '
                f'Create a new quote instead.')
        if self.frozen_content_hash and self.content_hash() != self.frozen_content_hash:
            raise SignedQuoteLocked(
                f'Quote {self.quote_number} was replaced by a revision; its content cannot change.')

    CUSTOMER_TOKEN_PURPOSE = 'psa.quote.sign'

    @classmethod
    def hash_customer_token(cls, raw: str) -> str:
        from vault.secret_fields import hash_token
        return hash_token(raw, cls.CUSTOMER_TOKEN_PURPOSE)

    @classmethod
    def lookup_by_customer_token(cls, raw: str):
        if not raw:
            return cls.objects.none()
        return cls.objects.filter(customer_token_hash=cls.hash_customer_token(raw))

    def set_customer_token(self, raw: str):
        self.customer_token = raw
        self.customer_token_hash = self.hash_customer_token(raw)

    def _next_number(self) -> str:
        year = timezone.localdate().year
        prefix = f'Q-{year}-'
        last = Quote.objects.filter(quote_number__startswith=prefix).order_by('-quote_number').first()
        if last and last.quote_number:
            try:
                n = int(last.quote_number.rsplit('-', 1)[-1])
            except ValueError:
                n = 0
        else:
            n = 0
        return f'{prefix}{n + 1:05d}'

    def recompute_totals(self):
        from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
        sub = Decimal('0')
        taxable_sub = Decimal('0')
        # 103.4: only the selected lines count (lines not chosen from a
        # package, optional lines not opted into).
        for li in self.line_items.filter(is_selected=True):
            lt = li.line_total
            sub += lt
            if li.is_taxable:
                taxable_sub += lt
        self.subtotal = sub
        try:
            rate = Decimal(str(self.tax_rate or '0'))
        except (InvalidOperation, ValueError, TypeError):
            rate = Decimal('0')
        # Tax the taxable lines, not the whole subtotal. `is_taxable` is set
        # per line and was previously written and never read. ROUND_HALF_UP
        # because Decimal defaults to banker's rounding, which disagrees with
        # the accounting providers by a cent on exact half-cent results.
        self.tax_amount = (taxable_sub * rate).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP)
        # Sales tax (tax app): a tax calculated for exactly these lines (manual
        # rates, Avalara / TaxJar, an exemption or an audited override) wins
        # over rate x taxable lines; tax mode "none" is zero. See docs/TAX.md.
        from tax.services import applied_tax_amount
        _applied = applied_tax_amount(self)
        if _applied is not None:
            self.tax_amount = _applied
        self.total = sub + self.tax_amount
        self.save(update_fields=['subtotal', 'tax_amount', 'total'])

    def mark_accepted(self, *, user=None, create_ticket: bool = True,
                      queue=None, priority=None, ticket_type=None,
                      status=None, create_project: bool = False):
        # Phase 20 v7 (v3.17.275): refuse acceptance while any approval
        # chain stage is still pending or blocked. The view should call
        # `has_open_approvals` first and surface a friendly message;
        # this is the model-level safety net.
        if self.has_open_approvals:
            raise ValueError(
                f'Quote {self.quote_number} has open approvals — '
                f'resolve the chain first.'
            )
        self.require_esign('accepted')
        self.status = 'accepted'
        self.accepted_at = timezone.now()
        if create_ticket and not self.converted_ticket and queue and priority and ticket_type and status:
            self.converted_ticket = Ticket.objects.create(
                organization=self.client_org,
                subject=f'Q {self.quote_number}: {self.title}',
                description=self.description or '',
                queue=queue, priority=priority,
                ticket_type=ticket_type, status=status,
                source='manual',
                created_by=user,
            )
        if create_project and not self.converted_project:
            self.convert_to_project(user=user, save=False)
        self.save()

    @property
    def has_open_approvals(self) -> bool:
        """Phase 20 v7 (v3.17.275): True when this quote has any
        PSAApproval row in a non-terminal state (pending or blocked).
        Used to gate `mark_accepted()` and other forward transitions
        until every chain stage is decided."""
        from .models import PSAApproval
        return PSAApproval.objects.filter(
            object_type='psa.Quote', object_id=self.pk,
            status__in=['pending', 'blocked'],
        ).exists()

    def send_for_approval(self, *, user=None, stages=None,
                           default_threshold_total=None):
        """Phase 20 v4 (v3.17.270): route this quote through a sequential
        PSAApproval chain. Returns the list of created approvals.

        ``stages`` is an optional list of dicts (forwarded to
        ``PSAApproval.create_chain``). When omitted, falls back to a
        single-stage approval keyed off ``default_threshold_total``:
        quotes at or above the threshold get a 2-stage chain
        (manager → director); below, just one stage. Both fallback
        defaults can be overridden by passing explicit ``stages``.

        Skips silently when an OPEN chain already exists (any stage
        not yet in {approved, denied, cancelled}) — re-sending while
        approval is still in flight would duplicate effort.
        """
        from .models import PSAApproval
        existing_open = PSAApproval.objects.filter(
            object_type='psa.Quote', object_id=self.pk,
        ).exclude(status__in=['approved', 'denied', 'cancelled'])
        if existing_open.exists():
            return list(existing_open.order_by('stage_index'))

        if stages is None:
            from core.money import money
            crosses = (default_threshold_total is not None
                       and self.total is not None
                       and money(self.total) >= money(default_threshold_total))
            stages = [{'request_comment': f'Manager approval for {self.quote_number}'}]
            if crosses:
                stages.append({
                    'request_comment': f'Director sign-off for {self.quote_number} '
                                       f'(total ${self.total} ≥ ${default_threshold_total})'
                })

        return PSAApproval.create_chain(
            organization=self.organization,
            kind='quote',
            object_type='psa.Quote',
            object_id=self.pk,
            object_repr=f'{self.quote_number} — {self.title}'[:300],
            requested_by=user,
            stages=stages,
        )

    def convert_to_project(self, *, user=None, save: bool = True):
        """
        Spin up a Project from this quote, with one ProjectTask per line
        item. Idempotent — if `converted_project` is already set, returns
        the existing project unchanged.

        The line-item description becomes the task title; quantity and
        unit price are folded into the task description so techs see what
        was sold without flipping back to the quote PDF.
        """
        if self.converted_project_id:
            return self.converted_project
        self.require_esign('converted')
        project = Project.objects.create(
            organization=self.organization,
            client_org=self.client_org,
            name=self.title[:200],
            description=self.description or '',
            status='planning',
            owner=user,
        )
        for li in self.line_items.filter(is_selected=True).order_by('sort_order', 'pk'):
            ProjectTask.objects.create(
                project=project,
                title=li.description[:300],
                description=f'From quote {self.quote_number}: {li.quantity} × {li.unit_price}',
                sort_order=li.sort_order,
                estimated_hours=li.quantity,
                created_by=user,
            )
        self.converted_project = project
        if save:
            self.save(update_fields=['converted_project'])
        # 104.2: deposits and installments agreed on the quote follow it to the project.
        BillingScheduleItem.objects.filter(quote=self, project__isnull=True).update(project=project)
        return project


class QuoteLineItem(models.Model):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name='line_items')
    sort_order = models.PositiveIntegerField(default=0)

    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_taxable = models.BooleanField(default=True)

    # Pricing snapshot (pricing app): the price book item this line came
    # from and what it cost / listed at when added. Nullable; lines typed
    # by hand keep working as before, and nothing re-prices a line later.
    price_book_item = models.ForeignKey(
        'pricing.PriceBookItem', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='%(class)s_lines')
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Internal unit cost when the line was priced (snapshot).')
    list_price_snapshot = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Price book list price when the line was priced (snapshot).')
    price_source = models.CharField(max_length=40, blank=True, default='',
        help_text='How the price was resolved, e.g. pricing:price_book.')
    price_resolved_at = models.DateTimeField(null=True, blank=True)

    # 103.4: packages and options. Lines sharing `group_name` form a group:
    # package = the customer picks exactly one (Good / Better / Best),
    # exclusive = at most one, bundle = all or none together. An ungrouped
    # optional line is opted into. `requires`: this line needs that one.
    # `is_selected` is the current choice (defaults until the customer
    # chooses); only selected lines count in totals and flow to contracts,
    # invoices, purchase orders and projects (psa.quote_options).
    GROUP_KINDS = (('', 'None'), ('package', 'Package: choose one'), ('exclusive', 'Choose at most one'),
                   ('bundle', 'Bundle: all or none'))
    group_name = models.CharField(max_length=80, blank=True, default='')
    group_kind = models.CharField(max_length=10, choices=GROUP_KINDS, blank=True, default='')
    is_optional = models.BooleanField(default=False)
    is_selected = models.BooleanField(default=True)
    requires = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='required_by')

    class Meta:
        db_table = 'psa_quote_line_items'
        ordering = ['sort_order', 'pk']

    def _refuse_if_signed(self):
        if not self.quote_id:
            return
        if QuoteSignature.objects.filter(quote_id=self.quote_id).exclude(content_hash='').exists():
            raise SignedQuoteLocked('This quote was signed; its lines cannot change. Create a new quote instead.')
        q = Quote.objects.filter(pk=self.quote_id).only(
            'pk', 'frozen_content_hash', 'signing_document', 'signing_content_hash').first()
        if q is not None and (q.frozen_content_hash or (q.signing_document_id and q.signed_content_hash())):
            raise SignedQuoteLocked('This quote was signed or replaced by a revision; its lines cannot change.')

    def save(self, *args, **kwargs):
        self._refuse_if_signed()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._refuse_if_signed()
        return super().delete(*args, **kwargs)

    @property
    def line_total(self):
        # Half-up to the cent, shared with the other line (core.money, 153.30).
        from core.money import line_total
        return line_total(self.quantity, self.unit_price)

    def option_snapshot(self) -> dict:
        """103.4: the option fields that are part of the signed content."""
        req = self.requires
        return {'group': self.group_name, 'group_kind': self.group_kind, 'optional': bool(self.is_optional),
                'selected': bool(self.is_selected), 'requires': req.sort_order if req is not None else None}

    @property
    def option_label(self) -> str:
        if self.group_kind == 'package':
            return f'Package option: {self.group_name}'
        if self.group_kind == 'exclusive':
            return f'Choose at most one: {self.group_name}'
        if self.group_kind == 'bundle':
            return f'Bundle: {self.group_name}' + (' (optional)' if self.is_optional else '')
        return 'Optional' if self.is_optional else ''

    def __str__(self):
        return f'{self.description} ({self.quantity} × {self.unit_price})'


# ---------------------------------------------------------------------------
# Expenses (Workstream 2 expansion)
# ---------------------------------------------------------------------------
# Phase 12 v1 (v3.17.231) — CSAT survey
# ---------------------------------------------------------------------------

class TicketVote(models.Model):
    """
    Phase 12 (v3.17.235): "I care about this too" up-vote from a portal
    user. Aggregate count surfaces to staff on the ticket detail so high-
    impact issues bubble up. Re-firing the endpoint toggles the vote off.
    """
    ticket = models.ForeignKey(
        'psa.Ticket', on_delete=models.CASCADE, related_name='votes',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='psa_ticket_votes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_votes'
        unique_together = [['ticket', 'user']]
        indexes = [
            models.Index(fields=['ticket']),
        ]

    def __str__(self):
        return f'{self.user.username} voted on {self.ticket.ticket_number}'


class TimesheetSubmission(models.Model):
    """
    Phase 25 (v3.17.242): a tech's batch of time entries for a pay
    period (typically weekly), gated through manager approval before
    rolling into invoicing.
    """
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('pending', 'Pending approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='psa_timesheet_submissions',
    )
    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    submitted_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_timesheet_decisions',
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_notes = models.TextField(blank=True)
    submitter_notes = models.TextField(
        blank=True,
        help_text='Optional comment from the tech when submitting.',
    )
    # 1 for the week's first submission. When entries are returned from an
    # approved week, fixing and resubmitting them opens revision 2 (and so on)
    # for the same week: the approved revision and its locked entries stay
    # exactly as they were approved.
    revision = models.PositiveSmallIntegerField(default=1)

    class Meta:
        db_table = 'psa_timesheet_submissions'
        ordering = ['-period_start', '-submitted_at']
        unique_together = [['user', 'period_start', 'period_end', 'revision']]
        indexes = [
            models.Index(fields=['user', '-period_start']),
            models.Index(fields=['status', '-submitted_at']),
        ]

    def __str__(self):
        return f'{self.user.username} {self.period_start}–{self.period_end} [{self.status}]'

    @property
    def total_minutes(self):
        return sum((e.duration_minutes or 0) for e in self.entries.all())

    @property
    def total_billable_minutes(self):
        return sum((e.duration_minutes or 0)
                   for e in self.entries.all() if e.is_billable)

    def approve(self, *, user, notes=''):
        # Phase 101.3: approval is when time consumes prepaid hours. The
        # status change and the ledger postings commit together; the
        # ledger is idempotent, so approving twice never deducts twice.
        from psa.billing import ledger
        with transaction.atomic():
            self.status = 'approved'
            self.decided_by = user
            self.decided_at = timezone.now()
            self.decision_notes = (notes or '')[:5000]
            self.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_notes'])
            TimeEntryAuditEvent.record_for_entries(
                self.entries.all(), action='approved', actor=user, submission=self,
                note=self.decision_notes)
            ledger.post_entries(list(self.entries.all()), actor=user, event='approved')

    def reject(self, *, user, notes=''):
        from psa.billing import ledger
        with transaction.atomic():
            self.status = 'rejected'
            self.decided_by = user
            self.decided_at = timezone.now()
            self.decision_notes = (notes or '')[:5000]
            self.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_notes'])
            # Recorded per entry before they are detached, so each entry keeps
            # who rejected it, when and why after it leaves the submission.
            entries = list(self.entries.all())
            TimeEntryAuditEvent.record_for_entries(
                entries, action='rejected', actor=user, submission=self,
                note=self.decision_notes)
            # Rejected time consumes nothing (Phase 101.3): give back anything
            # it held, e.g. the opening balance counted before the ledger.
            ledger.release_entries(entries, actor=user, reason='Timesheet rejected.')
            # Detach entries so the tech can re-submit after fixes.
            self.entries.update(submission=None)

    def return_entries(self, reasons, *, user):
        """Send individual entries back to the technician with a reason each.

        `reasons` maps entry id -> reason. Only entries in this (pending)
        submission are touched. Each returned entry gets a 'rejected' event on
        its trail, is detached from the submission and carries the reason for
        the technician; the remaining entries are left for approve().
        Returns the number of entries returned.
        """
        now = timezone.now()
        returned = 0
        for entry in self.entries.filter(pk__in=list(reasons)):
            reason = (reasons.get(entry.pk) or '').strip()[:5000]
            TimeEntryAuditEvent.objects.create(
                entry_id=entry.pk, entry_ref=entry.pk, submission=self,
                action='rejected', actor=user, note=reason)
            TicketTimeEntry.objects.filter(pk=entry.pk).update(
                submission=None, rejection_reason=reason,
                rejected_at=now, rejected_by=user)
            from psa.billing import ledger
            ledger.release_entry(entry, actor=user, reason='Time entry returned to the technician.')
            returned += 1
        return returned

    def decide_with_returns(self, reasons, *, user, notes=''):
        """Return the entries in `reasons` and approve everything else.

        If nothing would be left to approve the submission is rejected
        instead (the per-entry reasons are already on each entry).
        Returns 'approved' or 'rejected'.
        """
        self.return_entries(reasons, user=user)
        if self.entries.exists():
            self.approve(user=user, notes=notes)
            return 'approved'
        self.reject(user=user, notes=notes)
        return 'rejected'


class TimeEntryAuditEvent(models.Model):
    """Phase 25: the approval history of one time entry.

    One row per entry per event — submitted, approved, rejected, and any
    change or delete made after approval (which the lock in
    `TicketTimeEntry.save()` otherwise only allows through `_force_unlock`).
    An edit the lock refused is recorded too, so a change that silently did
    not happen is visible. Rows outlive the entry: `entry_ref` keeps its id.
    """
    ACTION_CHOICES = [
        ('submitted', 'Submitted for approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('changed_after_approval', 'Changed after approval'),
        ('edit_refused', 'Edit refused (entry locked by approval)'),
        ('deleted_after_approval', 'Deleted after approval'),
    ]
    # Fields whose change after approval is worth recording.
    TRACKED_FIELDS = ('ticket_id', 'started_at', 'ended_at', 'duration_minutes',
                      'is_billable', 'classification', 'role_code', 'notes')

    entry = models.ForeignKey(
        'psa.TicketTimeEntry', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='audit_events')
    entry_ref = models.PositiveIntegerField(
        db_index=True, help_text='Time entry id, kept after the entry is deleted.')
    submission = models.ForeignKey(
        TimesheetSubmission, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='entry_events')
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    actor = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+')
    note = models.TextField(blank=True)
    changes = models.JSONField(
        default=dict, blank=True,
        help_text='{field: [before, after]} for changes after approval.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_time_entry_audit_events'
        ordering = ['created_at', 'pk']
        indexes = [models.Index(fields=['entry_ref', 'created_at'])]

    def __str__(self):
        return f'entry {self.entry_ref}: {self.action}'

    @classmethod
    def record_for_entries(cls, entries, *, action, actor=None, submission=None, note=''):
        rows = [cls(entry_id=e.pk, entry_ref=e.pk, submission=submission, action=action,
                    actor=actor, note=(note or '')[:5000]) for e in entries]
        if rows:
            cls.objects.bulk_create(rows)
        return len(rows)

    @classmethod
    def diff(cls, before, after):
        """{field: [before, after]} over TRACKED_FIELDS, JSON-safe."""
        out = {}
        for f in cls.TRACKED_FIELDS:
            a, b = getattr(before, f, None), getattr(after, f, None)
            if a != b:
                out[f] = [_audit_value(a), _audit_value(b)]
        return out


def _audit_value(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if hasattr(v, 'isoformat'):
        return v.isoformat()
    return str(v)


class TicketCSATSurvey(models.Model):
    """
    Customer-satisfaction survey emailed to the ticket requester after a
    ticket transitions to a terminal status. One survey per ticket
    (OneToOne). Token-based public URL — recipient doesn't need an
    account to respond.
    """
    ticket = models.OneToOneField(
        'psa.Ticket', on_delete=models.CASCADE, related_name='csat_survey',
    )
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_csat_surveys',
    )
    # HMAC of the survey link token. The link is emailed once, when the
    # survey is created; nothing displays it afterwards.
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    recipient_email = models.EmailField()
    sent_at = models.DateTimeField(auto_now_add=True)
    rating = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text='1 = very dissatisfied, 5 = very satisfied. Null until response.',
    )
    comment = models.TextField(blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    responded_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        db_table = 'psa_ticket_csat_surveys'
        ordering = ['-sent_at']
        indexes = [
            models.Index(fields=['organization', '-sent_at']),
            models.Index(fields=['rating']),
        ]

    def __str__(self):
        return (f'CSAT for {self.ticket.ticket_number}: '
                f'{self.rating or "pending"}')

    TOKEN_PURPOSE = 'psa.csat'

    @classmethod
    def hash_survey_token(cls, raw: str) -> str:
        from vault.secret_fields import hash_token
        return hash_token(raw, cls.TOKEN_PURPOSE)

    @classmethod
    def lookup(cls, raw: str):
        if not raw:
            return None
        return cls.objects.filter(token_hash=cls.hash_survey_token(raw)).first()

    def issue_token(self) -> str:
        """New link token; kept on the instance (``raw_token``) so the
        creating code can put it in the email. Only the hash is saved."""
        import secrets as _secrets
        raw = _secrets.token_urlsafe(32)
        self.token_hash = self.hash_survey_token(raw)
        self.raw_token = raw
        return raw

    def save(self, *args, **kwargs):
        if not self.token_hash:
            self.issue_token()
        super().save(*args, **kwargs)

    @property
    def is_responded(self) -> bool:
        return self.responded_at is not None


def expense_receipt_upload_to(instance, filename):
    return f'psa/expenses/{instance.ticket.organization_id}/{instance.ticket_id}/{filename}'


class TicketExpense(models.Model):
    """
    Reimbursable / billable expenses tracked against a ticket. Optional
    receipt file upload. Approvals integrate with PSAApproval.
    """
    CATEGORY_CHOICES = [
        ('mileage', 'Mileage / Travel'),
        ('parts', 'Parts'),
        ('hardware', 'Hardware'),
        ('software', 'Software / License'),
        ('license', 'License'),
        ('materials', 'Materials'),
        ('subcontractor', 'Third-party service / subcontractor'),
        ('shipping', 'Shipping'),
        ('credit', 'Credit'),
        ('other', 'Other'),
    ]
    INVENTORY_STATES = [
        ('', 'No stock'),
        ('reserved', 'Reserved'),
        ('consumed', 'Used (deducted from stock)'),
        ('released', 'Reservation released'),
        ('returned', 'Returned to stock'),
    ]

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='expenses')
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_expenses',
    )
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='other')
    description = models.CharField(max_length=300)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default='USD')
    incurred_on = models.DateField()
    is_billable = models.BooleanField(default=True)
    is_reimbursable = models.BooleanField(default=True)
    receipt_file = models.FileField(upload_to=expense_receipt_upload_to, blank=True, null=True)

    # Phase 101.6: "Add Item" lines use this same row (it is what ticket
    # invoices already bill, once, through InvoiceLineItem source 'expense').
    # `unit_price` set = an item line: billed as quantity x unit price, and
    # `amount` holds that total. NULL = an expense as before (amount, once).
    # `unit_cost` is internal (pricing_view_internal_cost_rates only).
    price_book_item = models.ForeignKey(
        'pricing.PriceBookItem', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ticket_items')
    sku = models.CharField(max_length=80, blank=True, default='')
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                     help_text='Sell price per unit. Blank = an expense billed at its amount.')
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                    help_text='Internal cost per unit when added. Blank = unknown.')
    price_source = models.CharField(max_length=40, blank=True, default='')
    is_credit = models.BooleanField(default=False,
                                    help_text='A credit to the customer: billed as a negative line.')
    is_taxable = models.BooleanField(default=True)
    serial_number = models.CharField(max_length=120, blank=True, default='')
    inventory_item = models.ForeignKey(
        'inventory.InventoryItem', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ticket_items')
    inventory_state = models.CharField(max_length=20, choices=INVENTORY_STATES, blank=True, default='')
    inventory_reserved_at = models.DateTimeField(null=True, blank=True)
    inventory_consumed_at = models.DateTimeField(null=True, blank=True)

    approval = models.ForeignKey(
        'PSAApproval', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='expenses',
    )
    # Phase 102.9: an item line waiting for the customer's approval of extra
    # work is not billed until the request is approved.
    extra_work = models.ForeignKey(
        'psa.ExtraWorkRequest', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='items')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_ticket_expenses'
        ordering = ['-incurred_on', '-created_at']
        indexes = [
            models.Index(fields=['ticket', '-incurred_on']),
            models.Index(fields=['user', '-incurred_on']),
        ]

    def __str__(self):
        return f'{self.description} — {self.amount} {self.currency}'

    @property
    def is_item(self):
        return self.unit_price is not None

    @property
    def signed_total(self):
        from decimal import Decimal
        total = Decimal(str(self.amount or 0))
        return -total if self.is_credit else total


# ---------------------------------------------------------------------------
# Project tasks (Workstream 3 expansion)
# ---------------------------------------------------------------------------

class ProjectTask(models.Model):
    """
    A discrete task or milestone under a Project. Distinct from Ticket
    (which is for client-facing service desk work) — ProjectTask is for
    internal delivery breakdown. Tasks can optionally link to a Ticket
    when concrete client work is needed.
    """
    STATUS_CHOICES = [
        ('todo', 'To Do'),
        ('in_progress', 'In Progress'),
        ('blocked', 'Blocked'),
        ('done', 'Done'),
        ('cancelled', 'Cancelled'),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='tasks')
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE,
        null=True, blank=True, related_name='subtasks',
        help_text='Optional — for milestone → child task hierarchy',
    )
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    is_milestone = models.BooleanField(default=False,
        help_text='Major delivery checkpoint (rendered prominently)')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='todo')

    assigned_to = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_project_tasks',
    )
    # Phase 35.5 (v3.17.554) — a timeline bar needs both ends. `due_date`
    # alone described a deadline; a schedule needs to know when the work is
    # meant to start as well.
    start_date = models.DateField(
        null=True, blank=True,
        help_text='When the work is planned to begin. A task with only a due '
                  'date is drawn as a single-day marker.')
    due_date = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    estimated_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)

    # Phase 35.5 — what must finish before this can start. Self-referential and
    # explicitly not symmetrical: "A depends on B" says nothing about B.
    depends_on = models.ManyToManyField(
        'self', symmetrical=False, blank=True, related_name='dependents',
        help_text='Tasks that must finish before this one can start.')

    # Phase 35.6 (v3.17.555) — milestone billing. The amount is what this
    # milestone is worth; `billed_on_invoice` is what stops it being billed
    # twice, and is a foreign key rather than a boolean so the answer to "which
    # invoice was that on" survives.
    billing_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='What this milestone bills for, on a milestone-billed '
                  'project. Ignored elsewhere.')
    billed_on_invoice = models.ForeignKey(
        'psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='billed_milestones',
        help_text='The invoice this milestone was billed on, if any.')

    sort_order = models.PositiveIntegerField(default=0)
    related_ticket = models.ForeignKey(
        Ticket, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='project_tasks',
    )

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_psa_project_tasks',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_project_tasks'
        ordering = ['sort_order', 'created_at']
        indexes = [
            models.Index(fields=['project', 'status']),
            models.Index(fields=['assigned_to', 'status']),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.status in ('done', 'cancelled') and not self.completed_at:
            self.completed_at = timezone.now()
        elif self.status not in ('done', 'cancelled') and self.completed_at:
            self.completed_at = None
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Workflow Rules (Workstream 9 — PSA-specific automations)
# ---------------------------------------------------------------------------
#
# Distinct from `processes/` (which orchestrates multi-step procedures).
# A WorkflowRule is a simple "when X event happens AND conditions match,
# run these actions" trigger fired from PSA signal handlers.

    # ----- Phase 35.5 (v3.17.554): scheduling -----------------------------

    @property
    def bar_start(self):
        """Left edge of this task's timeline bar.

        Falls back to the due date so a task with only a deadline still draws
        as a single-day marker rather than vanishing from the plan.
        """
        return self.start_date or self.due_date

    @property
    def bar_end(self):
        return self.due_date or self.start_date

    @property
    def is_scheduled(self) -> bool:
        return bool(self.start_date or self.due_date)

    def would_create_dependency_cycle(self, other) -> bool:
        """True if depending on `other` would close a loop.

        A cycle makes "what can start now" unanswerable and sends any
        scheduling walk into an infinite loop, so it is refused at the point of
        creation rather than defended against everywhere afterwards.
        """
        if other is None or other.pk == self.pk:
            return True
        # Walk what `other` already depends on. If this task is anywhere in
        # there, the new edge closes a circle.
        seen = set()
        stack = [other]
        while stack:
            node = stack.pop()
            if node.pk in seen:
                continue
            seen.add(node.pk)
            if node.pk == self.pk:
                return True
            stack.extend(node.depends_on.all())
        return False

    def add_dependency(self, other):
        """Add a dependency, refusing anything that would create a cycle.

        Returns True when the edge was added. Raises nothing — the caller is a
        view that wants to show a message, not handle an exception.
        """
        if self.would_create_dependency_cycle(other):
            return False
        if other.project_id != self.project_id:
            # A cross-project dependency would make one project's timeline
            # depend on another's, which nothing else in the model supports.
            return False
        self.depends_on.add(other)
        return True

    @property
    def blocking_dependencies(self):
        """Dependencies that are not finished yet."""
        return [d for d in self.depends_on.all() if d.status != 'done']

    @property
    def is_blocked(self) -> bool:
        return bool(self.blocking_dependencies)

class WorkflowRule(models.Model):
    """
    A simple rule engine: trigger + condition expression + actions JSON.

    Trigger events fire in psa/signals.py:
      * ticket_created    — Ticket post_save with created=True
      * ticket_updated    — Ticket post_save with created=False
      * status_changed    — Ticket.status changed
      * comment_added     — TicketComment post_save

    Condition is a small JSON DSL evaluated against the ticket:
      {"priority": "P1"}                 → priority.code == "P1"
      {"priority__in": ["P1","P2"]}      → priority.code in [...]
      {"queue": "Helpdesk"}              → queue.name == "Helpdesk"
      {"subject_contains": "outage"}     → "outage" in subject (case-insensitive)
      {"is_unassigned": true}            → assigned_to is None
      {"any": [{...}, {...}]}            → OR
      {"all": [{...}, {...}]}            → AND
    Empty / missing condition = always true.

    Actions (list of dicts, executed in order):
      {"type": "set_priority", "code": "P1"}
      {"type": "assign_to", "username": "tech1"}
      {"type": "add_watcher", "username": "manager"}
      {"type": "add_internal_note", "body": "auto-flagged"}
      {"type": "set_queue", "name": "Escalations"}
      {"type": "add_tag", "tag": "vip"}
    """
    TRIGGER_CHOICES = [
        ('ticket_created', 'Ticket created'),
        ('ticket_updated', 'Ticket updated'),
        ('status_changed', 'Status changed'),
        ('comment_added', 'Comment added'),
        # Phase 14 v3 (v3.17.286): SLA-driven automation. Fired by the
        # `psa_sla_workflow_tick` cron when the ticket's elapsed-vs-due
        # SLA percentage crosses a threshold. Use with the
        # `sla_pct_at_least` condition.
        ('sla_threshold_crossed', 'SLA threshold crossed'),
        # Roadmap 91.6: time-based triggers, evaluated by the same tick
        # (psa.workflow_timers). Their settings live in ``timer_config``.
        ('no_response', 'No reply within a time'),
        ('scheduled', 'On a schedule'),
        ('vendor_follow_up_due', 'Vendor follow-up due'),
    ]
    TIMER_TRIGGERS = ('no_response', 'scheduled', 'vendor_follow_up_due')

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        null=True, blank=True,
        related_name='psa_workflow_rules',
        help_text='Leave blank to apply this rule to tickets from EVERY client. '
                  'Set to a specific client organization to scope it to that client only.',
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    trigger = models.CharField(max_length=30, choices=TRIGGER_CHOICES)
    conditions = models.JSONField(default=dict, blank=True)
    actions = models.JSONField(default=list, blank=True)
    # Phase 14 v2 (v3.17.285): conditional routing — if `conditions`
    # evaluate FALSE, run `else_actions` instead of `actions`. Empty
    # else_actions = no-op when condition fails (legacy behavior).
    else_actions = models.JSONField(default=list, blank=True,
        help_text='Actions to run when conditions evaluate false. '
                  'Empty = no-op when conditions fail.')

    # Phase 14 v3 (v3.17.286): once-per-ticket fire guard. When True,
    # the engine consults `WorkflowRuleFiring(rule, ticket)` and skips
    # if the pair already fired. Designed for SLA tick rules that
    # otherwise fire every cron tick.
    fire_once_per_ticket = models.BooleanField(
        default=False,
        help_text='Fire at most once per (rule, ticket). Use for '
                  'SLA-driven rules so the cron doesn\'t spam.',
    )

    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0,
        help_text='Lower runs first when multiple rules match')

    last_fired_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    fire_count = models.PositiveIntegerField(default=0)

    # Roadmap 91.1 / 91.9: firing limits across events. Blank = the
    # install-wide default (psa.workflow_engine.default_limits). A firing
    # over a limit is not run; the cut-off is recorded in the run log.
    max_fires_per_hour = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Most times this rule may run in any hour, on all tickets together. '
                  'Blank = the default.')
    max_fires_per_ticket_per_hour = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Most times this rule may run on one ticket in any hour. Blank = the default.')
    # Roadmap 91.4: create_charge amounts up to this are created at once;
    # anything above it (and every charge when blank) waits for someone
    # holding billing_manage_charges at the customer to approve it.
    charge_auto_limit = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Charges up to this amount are created automatically; larger ones (and every '
                  'charge when blank) wait for billing approval.')

    # Roadmap 91.6: settings of a time-based trigger. no_response:
    # {"after": "4 business hours", "party": "customer|vendor|tech|any"};
    # scheduled: {"every": "1 day"}. Other triggers ignore it.
    timer_config = models.JSONField(default=dict, blank=True)
    # The last schedule slot a "scheduled" rule ran in (claimed with a
    # conditional UPDATE, so two ticks never run one slot twice).
    timer_last_slot = models.BigIntegerField(null=True, blank=True, editable=False)

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_psa_workflow_rules',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_workflow_rules'
        ordering = ['sort_order', 'name']
        indexes = [
            models.Index(fields=['organization', 'trigger', 'is_active']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_trigger_display()})'


class WorkflowRuleTemplate(models.Model):
    """Phase 14 v9 (v3.17.288): saved-and-reusable workflow rule
    template. An MSP admin can store a common rule (e.g. "P1 alert →
    page on-call") once and instantiate it onto any client org with
    one click — no need to copy-paste JSON conditions/actions.
    """
    CATEGORY_CHOICES = [
        ('routing', 'Routing'),
        ('sla', 'SLA / escalation'),
        ('notification', 'Notification'),
        ('cleanup', 'Cleanup / housekeeping'),
        ('other', 'Other'),
    ]

    name = models.CharField(max_length=200, unique=True)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES,
                                default='other')
    trigger = models.CharField(max_length=30,
                                choices=WorkflowRule.TRIGGER_CHOICES)
    conditions = models.JSONField(default=dict, blank=True)
    actions = models.JSONField(default=list, blank=True)
    else_actions = models.JSONField(default=list, blank=True)
    fire_once_per_ticket = models.BooleanField(default=False)
    is_built_in = models.BooleanField(
        default=False,
        help_text='Built-in templates ship with the project; user-created '
                  'ones are False. Built-ins can\'t be deleted via the UI.',
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_workflow_rule_templates'
        ordering = ['category', 'name']

    def __str__(self):
        return f'{self.name} ({self.get_category_display()})'

    def instantiate(self, *, organization=None, name_override=None,
                     created_by=None):
        """Create a `WorkflowRule` from this template, optionally
        scoped to an organization. Returns the new rule. The new
        rule's name defaults to the template name; passing
        `name_override` lets you rename for the target org."""
        return WorkflowRule.objects.create(
            organization=organization,
            name=(name_override or self.name)[:200],
            description=self.description,
            trigger=self.trigger,
            conditions=self.conditions or {},
            actions=self.actions or [],
            else_actions=self.else_actions or [],
            fire_once_per_ticket=self.fire_once_per_ticket,
            is_active=True,
            created_by=created_by,
        )


class WorkflowSuggestion(models.Model):
    """Phase 14 v13 (v3.17.290) — **OPTIONAL AI** workflow rule suggestion.

    Generated by `psa_generate_workflow_suggestions` (a heuristic engine
    today; pluggable for real LLM-driven suggestions later) when ticket
    patterns indicate a missing automation. Admins review at
    `/psa/rules/suggestions/`, then accept (creates a `WorkflowRule`)
    or dismiss.

    Gated by `SystemSetting.psa_ai_enabled` — generation, surfacing,
    and acceptance all no-op when the flag is off so installs that
    don't want AI features see nothing.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending review'),
        ('accepted', 'Accepted'),
        ('dismissed', 'Dismissed'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        null=True, blank=True,
        related_name='psa_workflow_suggestions',
        help_text='Optional client scope. None = MSP-wide suggestion.',
    )
    summary = models.CharField(
        max_length=400,
        help_text='Plain-text reason — "12 P1 tickets in 30d auto-routed '
                  'to Bob → consider a skill-match rule"',
    )
    rationale = models.TextField(
        blank=True,
        help_text='Optional longer explanation; future LLM suggesters '
                  'can put their reasoning here.',
    )
    suggested_payload = models.JSONField(
        default=dict, blank=True,
        help_text='Draft WorkflowRule payload — name, trigger, '
                  'conditions, actions, etc. Used by accept().',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,
                                default='pending')
    generated_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    accepted_rule = models.ForeignKey(
        'WorkflowRule', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
        help_text='Set on accept() to point at the materialized rule.',
    )

    class Meta:
        db_table = 'psa_workflow_suggestions'
        ordering = ['-generated_at']
        indexes = [
            models.Index(fields=['status', '-generated_at']),
        ]

    def __str__(self):
        return f'[{self.get_status_display()}] {self.summary[:80]}'

    def accept(self, *, user=None):
        """Materialize the suggestion into a real WorkflowRule. Idempotent
        — already-accepted suggestions return the existing rule."""
        if self.accepted_rule_id:
            return self.accepted_rule
        payload = self.suggested_payload or {}
        rule = WorkflowRule.objects.create(
            organization=self.organization,
            name=payload.get('name') or self.summary[:200],
            description=payload.get('description', ''),
            trigger=payload.get('trigger', 'ticket_created'),
            conditions=payload.get('conditions', {}),
            actions=payload.get('actions', []),
            else_actions=payload.get('else_actions', []),
            fire_once_per_ticket=bool(payload.get('fire_once_per_ticket')),
            is_active=True,
            created_by=user,
        )
        self.accepted_rule = rule
        self.status = 'accepted'
        self.decided_at = timezone.now()
        self.decided_by = user
        self.save(update_fields=['accepted_rule', 'status',
                                  'decided_at', 'decided_by'])
        return rule

    def dismiss(self, *, user=None):
        if self.status != 'pending':
            return
        self.status = 'dismissed'
        self.decided_at = timezone.now()
        self.decided_by = user
        self.save(update_fields=['status', 'decided_at', 'decided_by'])


class WorkflowRuleFiring(models.Model):
    """Phase 14 v3 (v3.17.286): one row per (rule, ticket) to support
    `WorkflowRule.fire_once_per_ticket=True`. Used by SLA tick rules so
    the cron doesn't re-fire the same alert every minute.
    """
    rule = models.ForeignKey(
        'WorkflowRule', on_delete=models.CASCADE,
        related_name='firings',
    )
    ticket = models.ForeignKey(
        'Ticket', on_delete=models.CASCADE,
        related_name='workflow_firings',
    )
    fired_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_workflow_rule_firings'
        unique_together = [['rule', 'ticket']]
        indexes = [
            models.Index(fields=['ticket', '-fired_at']),
        ]

    def __str__(self):
        return f'{self.rule.name} → {self.ticket.ticket_number} @ {self.fired_at:%Y-%m-%d %H:%M}'


class WorkflowRuleRun(models.Model):
    """One firing of a workflow rule (roadmap 91.2): written by
    psa.workflow_runs from the engine. ``actions`` is a list of
    {type, summary, depth, result (ok/refused/error/skip), message}.
    Pruned by psa.workflow_runs.prune (30 days / 500 per rule by default)."""
    OUTCOME_CHOICES = [
        ('ok', 'Completed'),
        ('partial', 'Completed with refused steps'),
        ('error', 'Failed'),
        ('loop_guard', 'Stopped by the loop guard'),
        ('budget', 'Stopped by the action budget'),
        ('rate_limited', 'Cut off by the firing limit'),
        # Roadmap 91.6 / 91.7: the run stopped at a wait step (the rest is a
        # WorkflowPendingAction), a step was cancelled at run time, or a
        # transient failure was scheduled for another attempt.
        ('waiting', 'Waiting (rest scheduled)'),
        ('cancelled', 'Cancelled'),
        ('retrying', 'Failed, retry scheduled'),
    ]
    ACTOR_CHOICES = [('user', 'User'), ('system', 'System'), ('scheduler', 'Scheduler')]

    rule = models.ForeignKey('WorkflowRule', on_delete=models.CASCADE, related_name='runs')
    rule_name = models.CharField(max_length=200, blank=True)
    rule_fingerprint = models.CharField(max_length=16, blank=True,
                                        help_text="Hash of the rule's definition when it ran.")
    branch = models.CharField(max_length=8, default='then')
    ticket = models.ForeignKey('Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='workflow_runs')
    ticket_number = models.CharField(max_length=32, blank=True)
    organization = models.ForeignKey('core.Organization', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')
    trigger = models.CharField(max_length=30, blank=True)
    actor = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name='+')
    actor_label = models.CharField(max_length=12, choices=ACTOR_CHOICES, default='system')
    via_rule_name = models.CharField(max_length=200, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    outcome = models.CharField(max_length=12, choices=OUTCOME_CHOICES, default='ok')
    message = models.TextField(blank=True)
    actions = models.JSONField(default=list, blank=True)
    reentry_blocked = models.PositiveIntegerField(default=0)
    # Roadmap 91.9: further firings cut off by the same limit soon after this
    # one, counted here instead of one row each (a storm cannot flood the log).
    suppressed_count = models.PositiveIntegerField(default=0)
    # Roadmap 91.2 / 91.6 / 91.7: the rule version that ran, the firing this
    # run belongs to (shared by its delayed and retried continuations), the
    # pending step it continued, and which attempt it was.
    rule_version = models.ForeignKey('WorkflowRuleVersion', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='runs')
    run_key = models.CharField(max_length=32, blank=True, db_index=True)
    pending_action = models.ForeignKey('WorkflowPendingAction', on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name='runs')
    attempt = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = 'psa_workflow_rule_runs'
        ordering = ['-started_at', '-id']
        indexes = [
            models.Index(fields=['rule', '-started_at'], name='psa_wfrun_rule_started'),
            models.Index(fields=['started_at'], name='psa_wfrun_started'),
        ]

    def __str__(self):
        return f'{self.rule_name} on {self.ticket_number or "?"} @ {self.started_at:%Y-%m-%d %H:%M} ({self.outcome})'


class WorkflowCharge(models.Model):
    """The charge a workflow rule's ``create_charge`` action made for a ticket.
    Unique per (rule, ticket): however often the rule fires for that ticket,
    it bills it once (security review SR-01)."""
    rule = models.ForeignKey('WorkflowRule', on_delete=models.CASCADE, related_name='charges_made')
    ticket = models.ForeignKey('Ticket', on_delete=models.CASCADE, related_name='workflow_charges')
    charge = models.ForeignKey('Charge', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    # Roadmap 91.4: a charge above the rule's automatic limit is held here
    # (no Charge row) until billing approves or rejects it. The row still
    # claims (rule, ticket), so a held charge is never billed twice either.
    STATUS_CREATED, STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED = 'created', 'pending', 'approved', 'rejected'
    STATUS_CHOICES = [
        (STATUS_CREATED, 'Created automatically'),
        (STATUS_PENDING, 'Awaiting billing approval'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_CREATED)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=8, blank=True, default='')
    description = models.CharField(max_length=300, blank=True, default='')
    is_credit = models.BooleanField(default=False)
    decided_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default='')

    class Meta:
        db_table = 'psa_workflow_charges'
        constraints = [
            models.UniqueConstraint(fields=['rule', 'ticket'], name='psa_workflow_charge_once'),
        ]

    def __str__(self):
        return f'rule {self.rule_id} -> ticket {self.ticket_id}'


class WorkflowRuleVersion(models.Model):
    """Immutable snapshot of a workflow rule's definition (roadmap 91.2): one
    per create and per change (psa.workflow_versions). Runs and pending steps
    point at the version that made them."""
    rule = models.ForeignKey('WorkflowRule', on_delete=models.CASCADE, related_name='versions')
    number = models.PositiveIntegerField()
    fingerprint = models.CharField(max_length=16, blank=True)
    definition = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'psa_workflow_rule_versions'
        ordering = ['rule', '-number']
        constraints = [models.UniqueConstraint(fields=['rule', 'number'], name='psa_wf_rule_version_once')]

    def __str__(self):
        return f'{self.definition.get("name") or self.rule_id} v{self.number}'


class WorkflowRuleOverride(models.Model):
    """One customer's adjustment of an MSP-wide rule (roadmap 91.8): switch it
    off for that customer, or change its timer settings there. Never affects
    any other customer."""
    rule = models.ForeignKey('WorkflowRule', on_delete=models.CASCADE, related_name='overrides')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    is_disabled = models.BooleanField(default=False)
    timer_config = models.JSONField(default=dict, blank=True,
                                    help_text='Replaces these keys of the rule\'s timer settings for this customer.')
    note = models.CharField(max_length=300, blank=True)
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_workflow_rule_overrides'
        constraints = [models.UniqueConstraint(fields=['rule', 'organization'],
                                               name='psa_wf_override_once')]

    def __str__(self):
        return f'rule {self.rule_id} at org {self.organization_id}'


class WorkflowPendingAction(models.Model):
    """The rest of a workflow rule's branch, waiting (roadmap 91.6 / 91.7):
    after a delay, until a condition holds, for an approval, or for another
    attempt after a transient failure. Run by psa.workflow_pending from the
    SLA workflow tick; claimed with a lease so a restart or two workers never
    run one twice. ``actions`` are the steps still to run; ``progress`` counts
    those already done (committed with each step)."""
    KIND_DELAY, KIND_WAIT, KIND_APPROVAL, KIND_RETRY = 'delay', 'wait_until', 'approval', 'retry'
    KIND_CHOICES = [(KIND_DELAY, 'Delay'), (KIND_WAIT, 'Wait until'), (KIND_APPROVAL, 'Approval'),
                    (KIND_RETRY, 'Retry')]
    STATE_PENDING, STATE_RUNNING, STATE_APPROVAL = 'pending', 'running', 'awaiting_approval'
    STATE_DONE, STATE_CANCELLED, STATE_FAILED = 'done', 'cancelled', 'failed'
    STATE_CHOICES = [(STATE_PENDING, 'Waiting'), (STATE_RUNNING, 'Running'),
                     (STATE_APPROVAL, 'Awaiting approval'), (STATE_DONE, 'Done'),
                     (STATE_CANCELLED, 'Cancelled'), (STATE_FAILED, 'Failed')]
    OPEN_STATES = (STATE_PENDING, STATE_RUNNING, STATE_APPROVAL)

    rule = models.ForeignKey('WorkflowRule', on_delete=models.CASCADE, related_name='pending_actions')
    rule_version = models.ForeignKey('WorkflowRuleVersion', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    ticket = models.ForeignKey('Ticket', on_delete=models.CASCADE, related_name='workflow_pending_actions')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    trigger = models.CharField(max_length=30, blank=True)
    branch = models.CharField(max_length=8, default='then')
    run_key = models.CharField(max_length=32)
    step_index = models.PositiveIntegerField()
    resume_index = models.PositiveIntegerField(default=0)
    step = models.JSONField(default=dict, blank=True)
    actions = models.JSONField(default=list, blank=True)
    progress = models.PositiveIntegerField(default=0)
    state = models.CharField(max_length=20, choices=STATE_CHOICES, default=STATE_PENDING)
    due_at = models.DateTimeField()
    deadline_at = models.DateTimeField(null=True, blank=True)
    wait_started_at = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=1)
    attempt_log = models.JSONField(default=list, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    lease_owner = models.CharField(max_length=32, blank=True)
    last_error = models.TextField(blank=True)
    decided_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_workflow_pending_actions'
        ordering = ['due_at', 'pk']
        constraints = [models.UniqueConstraint(fields=['run_key', 'step_index'], name='psa_wf_pending_step_once')]
        indexes = [
            models.Index(fields=['state', 'due_at'], name='psa_wfpend_state_due'),
            models.Index(fields=['rule', 'state'], name='psa_wfpend_rule_state'),
            models.Index(fields=['ticket', 'state'], name='psa_wfpend_ticket_state'),
        ]

    def __str__(self):
        return f'{self.kind} of rule {self.rule_id} on ticket {self.ticket_id} ({self.state})'


class WorkflowTimerMark(models.Model):
    """A time-based trigger already ran for this rule, ticket and occasion
    (roadmap 91.6): the waiting period of a "no reply" rule, or one vendor
    follow-up time. Unique, so two ticks never fire one occasion twice."""
    rule = models.ForeignKey('WorkflowRule', on_delete=models.CASCADE, related_name='timer_marks')
    ticket = models.ForeignKey('Ticket', on_delete=models.CASCADE, related_name='+')
    key = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'psa_workflow_timer_marks'
        constraints = [models.UniqueConstraint(fields=['rule', 'ticket', 'key'], name='psa_wf_timer_mark_once')]


# ---------------------------------------------------------------------------
# Billing — invoices + payments (Workstream 5 expansion)
# ---------------------------------------------------------------------------

class InvoiceQuerySet(models.QuerySet):
    def live(self):
        """Invoices created in Clientst0r (roadmap 95.8)."""
        return self.filter(origin='native')

    def imported_history(self):
        return self.filter(origin='imported')


class InvoiceManager(models.Manager.from_queryset(InvoiceQuerySet)):
    """Default manager: only invoices created in Clientst0r. Imported history
    (roadmap 95.8, psa.billing.imported) is invisible to every send,
    reminder, accounting, report and dashboard query that uses it."""

    def get_queryset(self):
        return super().get_queryset().filter(origin='native')


class ImportedInvoiceManager(models.Manager.from_queryset(InvoiceQuerySet)):
    """Only imported history invoices (roadmap 95.8), read-only."""

    def get_queryset(self):
        return super().get_queryset().filter(origin='imported')


class Invoice(models.Model):
    """
    Customer invoice. Generated from a quote, a ticket's billable time +
    expenses, or a contract's reporting period. Pushed to an accounting
    system (QuickBooks Online / Xero) via integrations.AccountingConnection.
    """
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('sent', 'Sent'),
        ('partial', 'Partially Paid'),
        ('paid', 'Paid'),
        ('overdue', 'Overdue'),
        ('void', 'Void'),
    ]

    invoice_number = models.CharField(max_length=32, unique=True, db_index=True, blank=True)
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_invoices',
    )

    # Roadmap 95.8 (owner decision 2026-12-24): invoices imported from another
    # PSA are read-only history (psa.billing.imported). The default manager
    # hides them; Invoice.history lists them; guards refuse every write.
    ORIGIN_CHOICES = (('native', 'Created in Clientst0r'), ('imported', 'Imported history'))
    origin = models.CharField(max_length=10, choices=ORIGIN_CHOICES, default='native', editable=False)
    import_source = models.CharField(max_length=40, blank=True, default='', editable=False,
                                     help_text='Imported history: the source system (e.g. connectwise).')
    import_source_id = models.CharField(max_length=120, blank=True, default='', editable=False,
                                        help_text="Imported history: the invoice's id in the source system.")
    import_source_number = models.CharField(max_length=80, blank=True, default='', editable=False,
                                            help_text="Imported history: the source's invoice number.")
    import_source_status = models.CharField(max_length=80, blank=True, default='', editable=False,
                                            help_text='Imported history: the status the source reported.')
    import_detail = models.JSONField(default=dict, blank=True, editable=False,
                                     help_text='Imported history: lines and payments as the source reported them.')
    imported_at = models.DateTimeField(null=True, blank=True, editable=False)
    # "<customer>:<source system>:<source id>"; NULL on every native invoice.
    # A plain unique index on a nullable column (works on MariaDB too), so a
    # replayed import can never create the same invoice twice.
    import_key = models.CharField(max_length=190, null=True, blank=True, unique=True, editable=False)
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_client_invoices',
    )
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    # STATUS_CHOICES are the statuses a Clientst0r invoice moves through (the
    # forms offer exactly these); 'imported' is only ever set by the importer.
    status = models.CharField(max_length=20, choices=STATUS_CHOICES + [('imported', 'Imported history')],
                              default='draft')

    invoice_date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    # Phase 102.5: how this invoice is laid out (psa.billing.presentation).
    # Blank on a draft = follow the customer / contract / install default as
    # it stands; frozen to the resolved value when the invoice leaves draft,
    # so a sent invoice always renders the same way. Rendering only: never
    # changes lines, tax or totals.
    presentation = models.CharField(
        max_length=20, blank=True, default='',
        choices=[('', 'Default'), ('itemized', 'Itemized'), ('by_ticket', 'Grouped by ticket'),
                 ('monthly', 'Monthly summary'), ('service_report', 'Summary + service report')])

    # Money
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=4, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default='USD')

    # Sources
    # Phase 35.6 (v3.17.555) — which project this invoice bills for, when it
    # was generated from one. Also how the double-billing checks find what has
    # already been invoiced for a project.
    project = models.ForeignKey(
        'psa.Project', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='invoices',
        help_text='The project this invoice was generated from, if any.')

    source_quote = models.ForeignKey('Quote', on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='invoices')
    source_ticket = models.ForeignKey(Ticket, on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='invoices')
    source_contract = models.ForeignKey('Contract', on_delete=models.SET_NULL,
                                        null=True, blank=True, related_name='invoices')

    # v3.17.564 — which billing period this invoice covers, for contract-
    # generated invoices. Paired with the unique constraint below, this is what
    # makes billing the same period twice impossible rather than merely
    # unlikely. Null for invoices not generated from a contract period, and
    # null on every invoice that predates this release — MariaDB treats nulls
    # as distinct in a unique index, so existing rows never collide.
    billing_period_start = models.DateField(
        null=True, blank=True, db_index=True,
        help_text='Start of the billing period this invoice covers, when it '
                  'was generated from a contract.')

    # One-invoice-per-contract-period, enforced on every backend.
    #
    # The conditional UniqueConstraint below only exists on databases that
    # support partial indexes. MariaDB/MySQL (the default DB_ENGINE) does not,
    # and Django silently skips creating it there — so on those installs two
    # concurrent generator runs could both bill the same period. This column
    # is "<contract id>:<period start>" for a non-credit-memo contract-period
    # invoice and NULL otherwise; a plain unique index on a nullable column
    # works everywhere because NULLs never collide. Maintained by save().
    contract_period_key = models.CharField(
        max_length=64, null=True, blank=True, unique=True, editable=False,
        help_text='Internal: enforces one invoice per contract billing period.')

    # Accounting integration handoff
    accounting_provider = models.CharField(max_length=50, blank=True,
        help_text='quickbooks_online | xero | etc.')
    accounting_external_id = models.CharField(max_length=120, blank=True,
        help_text='Invoice ID in the external accounting system')
    pushed_to_accounting_at = models.DateTimeField(null=True, blank=True)
    last_push_error = models.TextField(blank=True)

    # Phase 27 v4 (v3.17.267): tax reconciliation — capture the
    # provider-side tax amount returned at push time so we can flag
    # discrepancies (rounding, jurisdiction differences, missing tax
    # codes) without re-fetching the invoice from QBO/Xero.
    provider_tax_amount = models.DecimalField(
        max_digits=12, decimal_places=2,
        null=True, blank=True,
        help_text='Tax amount reported by the accounting provider on '
                  'the most recent push. Compare to `tax_amount` (our '
                  'local calculation) to detect drift.',
    )

    # Phase 44.2 (v3.17.531): what the provider currently says this invoice is,
    # read back by the sync rather than captured at push time.
    #
    # The total is recorded, not applied. Our `total` is derived from line items,
    # so overwriting it would desync the invoice from the lines that justify it —
    # and an invoice whose total disagrees with its own lines is worse than one
    # that disagrees with QuickBooks. Recording the provider figure lets the
    # reconciliation report show the difference and a human decide which is right.
    provider_total_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Invoice total as the accounting provider currently reports '
                  'it. Differs from `total` when the invoice was edited '
                  'provider-side.')
    provider_synced_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the provider copy of this invoice was last read back.')

    @property
    def provider_total_drift(self):
        """Signed difference between the provider's total and ours, or None.

        Non-zero means the invoice was edited on one side after the push.
        """
        if self.provider_total_amount is None:
            return None
        return self.provider_total_amount - (self.total or 0)

    # Phase 27 v7 (v3.17.279): multi-entity / multi-book routing. When
    # set, the invoice push targets this specific AccountingConnection.
    # When None, push falls back to the first sync-enabled connection
    # on the organization (legacy behavior).
    target_connection = models.ForeignKey(
        'integrations.AccountingConnection',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='routed_invoices',
        help_text='Pin the invoice to a specific accounting connection '
                  '— required for orgs with multiple QBO/Xero books.',
    )

    # Customer views in the portal (psa.doc_views): recorded by the page's
    # interaction beacon for the customer's own users, never for staff.
    first_viewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_viewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    view_count = models.PositiveIntegerField(default=0, editable=False)

    notes = models.TextField(blank=True)
    # Phase 36 v2 (v3.17.228): pre-invoice approval gate. When the invoice
    # exceeds a configured total threshold OR the source contract is over
    # an overage % threshold, the invoice is flagged for human review
    # before it can be marked sent or pushed to accounting.
    requires_approval = models.BooleanField(
        default=False,
        help_text='Set when the invoice exceeds a pre-billing approval '
                  'threshold (total or contract overage %). Must be approved '
                  'before status can move from draft → sent.',
    )
    approval_reason = models.CharField(
        max_length=200, blank=True,
        help_text='Why the invoice was flagged — surfaced to the approver.',
    )
    approved_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='approved_psa_invoices',
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    # Phase 27 v3 (v3.17.264) — first-class credit memos. A credit memo
    # is an invoice with negative line totals; the FK below points back
    # at the invoice it credits (when issued against an existing one).
    is_credit_memo = models.BooleanField(default=False,
        help_text='True for credit memos (negative-amount invoices).')
    credits_invoice = models.ForeignKey('self',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='credit_memos',
        help_text='When set, this credit memo was issued against the named source invoice.')

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_psa_invoices',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = InvoiceManager()
    history = ImportedInvoiceManager()
    all_objects = models.Manager.from_queryset(InvoiceQuerySet)()

    class Meta:
        db_table = 'psa_invoices'
        base_manager_name = 'all_objects'
        ordering = ['-invoice_date', '-created_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-invoice_date']),
            models.Index(fields=['client_org', 'status']),
            models.Index(fields=['requires_approval', 'approved_at']),
        ]
        permissions = [
            ('force_repush_invoice',
             'Can force re-push of an invoice to accounting'),
        ]
        constraints = [
            # v3.17.564 — one invoice per contract per billing period.
            #
            # The recurring generator previously relied on advancing
            # `next_billing_date` for idempotency, but the invoice and that
            # cursor advance were separate writes. Anything that interrupted
            # the run between them left the invoice committed and the cursor
            # where it was, and the next daily run billed the customer again.
            #
            # A guard in application code closes the common case; this closes
            # it in the only place two concurrent workers cannot both pass.
            # Credit memos are excluded — crediting a period is a separate,
            # legitimate document for the same period.
            models.UniqueConstraint(
                fields=['source_contract', 'billing_period_start'],
                condition=models.Q(billing_period_start__isnull=False,
                                   is_credit_memo=False),
                name='uniq_invoice_per_contract_period'),
            # Roadmap 95.8: imported history is never sent, pushed or a credit
            # memo, and only imported history has the 'imported' status.
            models.CheckConstraint(
                condition=(models.Q(origin='native') & ~models.Q(status='imported'))
                | models.Q(origin='imported', status='imported', accounting_external_id='',
                           pushed_to_accounting_at__isnull=True, sent_at__isnull=True,
                           is_credit_memo=False, import_key__isnull=False),
                name='psa_invoice_imported_is_history'),
        ]

    def __str__(self):
        return f'{self.invoice_number} — {self.title}'

    @property
    def balance(self):
        from decimal import Decimal
        return (Decimal(self.total) - Decimal(self.amount_paid)).quantize(Decimal('0.01'))

    @property
    def credited_amount(self):
        """How much of this invoice has been credited back by credit memos.

        A credit memo is a separate Invoice pointing here through
        `credits_invoice`, with negative totals. Issuing one does not touch
        this invoice's `amount_paid` or `status`, so `balance` alone still
        reads as the full amount due after the customer has been credited.
        Returned as a positive magnitude; void memos do not count.
        """
        from decimal import Decimal

        total = Decimal('0')
        for memo in self.credit_memos.exclude(status='void'):
            total += -Decimal(str(memo.total or '0'))
        return total.quantize(Decimal('0.01'))

    @property
    def net_balance_due(self):
        """What the customer actually still owes on this invoice.

        `balance` less anything credited back. Never negative: an over-credit
        is a credit on the account, not a debt owed in reverse, and
        `get_psa_balance` accounts for it there.
        """
        from decimal import Decimal

        return max(Decimal('0.00'), self.balance - self.credited_amount)

    def compute_contract_period_key(self):
        if (self.source_contract_id and self.billing_period_start
                and not self.is_credit_memo):
            return f'{self.source_contract_id}:{self.billing_period_start.isoformat()}'
        return None

    @property
    def is_imported(self):
        return self.origin == 'imported'

    def _refuse_imported(self, action):
        from psa.billing.imported import refuse_if_imported, writes_allowed
        if not writes_allowed():
            refuse_if_imported(self, action)

    def delete(self, *args, **kwargs):
        self._refuse_imported('deleted')
        return super().delete(*args, **kwargs)

    def save(self, *args, **kwargs):
        if self.origin == 'imported':
            # Imported history is written only by the importer (bulk insert)
            # and never through save(): refuse edits, voids and payments.
            from psa.billing.imported import ImportedInvoiceError
            raise ImportedInvoiceError(
                f'Invoice {self.import_source_number or self.invoice_number} is imported history: '
                f'it cannot be edited, sent, voided or paid in Clientst0r.')
        if self.status != 'draft' and not self.presentation:
            # Leaving draft freezes the layout the invoice would render with.
            from psa.billing.presentation import resolve_layout
            self.presentation = resolve_layout(self)
            update_fields = kwargs.get('update_fields')
            if update_fields is not None and 'presentation' not in update_fields:
                kwargs['update_fields'] = list(update_fields) + ['presentation']
        key = self.compute_contract_period_key()
        if key != self.contract_period_key:
            self.contract_period_key = key
            update_fields = kwargs.get('update_fields')
            if update_fields is not None and 'contract_period_key' not in update_fields:
                kwargs['update_fields'] = list(update_fields) + ['contract_period_key']
        if self.invoice_number:
            return super().save(*args, **kwargs)

        # v3.17.564 — `_next_number` reads the highest existing number and adds
        # one, which two workers can do concurrently and reach the same answer.
        # `invoice_number` is unique, so the loser used to surface a raw
        # IntegrityError to whoever clicked the button. Retry on a savepoint:
        # the re-read sees the winner's row and picks the next number up.
        #
        # A savepoint rather than a bare retry because this often runs inside
        # an outer transaction (the recurring generator), where an unhandled
        # IntegrityError would poison the whole block.
        last_error = None
        for _attempt in range(5):
            self.invoice_number = self._next_number()
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError as exc:
                if 'invoice_number' not in str(exc).lower():
                    raise  # a different constraint — not ours to retry
                last_error = exc
                self.invoice_number = ''
        raise last_error

    def flag_for_approval(self, *, total_threshold=None, overage_pct_threshold=None):
        """
        v3.17.228: evaluate this invoice against pre-billing thresholds and
        set `requires_approval` + `approval_reason` if any threshold is
        exceeded. Idempotent — safe to call repeatedly.

        Returns True when flagged, False otherwise. Doesn't save the row;
        the caller decides whether to persist (typically right after
        recompute_totals()).
        """
        from decimal import Decimal as _D
        reasons = []
        if total_threshold is not None and self.total and _D(self.total) >= _D(total_threshold):
            reasons.append(f'total ${self.total} ≥ ${total_threshold} threshold')
        if (overage_pct_threshold is not None
                and self.source_contract_id
                and self.source_contract.total_hours):
            # Phase 101.4: the prepaid-hour ledger (approved time), not the
            # old counter that also counted unapproved time.
            p = self.source_contract.prepaid
            if p.tracked and not p.unlimited:
                consumed_min = float(p.used + p.overage) * 60  # covered + beyond
                allowance_min = float(p.purchased + p.adjusted) * 60
            else:
                consumed_min = self.source_contract.hours_used_minutes or 0
                allowance_min = float(self.source_contract.total_hours) * 60
            if allowance_min > 0:
                pct = 100 * consumed_min / allowance_min
                if pct >= float(overage_pct_threshold):
                    reasons.append(
                        f'contract {self.source_contract.name} at {pct:.0f}% '
                        f'(≥ {overage_pct_threshold}% threshold)'
                    )
        if reasons:
            self.requires_approval = True
            self.approval_reason = '; '.join(reasons)[:200]
            return True
        return False

    def approve(self, *, user):
        """v3.17.228: clear the approval gate. Sets approved_by + approved_at."""
        self._refuse_imported('approved')
        self.requires_approval = False
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(update_fields=['requires_approval', 'approved_by', 'approved_at', 'updated_at'])

    def _next_number(self) -> str:
        year = timezone.localdate().year
        prefix = f'INV-{year}-'
        last = Invoice.objects.filter(invoice_number__startswith=prefix).order_by('-invoice_number').first()
        if last and last.invoice_number:
            try:
                n = int(last.invoice_number.rsplit('-', 1)[-1])
            except ValueError:
                n = 0
        else:
            n = 0
        return f'{prefix}{n + 1:05d}'

    def recompute_totals(self):
        self._refuse_imported('recalculated')
        from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
        sub = Decimal('0')
        taxable_sub = Decimal('0')
        for li in self.line_items.all():
            lt = li.line_total
            sub += lt
            if li.is_taxable:
                taxable_sub += lt
        self.subtotal = sub
        try:
            rate = Decimal(str(self.tax_rate or '0'))
        except (InvalidOperation, ValueError, TypeError):
            rate = Decimal('0')
        # Tax the taxable lines, not the whole subtotal. `is_taxable` is set
        # per line — by the UI, by the quote-to-invoice copy, and explicitly by
        # create_credit_memo — and was previously written and never read, so a
        # mixed invoice taxed labour and reimbursed expenses alongside goods.
        # ROUND_HALF_UP because Decimal defaults to banker's rounding, which
        # disagrees with the accounting providers by a cent on exact half-cent
        # results; `provider_tax_amount` exists to catch that kind of drift.
        self.tax_amount = (taxable_sub * rate).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP)
        # Sales tax (tax app): a tax calculated for exactly these lines (manual
        # rates, Avalara / TaxJar, an exemption or an audited override) wins
        # over rate x taxable lines; tax mode "none" is zero. See docs/TAX.md.
        from tax.services import applied_tax_amount
        _applied = applied_tax_amount(self)
        if _applied is not None:
            self.tax_amount = _applied
        self.total = sub + self.tax_amount
        # Recompute amount_paid from related Payment rows
        paid = sum((Decimal(str(p.amount or '0')) for p in self.payments.all()), Decimal('0'))
        self.amount_paid = paid
        # Auto status update. Deliberately one-way: this method cannot tell a
        # voided payment from an invoice somebody marked paid by hand with no
        # Payment rows behind it — cash, a cheque, or settled straight in the
        # accounting system. Reopening those would restart late fees on invoices
        # that are genuinely settled. `reopen_if_unpaid()` below does the
        # reverse transition, called only where a payment is known to have been
        # removed.
        if self.status not in ('void', 'draft'):
            if paid >= self.total > 0:
                self.status = 'paid'
            elif paid > 0:
                self.status = 'partial'
        self.save(update_fields=['subtotal', 'tax_amount', 'total',
                                 'amount_paid', 'status', 'updated_at'])

    def reopen_if_unpaid(self):
        """Move a Paid/Partial invoice back to open after its payments go away.

        Separate from `recompute_totals()` on purpose. That method runs from
        everywhere and has no idea *why* the total is zero; an invoice marked
        paid by hand never had Payment rows in the first place, and reopening it
        would restart late fees on something genuinely settled. Only a caller
        that just removed a payment knows the difference, so only that caller
        performs this transition.

        Added v3.17.533 after the two-way version of recompute_totals reopened
        hand-marked invoices and tripped the late-fee tests.
        """
        from decimal import Decimal
        from django.utils import timezone as _tz

        if self.status not in ('paid', 'partial'):
            return
        if Decimal(str(self.amount_paid or '0')) > 0:
            return
        self.status = ('overdue'
                       if self.due_date and self.due_date < _tz.localdate()
                       else 'sent')
        self.save(update_fields=['status', 'updated_at'])

    def create_credit_memo(self, *, user=None, reason='', amount=None):
        """Phase 27 v3 (v3.17.264): issue a credit memo against this
        invoice. Returns the new credit-memo Invoice.

        Behavior:
          - The new invoice is `is_credit_memo=True`, `credits_invoice=self`,
            client_org / organization / currency / tax_rate copied from self.
          - If ``amount`` is None: copies all non-credit lines, negating
            unit_price so the totals come out negative.
          - If ``amount`` is set: creates a single InvoiceLineItem with
            unit_price = -amount (used for partial credits / lump-sum
            adjustments).
          - The new memo's invoice_number uses a `CN-YYYY-NNNNN` prefix
            so credit memos sort separately from regular invoices.
        """
        from decimal import Decimal as _D, InvalidOperation, ROUND_HALF_UP
        from psa.billing.imported import refuse_if_imported
        refuse_if_imported(self, 'credited')
        if self.is_credit_memo:
            raise ValueError('Cannot issue a credit memo against another credit memo.')
        if amount is not None:
            try:
                amount = _D(str(amount)).quantize(_D('0.01'), rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError, TypeError):
                raise ValueError('The credit amount is not a number.')
            if amount <= 0:
                raise ValueError('The credit amount must be more than zero.')

        with transaction.atomic():
            # Locked so two clicks (or two staff) cannot both pass the checks
            # below against the same, not-yet-credited invoice.
            source = Invoice.objects.select_for_update().get(pk=self.pk)
            if source.status == 'void':
                raise ValueError(f'{source.invoice_number} is void; there is nothing to credit.')
            if amount is None:
                # A full credit copies every line. A second one — a double
                # click, or a full credit after a partial one — credited the
                # same lines again, and the client's balance went negative by
                # a whole invoice. Partial credits by amount stay allowed past
                # the total: that is account credit, by design (v3.17.578).
                already = source.credited_amount
                if already > 0:
                    remaining = max(_D('0.00'), _D(str(source.total or 0)) - already)
                    raise ValueError(
                        f'{source.invoice_number} already has {already} credited. '
                        f'A full credit would credit those lines again; credit the '
                        f'remaining {remaining} as an amount instead.')
                if _D(str(source.total or 0)) <= 0:
                    raise ValueError(f'{source.invoice_number} has no positive total to credit.')

            memo = Invoice(
                organization=self.organization,
                client_org=self.client_org,
                title=f'Credit Memo for {self.invoice_number}',
                description=(reason or '')[:500],
                status='draft',
                invoice_date=timezone.localdate(),
                currency=self.currency,
                tax_rate=self.tax_rate,
                is_credit_memo=True,
                credits_invoice=self,
                created_by=user,
            )
            # CN- numbers are assigned here, so Invoice.save()'s retry on a
            # duplicate number never ran for credit memos: two memos raised at
            # once could pick the same number and the loser failed with a raw
            # IntegrityError. Same savepoint retry as invoices.
            last_error = None
            for _attempt in range(5):
                memo.invoice_number = self._next_credit_memo_number()
                try:
                    with transaction.atomic():
                        memo.save()
                    last_error = None
                    break
                except IntegrityError as exc:
                    if 'invoice_number' not in str(exc).lower():
                        raise
                    last_error = exc
                    memo.pk = None
            if last_error is not None:
                raise last_error

            if amount is not None:
                InvoiceLineItem.objects.create(
                    invoice=memo,
                    description=(reason or f'Credit memo against {self.invoice_number}')[:300],
                    quantity=1,
                    unit_price=-amount,
                    is_taxable=False,
                    source='manual',
                )
            else:
                for li in self.line_items.all():
                    InvoiceLineItem.objects.create(
                        invoice=memo,
                        description=f'Credit: {li.description}'[:300],
                        quantity=li.quantity,
                        unit_price=-li.unit_price,
                        is_taxable=li.is_taxable,
                        source='manual',
                    )
            memo.recompute_totals()
        return memo

    @classmethod
    def _next_credit_memo_number(cls):
        year = timezone.localdate().year
        prefix = f'CN-{year}-'
        last = cls.objects.filter(invoice_number__startswith=prefix).order_by('-invoice_number').first()
        if last and last.invoice_number:
            try:
                n = int(last.invoice_number.rsplit('-', 1)[-1])
            except ValueError:
                n = 0
        else:
            n = 0
        return f'{prefix}{n + 1:05d}'


class InvoiceLineItem(models.Model):
    SOURCE_CHOICES = [
        ('manual', 'Manual'),
        ('time', 'Time Entry'),
        ('expense', 'Expense'),
        ('quote_line', 'Quote Line'),
        ('contract', 'Contract Period'),
        ('fee', 'Billing-rule fee'),
        # Phase 102.1: an account charge (psa.Charge) bundled into an invoice.
        ('charge', 'Account charge'),
        # 104.2 / 104.3: a deposit or scheduled installment billed, a deposit
        # applied to a later invoice (negative), an approved change order.
        ('deposit', 'Deposit'),
        ('installment', 'Scheduled installment'),
        ('deposit_applied', 'Deposit applied'),
        ('change_order', 'Change order'),
    ]

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='line_items')
    sort_order = models.PositiveIntegerField(default=0)

    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    is_taxable = models.BooleanField(default=True)

    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='manual')
    source_id = models.CharField(max_length=80, blank=True,
        help_text='Loose pointer to the source row id (e.g. time_entry pk)')
    # Phase 102.4: the ticket a line bills work for on a consolidated invoice
    # (several tickets on one invoice), so the lines can be grouped by ticket.
    # Blank on single-ticket and older invoices (Invoice.source_ticket says it).
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='consolidated_invoice_lines',
                               help_text='Ticket this line bills, on a consolidated invoice.')

    # Phase 27 v6 (v3.17.278): per-line GL account mapping. When set,
    # propagated to the accounting provider (QBO `AccountRef` / Xero
    # `AccountCode`) on push so revenue lands in the right ledger.
    gl_account_code = models.CharField(
        max_length=40, blank=True,
        help_text='Provider-side GL account code (QBO Item ref or '
                  'Xero AccountCode). Blank uses the connection default.',
    )

    # Pricing snapshot (pricing app): the price book item this line came
    # from and what it cost / listed at when added. Nullable; lines typed
    # by hand keep working as before, and nothing re-prices a line later.
    price_book_item = models.ForeignKey(
        'pricing.PriceBookItem', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='%(class)s_lines')
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Internal unit cost when the line was priced (snapshot).')
    list_price_snapshot = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Price book list price when the line was priced (snapshot).')
    price_source = models.CharField(max_length=40, blank=True, default='',
        help_text='How the price was resolved, e.g. pricing:price_book.')
    price_resolved_at = models.DateTimeField(null=True, blank=True)
    # Phase 102.10: what the line was built from, as it stood when the line
    # was written (an agreement's usage count with its source and date, a
    # bundled quantity, who typed a manual line). Live sources (time,
    # items, charges) are read from their own records
    # (psa.billing.integrity.describe_lines). Never used for amounts.
    provenance = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'psa_invoice_line_items'
        ordering = ['sort_order', 'pk']
        indexes = [
            # "Is this record billed already?" (psa.billing.billed.billed_exists), asked per time entry and item.
            models.Index(fields=['source', 'source_id'], name='psa_invoice_line_source_idx'),
        ]
        constraints = [
            # Phase 102.1: a charge appears at most once on an invoice. Across
            # invoices the charge's own `invoice` link is the single record
            # (one invoice per charge); a void invoice releases it.
            models.UniqueConstraint(fields=['invoice', 'source', 'source_id'],
                                    condition=models.Q(source='charge'),
                                    name='psa_invoice_line_charge_once'),
        ]

    @classmethod
    def billed_source_ids(cls, source, ids=None):
        """Integer ids of `source` rows (e.g. 'time', 'expense') that already
        sit on a live invoice — one that is neither void nor a credit memo.

        `source_id` is the loose pointer every generator writes; reading it
        keeps a single record of what has been billed (the same choice
        `Project.invoiced_time_entry_ids` made). Voiding an invoice releases
        its entries to be billed again. Pass `ids` to check only those rows.
        """
        from psa.billing.billed import live_lines
        qs = live_lines(source)
        if ids is not None:
            qs = qs.filter(source_id__in=[str(i) for i in ids])
        ids = qs.exclude(source_id='').values_list('source_id', flat=True)
        out = set()
        for raw in ids:
            try:
                out.add(int(raw))
            except (TypeError, ValueError):
                continue
        return out

    @property
    def line_total(self):
        # Half-up to the cent, shared with the other line (core.money, 153.30).
        from core.money import line_total
        return line_total(self.quantity, self.unit_price)

    def __str__(self):
        return f'{self.description} ({self.quantity} × {self.unit_price})'

    def save(self, *args, **kwargs):
        # Roadmap 95.8: imported history has no editable lines.
        from psa.billing.imported import refuse_if_imported
        inv = self._state.fields_cache.get('invoice')  # no extra query when the invoice is loaded
        if inv is None:
            inv = Invoice.all_objects.filter(pk=self.invoice_id).only(
                'origin', 'import_source', 'import_source_number', 'invoice_number').first()
        refuse_if_imported(inv, 'given lines')
        super().save(*args, **kwargs)


class Payment(models.Model):
    """A payment received against an Invoice."""
    METHOD_CHOICES = [
        ('check', 'Check'),
        ('ach', 'ACH'),
        ('credit_card', 'Credit Card'),
        ('wire', 'Wire'),
        ('cash', 'Cash'),
        ('other', 'Other'),
    ]

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_on = models.DateField()
    method = models.CharField(max_length=20, choices=METHOD_CHOICES, default='ach')
    reference = models.CharField(max_length=120, blank=True,
        help_text='Check number, wire confirmation, etc.')
    notes = models.TextField(blank=True)

    # Phase 27 v9 (v3.17.281): bank-account reconciliation hooks.
    # `bank_deposit_batch` — opaque tag a buyer sets to group every
    # payment that landed in a single bank deposit (e.g. "DEP-2026-04-30").
    # `bank_reconciled_at` — stamped when an MSP confirms the deposit
    # appeared in the bank statement; nulls out if the batch is reopened.
    bank_deposit_batch = models.CharField(
        max_length=80, blank=True, db_index=True,
        help_text='Opaque tag grouping payments that share a single '
                  'bank deposit. Used by the bank-reconciliation report.',
    )
    bank_reconciled_at = models.DateTimeField(
        null=True, blank=True,
        help_text='When the deposit batch was confirmed against the '
                  'bank statement.',
    )

    # Phase 44.2 (v3.17.531): which provider payment this row came from.
    # Before this, inbound payments were *inferred* from an invoice balance of
    # zero and written with today's date and method 'other', with nothing tying
    # the row to the real payment. Storing the id makes the sync idempotent and
    # lets a voided provider payment find and remove its local counterpart.
    accounting_provider = models.CharField(
        max_length=50, blank=True,
        help_text='quickbooks_online | xero | etc. Blank for manual entries.')
    accounting_external_id = models.CharField(
        max_length=120, blank=True, db_index=True,
        help_text='Payment ID in the external accounting system.')

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_payments_recorded',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_payments'
        ordering = ['-paid_on', '-created_at']
        constraints = [
            # One local row per provider payment. Without this, re-running the
            # sync would double-count every payment it had already imported.
            models.UniqueConstraint(
                fields=['accounting_provider', 'accounting_external_id'],
                condition=models.Q(accounting_external_id__gt=''),
                name='uniq_payment_per_provider_txn'),
        ]

    def __str__(self):
        return f'{self.amount} on {self.paid_on} ({self.get_method_display()})'

    def save(self, *args, **kwargs):
        # Roadmap 95.8: imported history is never paid in Clientst0r.
        from psa.billing.imported import refuse_if_imported
        refuse_if_imported(self.invoice, 'paid')
        super().save(*args, **kwargs)
        # Refresh the parent invoice's amount_paid + status
        try:
            self.invoice.recompute_totals()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Quote e-signature (Workstream 5)
# ---------------------------------------------------------------------------

class DocumentView(models.Model):
    """Who opened a quote's sign link or an invoice in the portal, per
    recipient: first / last view and how many times (psa.doc_views).

    Written only by the page's interaction beacon (a same-origin POST after
    a person scrolled, clicked or typed), never by the bare page load, so
    link scanners and prefetchers are not counted; staff and automated
    clients are ignored. A quote's shared sign link has one viewer, "the
    link holder"; each per-recipient link (QuoteRecipientLink) is a viewer
    of its own; an invoice is opened by a signed-in portal user, so each
    user is a recipient. Recording a view changes nothing else.
    """
    QUOTE, INVOICE = 'quote', 'invoice'
    DOC_TYPES = [(QUOTE, 'Quote'), (INVOICE, 'Invoice')]

    doc_type = models.CharField(max_length=10, choices=DOC_TYPES)
    object_id = models.PositiveIntegerField()
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                   related_name='+')
    viewer_key = models.CharField(max_length=80, help_text='"link" or "user:<id>"')
    viewer_user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    viewer_label = models.CharField(max_length=255, blank=True)
    first_viewed_at = models.DateTimeField(default=timezone.now)
    last_viewed_at = models.DateTimeField(default=timezone.now)
    view_count = models.PositiveIntegerField(default=1)
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    last_user_agent = models.CharField(max_length=400, blank=True)
    last_nonce = models.CharField(max_length=32, blank=True, editable=False,
                                  help_text='The last counted page load, so a repeated beacon counts once.')

    class Meta:
        db_table = 'psa_document_views'
        ordering = ['-last_viewed_at']
        constraints = [models.UniqueConstraint(fields=['doc_type', 'object_id', 'viewer_key'],
                                               name='psa_docview_unique_viewer')]
        indexes = [models.Index(fields=['doc_type', 'object_id'])]

    def __str__(self):
        return f'{self.doc_type} #{self.object_id} viewed by {self.viewer_label or self.viewer_key}'


class DocumentViewNotice(models.Model):
    """In-app notice for the staff member who created a quote or invoice:
    the customer opened it for the first time (psa.doc_views.notify_owner).
    Counted in the top-bar bell until the user opens the list
    (psa:doc_view_notices), which marks them read."""
    user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='doc_view_notices')
    doc_type = models.CharField(max_length=10, choices=DocumentView.DOC_TYPES)
    object_id = models.PositiveIntegerField()
    number = models.CharField(max_length=50, blank=True)
    title = models.CharField(max_length=255, blank=True)
    client_name = models.CharField(max_length=255, blank=True)
    viewer_label = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_document_view_notices'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', 'read_at'])]

    def __str__(self):
        return f'{self.doc_type} {self.number} opened ({self.user_id})'


class QuoteRecipientLink(models.Model):
    """A sign link of its own for one e-mail recipient of a quote (roadmap
    65.15), issued when the quote is e-mailed. Only an HMAC of the token is
    stored (vault.secret_fields); the e-mail carries the token. It opens the
    same sign page as the shared link, and views and the signature are
    recorded against the recipient it was sent to. The address is the one
    the link was sent to, not a verified identity."""
    TOKEN_PURPOSE = 'psa.quote.recipient_sign'

    quote = models.ForeignKey('Quote', on_delete=models.CASCADE, related_name='recipient_links')
    email = models.EmailField(max_length=254)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_quote_recipient_links'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.quote_id} → {self.email}'

    @classmethod
    def hash_token(cls, raw: str) -> str:
        from vault.secret_fields import hash_token
        return hash_token(raw, cls.TOKEN_PURPOSE)

    @classmethod
    def issue(cls, quote, email, by=None):
        """(link, raw token). The raw token is not stored."""
        import secrets as _secrets
        raw = _secrets.token_urlsafe(32)
        link = cls.objects.create(quote=quote, email=email[:254], token_hash=cls.hash_token(raw),
                                  created_by=by if getattr(by, 'is_authenticated', False) else None)
        return link, raw

    @classmethod
    def resolve(cls, raw: str):
        """The live link for a raw token, or None."""
        if not raw:
            return None
        return (cls.objects.filter(token_hash=cls.hash_token(raw), revoked_at__isnull=True)
                .select_related('quote').first())


class InvoiceViewLink(models.Model):
    """A link that opens one invoice without signing in, for a recipient
    who has no portal account (roadmap 65.15). Issued only when staff tick
    it on the e-mail form; one per recipient; only an HMAC of the token is
    stored (vault.secret_fields). Read-only: the page shows the invoice and
    its PDF, never payments or anything else. Expires after LIFETIME_DAYS,
    and stops working when revoked or the invoice is void."""
    TOKEN_PURPOSE = 'psa.invoice.view_link'
    LIFETIME_DAYS = 60

    invoice = models.ForeignKey('Invoice', on_delete=models.CASCADE, related_name='view_links')
    email = models.EmailField(max_length=254)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_invoice_view_links'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.invoice_id} → {self.email}'

    @classmethod
    def hash_token(cls, raw: str) -> str:
        from vault.secret_fields import hash_token
        return hash_token(raw, cls.TOKEN_PURPOSE)

    @classmethod
    def issue(cls, invoice, email, by=None):
        """(link, raw token). The raw token is not stored."""
        import secrets as _secrets
        from datetime import timedelta as _td
        from psa.billing.imported import refuse_if_imported
        refuse_if_imported(invoice, 'sent')
        raw = _secrets.token_urlsafe(32)
        now = timezone.now()
        link = cls.objects.create(invoice=invoice, email=email[:254], token_hash=cls.hash_token(raw),
                                  created_by=by if getattr(by, 'is_authenticated', False) else None,
                                  created_at=now, expires_at=now + _td(days=cls.LIFETIME_DAYS))
        return link, raw

    @classmethod
    def resolve(cls, raw: str):
        """The live link for a raw token (not revoked, not expired, invoice
        not void or a draft), or None."""
        if not raw:
            return None
        return (cls.objects.filter(token_hash=cls.hash_token(raw), revoked_at__isnull=True,
                                   expires_at__gt=timezone.now())
                .exclude(invoice__status__in=('void', 'draft'))
                .select_related('invoice', 'invoice__client_org', 'invoice__organization').first())


class QuoteSignature(models.Model):
    """Customer signature record for a Quote. Signature drawn on the
    portal sign page is captured as a base64-encoded PNG.
    """
    quote = models.OneToOneField('Quote', on_delete=models.CASCADE,
                                 related_name='signature')
    signed_by_name = models.CharField(max_length=200)
    signed_by_email = models.EmailField()
    signed_by_title = models.CharField(max_length=200, blank=True,
        help_text='Optional — signer\'s job title')
    signature_data = models.TextField(
        help_text='Base64 data URI of the drawn signature (image/png)')
    signed_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)

    # Binding to the exact revision signed. Empty on signatures made before
    # this was recorded (they show as "not bound" and lock nothing).
    content_hash = models.CharField(max_length=64, blank=True,
        help_text='SHA-256 of content_json: the quote exactly as signed')
    content_json = models.TextField(blank=True,
        help_text='Canonical JSON of the quote as signed (number, client, lines, tax, totals)')
    pdf = models.BinaryField(null=True, blank=True, help_text='The quote PDF as the customer saw it')
    pdf_hash = models.CharField(max_length=64, blank=True)
    recipient_link = models.ForeignKey('QuoteRecipientLink', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='+',
                                       help_text='The per-recipient link the signature came through; '
                                                 'blank for the shared sign link.')
    evidence_hash = models.CharField(max_length=64, blank=True,
        help_text='SHA-256 of evidence.json')

    class Meta:
        db_table = 'psa_quote_signatures'

    def __str__(self):
        return f'Signed by {self.signed_by_name} at {self.signed_at:%Y-%m-%d %H:%M}'

    @property
    def is_bound(self) -> bool:
        return bool(self.content_hash)

    def evidence(self) -> dict:
        import hashlib
        q = self.quote
        return {
            'schema': 'clientst0r.quote-signature-evidence.v1',
            'quote': {'id': q.pk, 'number': q.quote_number, 'content_hash': self.content_hash,
                      'pdf_hash': self.pdf_hash},
            'signer': {'name': self.signed_by_name, 'email': self.signed_by_email,
                       'title': self.signed_by_title,
                       'signature_sha256': hashlib.sha256(self.signature_data.encode('utf-8')).hexdigest()
                       if self.signature_data else ''},
            'signed_at': self.signed_at.isoformat() if self.signed_at else '',
            'ip_address': self.ip_address or '',
            'user_agent': self.user_agent,
        }

    def evidence_json(self) -> bytes:
        import json as _json
        return _json.dumps(self.evidence(), sort_keys=True, ensure_ascii=False,
                           separators=(',', ':')).encode('utf-8')

    def verify(self) -> dict:
        """Each stored hash recomputed, plus whether the quote still has the
        content that was signed (`current`)."""
        import hashlib

        def h(b):
            return hashlib.sha256(b or b'').hexdigest()
        if not self.is_bound:
            return {}
        return {'content': h(self.content_json.encode('utf-8')) == self.content_hash,
                'pdf': (not self.pdf_hash) or h(bytes(self.pdf or b'')) == self.pdf_hash,
                'evidence': h(self.evidence_json()) == self.evidence_hash,
                'current': self.quote.content_hash() == self.content_hash}

    def save(self, *args, **kwargs):
        if self.pk and QuoteSignature.objects.filter(pk=self.pk).exclude(content_hash='').exists():
            raise SignedQuoteLocked('A bound quote signature cannot be changed.')
        super().save(*args, **kwargs)
        if self.content_hash and not self.evidence_hash:
            import hashlib
            self.evidence_hash = hashlib.sha256(self.evidence_json()).hexdigest()
            QuoteSignature.objects.filter(pk=self.pk).update(evidence_hash=self.evidence_hash)


# ---------------------------------------------------------------------------
# Charges — direct line entries against a client account, independent of
# invoices. Can be one-off (late fee, credit) or recurring (monthly retainer).
# Charges marked `is_credit=True` reduce the client's outstanding balance.
# A Charge can later be rolled into an invoice; once it is, `invoiced=True`
# and `invoice` points at the invoice that consumed it.
# ---------------------------------------------------------------------------

class Charge(models.Model):
    RECURRENCE_CHOICES = [
        ('once', 'One-time'),
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_charges',
        help_text='MSP tenant',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_client_charges',
    )
    description = models.CharField(max_length=300)
    amount = models.DecimalField(max_digits=12, decimal_places=2,
        help_text='Positive value. Use is_credit to subtract from balance.')
    currency = models.CharField(max_length=8, default='USD')
    charge_date = models.DateField()

    is_credit = models.BooleanField(default=False,
        help_text='Credit/refund — subtracts from the client\'s outstanding balance')
    is_recurring = models.BooleanField(default=False)
    recurrence = models.CharField(max_length=20, choices=RECURRENCE_CHOICES, default='once')
    next_run_at = models.DateField(null=True, blank=True,
        help_text='When the next recurring instance should be created (for is_recurring=True)')

    invoiced = models.BooleanField(default=False)
    invoice = models.ForeignKey('Invoice', on_delete=models.SET_NULL,
                                null=True, blank=True, related_name='charges_consumed')

    notes = models.TextField(blank=True)
    # Phase 102.3: an adjustment made at the Ready for Billing queue is an
    # account charge (or credit) with the reason it was made, optionally for
    # one ticket. It bills like any other charge and never edits the work it
    # adjusts.
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='billing_adjustments')
    adjustment_reason = models.CharField(max_length=500, blank=True, default='')
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='created_psa_charges',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_charges'
        ordering = ['-charge_date', '-created_at']
        indexes = [
            models.Index(fields=['organization', 'client_org', '-charge_date']),
            models.Index(fields=['client_org', 'invoiced']),
            models.Index(fields=['is_recurring', 'next_run_at']),
        ]

    def __str__(self):
        sign = '-' if self.is_credit else '+'
        return f'{sign}{self.amount} {self.currency} — {self.description}'

    @property
    def signed_amount(self):
        from decimal import Decimal
        a = Decimal(str(self.amount or '0'))
        return -a if self.is_credit else a


class CustomerBillingLock(models.Model):
    """Phase 102.1: one row per customer. Every write that turns a customer's
    unbilled work or account charges into an invoice locks it first
    (psa.billing.billed.lock_customer), so two clicks, a retry or two staff
    members bill the same work one after the other, never twice."""
    client_org = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                      related_name='psa_billing_lock')
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_customer_billing_locks'

    def __str__(self):
        return f'billing lock for customer {self.client_org_id}'


class BillingSettingOverride(models.Model):
    """Phase 102.8: a customer's or a contract's own value for a billing
    setting whose install-wide default lives on core.SystemSetting. A blank
    field inherits: contract > customer > Settings → Billing (resolved by
    psa.billing.config.effective). Only the settings that are genuinely
    per-customer / per-contract terms have a field here (approval thresholds
    and late-fee terms); install behaviour (automatic accounting push,
    defaults for new documents) stays global.

    Values are read when an invoice is drafted (approval flag) or when the
    late-fee job runs; changing one never rewrites an existing invoice."""
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                   related_name='psa_billing_overrides')
    contract = models.ForeignKey('psa.Contract', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='billing_overrides')
    # "customer:<id>" or "contract:<id>"; unique on every backend (one row per
    # customer and one per contract).
    scope_key = models.CharField(max_length=40, unique=True, editable=False)
    invoice_approval_threshold_total = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Blank inherits. 0 = no total threshold for this customer / contract.')
    invoice_approval_overage_pct = models.PositiveIntegerField(
        null=True, blank=True, help_text='Blank inherits. 0 = disabled.')
    late_fee_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                       help_text='Blank inherits. 0 = no late fee.')
    late_fee_min_days_overdue = models.PositiveIntegerField(null=True, blank=True, help_text='Blank inherits.')
    # Phase 102.5: the invoice layout for this customer / contract. Blank inherits.
    invoice_presentation = models.CharField(max_length=20, null=True, blank=True,
                                            help_text='Blank inherits the invoice layout.')
    note = models.CharField(max_length=300, blank=True, default='')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    FIELDS = ('invoice_approval_threshold_total', 'invoice_approval_overage_pct', 'late_fee_pct',
              'late_fee_min_days_overdue', 'invoice_presentation')

    class Meta:
        db_table = 'psa_billing_setting_overrides'
        ordering = ['client_org__name', 'contract__name', 'pk']

    def __str__(self):
        return self.scope_label

    @property
    def scope_label(self):
        if self.contract_id:
            return f'{self.client_org.name} — contract {self.contract.name}'
        return f'{self.client_org.name} (customer)'

    def values(self):
        return {f: getattr(self, f) for f in self.FIELDS}

    def save(self, *args, **kwargs):
        if self.contract_id:
            self.client_org_id = self.contract.client_org_id
            self.scope_key = f'contract:{self.contract_id}'
        else:
            self.scope_key = f'customer:{self.client_org_id}'
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = list(set(update_fields) | {'scope_key', 'client_org'})
        return super().save(*args, **kwargs)


class BillingQueueDecision(models.Model):
    """Phase 102.3: a decision about one billable source in the Ready for
    Billing queue. `source`/`source_id` are the invoice line's own pointer
    (InvoiceLineItem.source / source_id; 'milestone' is a project milestone).

    approved: reviewed and ready (still billed only by an explicit draft).
    held:     not billed while the hold lasts (until `hold_until`, or until
              released).
    excluded: never billed until someone includes it again.
    Removing the decision ("include again") is audited like setting it.
    """
    STATE_CHOICES = [('approved', 'Approved'), ('held', 'On hold'), ('excluded', 'Excluded')]
    SOURCE_CHOICES = [('time', 'Time entry'), ('expense', 'Item / expense'), ('fee', 'Billing-rule fee'),
                      ('charge', 'Account charge'), ('milestone', 'Project milestone')]

    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                   related_name='psa_billing_decisions')
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='billing_decisions')
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    source_id = models.CharField(max_length=80)
    state = models.CharField(max_length=10, choices=STATE_CHOICES)
    reason = models.CharField(max_length=500, blank=True, default='')
    hold_until = models.DateField(null=True, blank=True)
    decided_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'psa_billing_queue_decisions'
        constraints = [models.UniqueConstraint(fields=['source', 'source_id'], name='psa_billing_decision_once')]
        indexes = [models.Index(fields=['client_org', 'state'])]

    def __str__(self):
        return f'{self.source}:{self.source_id} {self.state}'

    def withholds(self, today=None):
        """True while this decision keeps the source off invoices."""
        if self.state == 'excluded':
            return True
        if self.state == 'held':
            today = today or timezone.localdate()
            return self.hold_until is None or self.hold_until > today
        return False


class ExtraWorkRequest(models.Model):
    """Phase 102.9: extra work on a ticket the customer is asked to approve
    before it is billed (out-of-scope work under an agreement, parts, a
    larger job). Time entries and item lines linked to the request
    (`time_entries`, `items`) are not billed until it is approved; a
    declined or withdrawn request keeps them off invoices until they are
    unlinked or reclassified.

    The estimate is the customer's price, shown on the portal; cost is never
    stored here. Every change is audited (psa.billing.extra_work).
    """
    STATUS_CHOICES = [
        ('pending', 'Waiting for the customer'),
        ('approved', 'Approved by the customer'),
        ('declined', 'Declined by the customer'),
        ('withdrawn', 'Withdrawn'),
    ]
    ticket = models.ForeignKey('psa.Ticket', on_delete=models.CASCADE, related_name='extra_work_requests')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    title = models.CharField(max_length=200)
    details = models.TextField(blank=True)
    estimate_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                          help_text='Estimated price to the customer.')
    estimate_hours = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    requested_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')
    requested_at = models.DateTimeField(default=timezone.now)
    decided_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default='')
    # The client approval the customer decides in the portal.
    approval = models.ForeignKey('psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')

    class Meta:
        db_table = 'psa_extra_work_requests'
        ordering = ['-requested_at', '-pk']
        indexes = [models.Index(fields=['client_org', 'status']), models.Index(fields=['ticket', 'status'])]

    def __str__(self):
        return f'{self.title} ({self.get_status_display()})'

    @property
    def is_approved(self):
        return self.status == 'approved'


class RecurringBillingRun(models.Model):
    """Phase 102.6: one pass over the agreements' recurring billing, a dry
    run (nothing written but this row) or a live run of the generator.
    `plan` holds one row per agreement looked at: what was (or would be)
    billed, skipped or failed, and why."""
    KIND_CHOICES = [('dry_run', 'Dry run'), ('live', 'Billing run')]
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    as_of = models.DateField()
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    actor = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name='+')
    plan = models.JSONField(default=list, blank=True)
    billed_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    fingerprint = models.CharField(max_length=64, blank=True, default='')

    class Meta:
        db_table = 'psa_recurring_billing_runs'
        ordering = ['-started_at', '-pk']
        indexes = [models.Index(fields=['kind', '-started_at'])]

    def __str__(self):
        return f'{self.get_kind_display()} {self.as_of}'


class RecurringBillingIssue(models.Model):
    """Phase 102.6: a recurring billing problem that needs someone: an
    agreement behind by more than one period, waiting on a signature, an
    invoice that failed to generate or to push to accounting, or one held
    for approval. One open row per (agreement, kind, period) (`key`); a
    later run that bills the period resolves it. Open issues are system
    warnings (core.system_warnings), so the digest emails them."""
    KIND_CHOICES = [
        ('behind', 'More than one period behind'),
        ('unsigned', 'Waiting for the customer\'s signature'),
        ('failed', 'Invoice not generated'),
        ('push_failed', 'Push to accounting failed'),
        ('held', 'Held for approval'),
    ]
    key = models.CharField(max_length=160, unique=True)
    contract = models.ForeignKey('psa.Contract', on_delete=models.CASCADE, related_name='billing_issues')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    period = models.DateField(null=True, blank=True)
    message = models.TextField(blank=True)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    occurrences = models.PositiveIntegerField(default=1)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    resolution = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        db_table = 'psa_recurring_billing_issues'
        ordering = ['resolved_at', '-last_seen']
        indexes = [models.Index(fields=['resolved_at', 'kind'])]

    def __str__(self):
        return f'{self.get_kind_display()}: {self.contract_id} {self.period}'


def get_psa_balance(client_org, *, msp_org=None):
    """Compute the per-client account balance.

    Returns a dict:
      outstanding       — sum of unpaid invoice balances (receivables only)
      credit_total      — sum of unbilled account credits (Charge rows)
      invoice_credits   — sum of credits sitting on invoices: credit memos,
                          and any invoice paid beyond its total
      uninvoiced_charges — sum of unbilled non-credit charges
      net_balance       — outstanding + uninvoiced_charges - credit_total
                          - invoice_credits
      aging             — {0_30: x, 31_60: x, 61_90: x, 90_plus: x}
                           computed from invoice.due_date (or invoice_date when due null)

    There are two kinds of credit in this system and only one of them used to
    count. An account credit is a `Charge` with `is_credit=True`, and it was
    subtracted. A credit memo is an `Invoice` with `is_credit_memo=True` whose
    line prices are negated, so its balance is negative — and the loop below
    skipped every non-positive balance, which meant a credit memo changed
    nothing at all. Issuing a $500 memo against a $2,000 invoice left the
    client account page and the aging report both still showing $2,000 due, so
    the client was chased for money that had already been credited to them.

    An invoice paid beyond its total lands in the same bucket for the same
    reason: the overpayment is money the client is owed.

    The MSP filter is optional — when provided, scopes to that MSP's
    invoices/charges only (matters for multi-tenant SaaS hosting).
    """
    from decimal import Decimal

    inv_qs = Invoice.objects.filter(client_org=client_org).exclude(status='void')
    chg_qs = Charge.objects.filter(client_org=client_org)
    if msp_org is not None:
        inv_qs = inv_qs.filter(organization=msp_org)
        chg_qs = chg_qs.filter(organization=msp_org)

    outstanding = Decimal('0')
    invoice_credits = Decimal('0')
    aging = {'0_30': Decimal('0'), '31_60': Decimal('0'),
             '61_90': Decimal('0'), '90_plus': Decimal('0')}
    today = timezone.localdate()
    for inv in inv_qs:
        bal = Decimal(str(inv.balance or '0'))
        if bal < 0:
            # A credit memo, or an invoice paid beyond its total. Held as a
            # positive magnitude and subtracted below. Deliberately kept out
            # of the aging buckets: a credit is not a receivable and has
            # nothing to age.
            invoice_credits += -bal
            continue
        if bal == 0:
            continue
        outstanding += bal
        anchor = inv.due_date or inv.invoice_date
        if anchor is None:
            aging['0_30'] += bal
            continue
        days = (today - anchor).days
        if days <= 30:
            aging['0_30'] += bal
        elif days <= 60:
            aging['31_60'] += bal
        elif days <= 90:
            aging['61_90'] += bal
        else:
            aging['90_plus'] += bal

    # Phase 102.2: the same "is it billed" rule as invoicing (a charge on a
    # void invoice is unbilled again).
    from psa.billing.billed import unbilled_charges
    credit_total = sum(
        (Decimal(str(c.amount or '0')) for c in unbilled_charges(chg_qs.filter(is_credit=True))),
        Decimal('0'),
    )
    uninvoiced_charges = sum(
        (Decimal(str(c.amount or '0')) for c in unbilled_charges(chg_qs.filter(is_credit=False))),
        Decimal('0'),
    )
    net = outstanding + uninvoiced_charges - credit_total - invoice_credits
    return {
        'outstanding': outstanding,
        'credit_total': credit_total,
        'invoice_credits': invoice_credits,
        'uninvoiced_charges': uninvoiced_charges,
        'net_balance': net,
        'aging': aging,
    }


# ---------------------------------------------------------------------------
# Procurement — Phase 4.1
# ---------------------------------------------------------------------------

class PurchaseRequisition(models.Model):
    """
    Internal request a tech files to buy something. Goes through an
    approval gate before becoming a PurchaseOrder. Lives next to
    Quote/Invoice in feature texture: auto-numbered, line items,
    optional client_org link.
    """
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('submitted', 'Submitted for approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('converted', 'Converted to PO'),
        ('cancelled', 'Cancelled'),
    ]
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_pr_msp',
        help_text='MSP tenant that owns the requisition.',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='psa_pr_client', null=True, blank=True,
        help_text='Optional - bill to / drop-ship to this client.',
    )
    pr_number = models.CharField(max_length=30, unique=True)  # PR-YYYY-NNNNN
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')

    requested_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    requested_at = models.DateTimeField(auto_now_add=True)

    # Approval trail
    approver = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    # Optional ticket / project link (provenance)
    source_ticket = models.ForeignKey(
        'psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='requisitions',
    )
    source_project = models.ForeignKey(
        'psa.Project', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='requisitions',
    )

    # Money totals (computed from line items)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default='USD')

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_purchase_requisitions'
        ordering = ['-requested_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-requested_at']),
            models.Index(fields=['client_org']),
        ]

    def __str__(self):
        return f'{self.pr_number} - {self.title}'

    def save(self, *args, **kwargs):
        if not self.pr_number:
            self.pr_number = self.next_number()
        super().save(*args, **kwargs)

    @classmethod
    def next_number(cls):
        """PR-YYYY-NNNNN, monotonic per year."""
        from django.utils import timezone
        from django.db.models import Max
        year = timezone.localdate().year
        prefix = f'PR-{year}-'
        last = cls.objects.filter(pr_number__startswith=prefix).aggregate(Max('pr_number'))['pr_number__max']
        if not last:
            return f'{prefix}00001'
        try:
            n = int(last.split('-')[-1])
        except (ValueError, IndexError):
            n = 0
        return f'{prefix}{n + 1:05d}'

    def recompute_totals(self):
        # FIN-04: lines and tax rounded to the cent half-up (core.money), like
        # an invoice. Unrounded values were stored as the database rounds them
        # (SQLite: through a float, half-even; MariaDB: half-up), so the same
        # requisition could total a cent differently per backend.
        from decimal import Decimal
        from core.money import money
        subtotal = Decimal('0.00')
        for li in self.line_items.all():
            subtotal += li.line_total
        self.subtotal = subtotal
        self.tax_amount = money(subtotal * (self.tax_rate or Decimal('0')) / Decimal('100'))
        self.total = self.subtotal + self.tax_amount
        return self.total


class PurchaseRequisitionLineItem(models.Model):
    requisition = models.ForeignKey(PurchaseRequisition, on_delete=models.CASCADE,
                                     related_name='line_items')
    description = models.CharField(max_length=300)
    sku = models.CharField(max_length=80, blank=True,
        help_text='Vendor SKU or part number - pre-fills from distributor catalog.')
    distributor_provider = models.CharField(max_length=40, blank=True,
        help_text='Hint: which distributor (ingram/pax8/synnex) carries this SKU.')
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'psa_purchase_requisition_lines'
        ordering = ['sort_order', 'pk']

    @property
    def line_total(self):
        # FIN-04: the invoice line rule (core.money); was the unrounded product.
        from core.money import line_total
        return line_total(self.quantity, self.unit_price)


class PurchaseOrder(models.Model):
    """
    Approved PR converts to a PurchaseOrder issued to a vendor.
    Auto-numbered. Branded PDF + email-to-vendor (mirrors Invoice pattern).
    """
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('sent', 'Sent to vendor'),
        ('acknowledged', 'Vendor acknowledged'),
        ('partial', 'Partially received'),
        ('received', 'Fully received'),
        ('cancelled', 'Cancelled'),
        ('void', 'Void'),
    ]
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_po_msp',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='psa_po_client', null=True, blank=True,
    )
    requisition = models.ForeignKey(
        PurchaseRequisition, on_delete=models.SET_NULL,
        related_name='purchase_orders', null=True, blank=True,
    )
    source_quote = models.ForeignKey(
        'psa.Quote', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='purchase_orders',
        help_text='Phase 4.4: set when this PO was auto-created from an accepted quote.',
    )
    po_number = models.CharField(max_length=30, unique=True)  # PO-YYYY-NNNNN
    # Phase 4.3 — link to assets.Vendor for procurement metadata.
    # vendor_name / email / phone / address remain as snapshot fields so
    # historic POs render correctly even if the vendor row is later edited.
    vendor = models.ForeignKey(
        'assets.Vendor',
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='purchase_orders',
        help_text='Link to assets.Vendor for procurement metadata; '
                  'snapshot fields below are auto-filled at save time.',
    )
    vendor_name = models.CharField(max_length=200)
    vendor_email = models.EmailField(blank=True)
    vendor_phone = models.CharField(max_length=40, blank=True)
    vendor_address = models.TextField(blank=True)

    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')

    # Issue / due dates
    issue_date = models.DateField(null=True, blank=True)
    expected_delivery_date = models.DateField(null=True, blank=True)

    # Drop-ship?
    is_drop_ship = models.BooleanField(default=False,
        help_text='If true, ship-to overrides MSP address with client address.')
    ship_to_name = models.CharField(max_length=200, blank=True)
    ship_to_address = models.TextField(blank=True)

    # Money
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default='USD')

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_purchase_orders'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-created_at']),
            models.Index(fields=['vendor_name']),
        ]

    def __str__(self):
        return f'{self.po_number} - {self.vendor_name}'

    def save(self, *args, **kwargs):
        if not self.po_number:
            self.po_number = self.next_number()
        super().save(*args, **kwargs)

    @classmethod
    def next_number(cls):
        from django.utils import timezone
        from django.db.models import Max
        year = timezone.localdate().year
        prefix = f'PO-{year}-'
        last = cls.objects.filter(po_number__startswith=prefix).aggregate(Max('po_number'))['po_number__max']
        if not last:
            return f'{prefix}00001'
        try:
            n = int(last.split('-')[-1])
        except (ValueError, IndexError):
            n = 0
        return f'{prefix}{n + 1:05d}'

    def recompute_totals(self):
        # FIN-04: see PurchaseRequisition.recompute_totals.
        from decimal import Decimal
        from core.money import money
        subtotal = Decimal('0.00')
        for li in self.line_items.all():
            subtotal += li.line_total
        self.subtotal = subtotal
        self.tax_amount = money(subtotal * (self.tax_rate or Decimal('0')) / Decimal('100'))
        self.total = self.subtotal + self.tax_amount + (self.shipping_cost or Decimal('0'))
        return self.total


class PurchaseOrderLineItem(models.Model):
    po = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='line_items')
    description = models.CharField(max_length=300)
    sku = models.CharField(max_length=80, blank=True)
    distributor_provider = models.CharField(max_length=40, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    received_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0,
        help_text='Phase 4.2 fills this from Receiving.')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'psa_purchase_order_lines'
        ordering = ['sort_order', 'pk']

    @property
    def line_total(self):
        # FIN-04: the invoice line rule (core.money); was the unrounded product.
        from core.money import line_total
        return line_total(self.quantity, self.unit_price)


# ---------------------------------------------------------------------------
# Phase 4.2 — Receiving + back-orders + serial-number capture
# ---------------------------------------------------------------------------

class POReceipt(models.Model):
    """
    A single receiving event against a PurchaseOrder. Multiple receipts
    per PO support partial deliveries — the model captures the moment
    of arrival, not the cumulative state (cumulative state is on
    PurchaseOrderLineItem.received_quantity).
    """
    po = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, related_name='receipts'
    )
    received_at = models.DateTimeField(auto_now_add=True)
    received_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    carrier = models.CharField(max_length=80, blank=True)
    tracking_number = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    is_drop_ship_confirmed = models.BooleanField(
        default=False,
        help_text='When the PO is drop-ship and the client confirmed delivery.',
    )

    class Meta:
        db_table = 'psa_po_receipts'
        ordering = ['-received_at']

    def __str__(self):
        return f'{self.po.po_number} receipt @ {self.received_at:%Y-%m-%d}'


class POReceiptLine(models.Model):
    """
    Per-line receive record. quantity_received MAY be less than the
    PO line's quantity (partial receive). The view that creates
    POReceipt rolls up these into PurchaseOrderLineItem.received_quantity
    so the PO's status flips to partial / received automatically.
    """
    receipt = models.ForeignKey(
        POReceipt, on_delete=models.CASCADE, related_name='lines'
    )
    po_line = models.ForeignKey(
        PurchaseOrderLineItem, on_delete=models.CASCADE, related_name='receipt_lines'
    )
    quantity_received = models.DecimalField(max_digits=10, decimal_places=2)
    serial_numbers = models.JSONField(
        default=list, blank=True,
        help_text='List of serial numbers captured at receive time. '
                  'Auto-create assets.Asset rows when set.',
    )
    notes = models.CharField(max_length=200, blank=True)
    # 73.4: where the received units went. `stock` adds them to the MSP's
    # inventory (one InventoryTransaction per line), `asset` records each
    # serial as a customer asset, `none` records the receipt only (e.g. a
    # drop-shipped order that never touches the shelf).
    DESTINATION_CHOICES = [
        ('stock', 'Added to inventory stock'),
        ('asset', 'Recorded as assets'),
        ('none', 'Receipt only'),
    ]
    destination = models.CharField(max_length=10, choices=DESTINATION_CHOICES, blank=True)
    stock_transaction = models.ForeignKey(
        'inventory.InventoryTransaction', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='po_receipt_lines',
        help_text='The stock movement this receipt line created.',
    )
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='po_receipt_lines',
                                    help_text='Assets created or completed from this line\'s serials.')
    # 73.7: the account charge that billed these units to the customer (Ready
    # for Billing). One-to-one, so a received line is billed at most once.
    customer_charge = models.OneToOneField(
        'psa.Charge', on_delete=models.SET_NULL, null=True, blank=True, related_name='po_receipt_line',
        help_text='The customer charge these received units were billed through.')

    class Meta:
        db_table = 'psa_po_receipt_lines'

    def __str__(self):
        return f'{self.po_line.description}: +{self.quantity_received}'


class POBackOrder(models.Model):
    """
    Tracks the un-received remainder when a partial receipt happens.
    Created automatically from the receiving view when a PO line is
    short. Cleared when the back-order is later filled.
    """
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('filled', 'Filled'),
        ('cancelled', 'Cancelled'),
    ]
    po = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, related_name='back_orders'
    )
    po_line = models.ForeignKey(
        PurchaseOrderLineItem, on_delete=models.CASCADE, related_name='back_orders'
    )
    quantity_outstanding = models.DecimalField(max_digits=10, decimal_places=2)
    expected_delivery_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = 'psa_po_back_orders'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.po.po_number} back-order: {self.po_line.description} ({self.quantity_outstanding})'


class DistributorOrder(models.Model):
    """73.2: a purchase order submitted to a distributor through its API.

    One row per submission attempt. A failed attempt keeps its error and can
    be retried; while one submission is live (submitted / accepted) for an
    order and connection, a second is refused, so a double click never
    orders the goods twice. Status refreshes read the distributor's order
    status API and never change what was ordered."""
    STATE_CHOICES = [
        ('submitted', 'Submitted'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
        ('closed', 'Closed'),
    ]
    LIVE_STATES = ('submitted',)

    po = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='distributor_orders')
    connection = models.ForeignKey('integrations.DistributorConnection', on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='orders')
    connection_name = models.CharField(max_length=255, blank=True)
    provider_type = models.CharField(max_length=50, blank=True)
    state = models.CharField(max_length=12, choices=STATE_CHOICES, default='submitted')
    external_order_id = models.CharField(max_length=120, blank=True)
    distributor_status = models.CharField(max_length=120, blank=True)
    tracking_numbers = models.JSONField(default=list, blank=True)
    lines = models.JSONField(default=list, blank=True, help_text='What was sent: [{sku, qty, line_id}].')
    response = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    submitted_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')
    submitted_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_distributor_orders'
        ordering = ['-submitted_at']
        constraints = [
            models.UniqueConstraint(fields=['po', 'connection'], condition=models.Q(state='submitted'),
                                    name='psa_one_live_distributor_order'),
        ]

    def __str__(self):
        return f'{self.po.po_number} -> {self.connection_name} {self.external_order_id or self.state}'


# ---------------------------------------------------------------------------
# 73.7 — Vendor bills, three-way match, vendor returns (RMA) and credits
# ---------------------------------------------------------------------------

class VendorBill(models.Model):
    """73.7: a vendor's invoice for goods ordered on a purchase order.

    Entered by hand or imported from a distributor's invoice data. Its lines
    point at the purchase order lines (and, optionally, the receipt lines)
    they charge for; psa.vendor_bills checks them against what was ordered
    and received (three-way match) before the bill can be approved, and
    pushes an approved bill to the accounting system once, through the
    accounting outbox (integrations.AccountingSyncJob, kind push_vendor_bill).

    Money is Decimal: subtotal = sum of line totals, total = subtotal + tax +
    shipping - vendor credit applied (VendorCreditApplication)."""
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('approved', 'Approved'),
        ('void', 'Void'),
    ]
    MATCH_CHOICES = [
        ('unchecked', 'Not checked'),
        ('matched', 'Matched'),
        ('mismatch', 'Mismatch'),
    ]
    SOURCE_CHOICES = [
        ('manual', 'Entered by hand'),
        ('distributor', 'Distributor invoice'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='psa_vendor_bills')
    po = models.ForeignKey(PurchaseOrder, on_delete=models.RESTRICT, related_name='vendor_bills')
    vendor = models.ForeignKey('assets.Vendor', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='vendor_bills')
    vendor_name = models.CharField(max_length=200)
    vendor_invoice_number = models.CharField(max_length=80,
                                             help_text="The vendor's own invoice number.")
    bill_date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=8, default='USD')

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    credit_applied = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='draft')
    match_status = models.CharField(max_length=12, choices=MATCH_CHOICES, default='unchecked')
    match_problems = models.JSONField(default=list, blank=True,
                                      help_text='The last three-way match: [{line, kind, message}].')
    match_checked_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=12, choices=SOURCE_CHOICES, default='manual')
    distributor_order = models.ForeignKey(DistributorOrder, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='vendor_bills')

    override_reason = models.TextField(blank=True,
                                       help_text='Why a bill that did not match was approved anyway.')
    approved_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)

    accounting_provider = models.CharField(max_length=50, blank=True)
    accounting_external_id = models.CharField(max_length=120, blank=True)
    last_push_error = models.CharField(max_length=500, blank=True)

    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_vendor_bills'
        ordering = ['-bill_date', '-pk']
        indexes = [
            models.Index(fields=['organization', 'status', '-bill_date']),
            models.Index(fields=['po', 'status']),
        ]

    def __str__(self):
        return f'{self.vendor_name} {self.vendor_invoice_number} ({self.po.po_number})'

    def recompute_totals(self):
        from decimal import Decimal

        from core.money import money
        subtotal = Decimal('0.00')
        for li in self.lines.all():
            subtotal += li.line_total
        credit = Decimal('0.00')
        for app in self.credit_applications.all():
            credit += app.amount
        self.subtotal = money(subtotal)
        self.credit_applied = money(credit)
        self.total = money(self.subtotal + (self.tax_amount or Decimal(0))
                           + (self.shipping_amount or Decimal(0)) - self.credit_applied)
        return self.total


class VendorBillLine(models.Model):
    bill = models.ForeignKey(VendorBill, on_delete=models.CASCADE, related_name='lines')
    po_line = models.ForeignKey(PurchaseOrderLineItem, on_delete=models.RESTRICT, null=True, blank=True,
                                related_name='bill_lines',
                                help_text='Blank = a charge that is not on the purchase order (fails the match).')
    receipt_line = models.ForeignKey(POReceiptLine, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='bill_lines')
    description = models.CharField(max_length=300)
    sku = models.CharField(max_length=80, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    gl_account_code = models.CharField(max_length=40, blank=True,
                                       help_text='Expense account for the accounting push; blank uses the '
                                                 "connection's bill expense account.")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'psa_vendor_bill_lines'
        ordering = ['sort_order', 'pk']

    def __str__(self):
        return f'{self.description} x{self.quantity}'

    @property
    def line_total(self):
        from core.money import line_total
        return line_total(self.quantity, self.unit_price)


class VendorRMA(models.Model):
    """73.7: a return to the vendor of goods received on a purchase order.

    Lines name the receipt lines being returned (never more than was received
    less what other open returns already take back). `credit_expected` is
    what the vendor should credit; `credit_received` is the credit the vendor
    confirmed, which can then be applied to a later bill from the same vendor
    (VendorCreditApplication) until it is used up."""
    STATUS_CHOICES = [
        ('requested', 'Requested'),
        ('authorized', 'Authorized by vendor'),
        ('shipped', 'Shipped back'),
        ('credited', 'Credit received'),
        ('closed', 'Closed'),
        ('rejected', 'Rejected by vendor'),
        ('cancelled', 'Cancelled'),
    ]
    INACTIVE_STATES = ('rejected', 'cancelled')

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='psa_vendor_rmas')
    po = models.ForeignKey(PurchaseOrder, on_delete=models.RESTRICT, related_name='vendor_rmas')
    rma_number = models.CharField(max_length=30, unique=True)  # RMA-YYYY-NNNNN
    vendor_reference = models.CharField(max_length=80, blank=True,
                                        help_text="The vendor's return authorization number.")
    vendor_name = models.CharField(max_length=200)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='requested')
    reason = models.TextField()
    credit_expected = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    credit_received = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_vendor_rmas'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'status'])]

    def __str__(self):
        return f'{self.rma_number} ({self.po.po_number})'

    def save(self, *args, **kwargs):
        if not self.rma_number:
            self.rma_number = self.next_number()
        super().save(*args, **kwargs)

    @classmethod
    def next_number(cls):
        from django.db.models import Max
        from django.utils import timezone
        prefix = f'RMA-{timezone.localdate().year}-'
        last = cls.objects.filter(rma_number__startswith=prefix).aggregate(Max('rma_number'))['rma_number__max']
        try:
            n = int(last.split('-')[-1]) if last else 0
        except (ValueError, IndexError):
            n = 0
        return f'{prefix}{n + 1:05d}'

    @property
    def credit_applied(self):
        from decimal import Decimal
        return sum((a.amount for a in self.credit_applications.all()), Decimal('0.00'))

    @property
    def credit_available(self):
        return (self.credit_received or 0) - self.credit_applied


class VendorRMALine(models.Model):
    rma = models.ForeignKey(VendorRMA, on_delete=models.CASCADE, related_name='lines')
    receipt_line = models.ForeignKey(POReceiptLine, on_delete=models.RESTRICT, related_name='rma_lines')
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_credit = models.DecimalField(max_digits=12, decimal_places=2)
    serial_numbers = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'psa_vendor_rma_lines'

    def __str__(self):
        return f'{self.rma.rma_number}: {self.quantity}'

    @property
    def line_total(self):
        from core.money import line_total
        return line_total(self.quantity, self.unit_credit)


class VendorCreditApplication(models.Model):
    """73.7: part (or all) of a vendor's RMA credit used against a later bill."""
    rma = models.ForeignKey(VendorRMA, on_delete=models.RESTRICT, related_name='credit_applications')
    bill = models.ForeignKey(VendorBill, on_delete=models.CASCADE, related_name='credit_applications')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    applied_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_vendor_credit_applications'
        constraints = [models.UniqueConstraint(fields=['rma', 'bill'], name='psa_one_credit_per_rma_bill')]

    def __str__(self):
        return f'{self.rma.rma_number} -> {self.bill.vendor_invoice_number}: {self.amount}'


# ---------------------------------------------------------------------------
# Phase 6.1 — Change requests with CAB approval workflow
# ---------------------------------------------------------------------------


class ChangeRequest(models.Model):
    """
    A change-management ticket extension. One-to-one with a Ticket whose
    ticket_type slug is 'change'. Captures CAB-relevant metadata that a
    regular ticket doesn't need:
      - Risk classification (low/medium/high/emergency)
      - Implementation + rollback plans
      - Scheduled window
      - Required approvers (set by category/risk)
      - Implementation status (cannot move ticket to 'Implementing'
        without all CAB approvals satisfied)
    """
    RISK_CHOICES = [
        ('low', 'Low - routine, well-tested'),
        ('medium', 'Medium - significant scope'),
        ('high', 'High - service-impacting potential'),
        ('emergency', 'Emergency - out-of-band, post-implement review'),
    ]
    IMPLEMENTATION_STATUS = [
        ('draft', 'Draft'),
        ('pending_cab', 'Pending CAB Approval'),
        ('approved', 'Approved - Ready to Implement'),
        ('rejected', 'Rejected by CAB'),
        ('implementing', 'Implementing'),
        ('verified', 'Verified - Successful'),
        ('failed', 'Failed - Rolled Back'),
        ('cancelled', 'Cancelled'),
    ]

    ticket = models.OneToOneField(
        'psa.Ticket', on_delete=models.CASCADE,
        related_name='change_request',
    )
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_change_requests',
    )

    risk = models.CharField(max_length=20, choices=RISK_CHOICES, default='medium')
    implementation_status = models.CharField(
        max_length=30, choices=IMPLEMENTATION_STATUS, default='draft',
    )

    # CAB members assigned to review this change (multi-approver)
    required_approvers = models.ManyToManyField(
        django_settings.AUTH_USER_MODEL, related_name='+',
        blank=True,
        help_text='Each must approve before the change moves to '
                  'Implementing. Empty = single approver via the '
                  'existing PSAApproval flow.',
    )

    # Plans
    implementation_plan = models.TextField(
        blank=True,
        help_text='Step-by-step plan. Required before submitting to CAB.',
    )
    rollback_plan = models.TextField(
        blank=True,
        help_text='If the change fails, how do we revert? Required for '
                  'high/emergency risk.',
    )
    impact_assessment = models.TextField(blank=True)
    backout_window_minutes = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Maximum minutes the change can run before triggering '
                  'auto-rollback considerations.',
    )

    # Scheduled window
    scheduled_start = models.DateTimeField(null=True, blank=True)
    scheduled_end = models.DateTimeField(null=True, blank=True)
    actual_start = models.DateTimeField(null=True, blank=True)
    actual_end = models.DateTimeField(null=True, blank=True)

    # Outcome
    outcome_summary = models.TextField(blank=True)

    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    decision_note = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_change_requests'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'implementation_status', '-created_at']),
            models.Index(fields=['risk', 'implementation_status']),
        ]

    def __str__(self):
        return f'Change for {self.ticket.ticket_number} ({self.get_risk_display()})'

    @property
    def is_cab_satisfied(self):
        """True when every required_approver has an 'approved' CABVote."""
        required_ids = set(self.required_approvers.values_list('id', flat=True))
        if not required_ids:
            # No CAB members configured - fall back to the existing single
            # PSAApproval check (returns True if there's an approved one).
            return self._fallback_single_approval_satisfied()
        approved_ids = set(
            self.cab_votes.filter(decision='approved').values_list('user_id', flat=True)
        )
        return required_ids.issubset(approved_ids)

    @property
    def has_cab_rejection(self):
        """True if any required approver rejected - terminal."""
        return self.cab_votes.filter(decision='rejected').exists()

    def _fallback_single_approval_satisfied(self):
        """For changes with no required_approvers configured, check if
        any CABVote with decision='approved' exists (lightweight)."""
        return self.cab_votes.filter(decision='approved').exists()

    def can_implement(self):
        """Required gate before flipping ticket status to Implementing."""
        return (
            self.implementation_status == 'approved'
            and not self.has_cab_rejection
            and self.is_cab_satisfied
        )

    def transition_status(self, new_status: str, *, by_user=None,
                          note: str = ''):
        """Phase 20 v8 (v3.17.276): change implementation_status and
        record the transition in `ChangeRequestTransition`. Caller-driven
        hook — direct field edits are still captured by a pre_save signal,
        but going through this method gives a friendly audit trail with a
        note + by_user attribution.
        """
        valid = dict(self.IMPLEMENTATION_STATUS)
        if new_status not in valid:
            raise ValueError(f'Unknown implementation_status: {new_status}')
        prev = self.implementation_status
        if prev == new_status:
            return None  # no-op
        self.implementation_status = new_status
        # Stamp matching timestamps for terminal-ish states
        ts = timezone.now()
        if new_status == 'pending_cab' and not self.submitted_at:
            self.submitted_at = ts
            if by_user is not None:
                self.submitted_by = by_user
        if new_status in ('approved', 'rejected'):
            self.decided_at = ts
            if by_user is not None:
                self.decided_by = by_user
        if new_status == 'implementing' and not self.actual_start:
            self.actual_start = ts
        if new_status in ('verified', 'failed', 'cancelled') and not self.actual_end:
            self.actual_end = ts
        # Suppress the post_save signal's auto-capture so we don't
        # double-record this transition.
        self._suppress_transition_signal = True
        try:
            self.save(update_fields=[
                'implementation_status', 'submitted_at', 'submitted_by',
                'decided_at', 'decided_by', 'actual_start', 'actual_end',
                'updated_at',
            ])
        finally:
            self._suppress_transition_signal = False
        ChangeRequestTransition.objects.create(
            change_request=self,
            from_status=prev,
            to_status=new_status,
            by_user=by_user,
            note=(note or '')[:1000],
        )
        return prev, new_status


class ChangeRequestTransition(models.Model):
    """Phase 20 v8 (v3.17.276): one row per implementation_status
    transition on a ChangeRequest. Powers the change-history viewer +
    enables compliance reporting without scraping AuditLog."""
    change_request = models.ForeignKey(
        ChangeRequest, on_delete=models.CASCADE,
        related_name='transitions',
    )
    from_status = models.CharField(max_length=30)
    to_status = models.CharField(max_length=30)
    by_user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    at = models.DateTimeField(auto_now_add=True)
    note = models.TextField(blank=True)

    class Meta:
        db_table = 'psa_change_request_transitions'
        ordering = ['-at']
        indexes = [
            models.Index(fields=['change_request', '-at']),
        ]

    def __str__(self):
        return f'{self.from_status} → {self.to_status} @ {self.at:%Y-%m-%d %H:%M}'


class CABVote(models.Model):
    """
    Each CAB member's vote on a ChangeRequest. The change is approved
    when every required_approver has an 'approved' vote and zero have
    rejected.
    """
    DECISION_CHOICES = [
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('abstained', 'Abstained'),
    ]
    change_request = models.ForeignKey(
        ChangeRequest, on_delete=models.CASCADE, related_name='cab_votes',
    )
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='+',
    )
    decision = models.CharField(max_length=20, choices=DECISION_CHOICES)
    note = models.TextField(blank=True)
    voted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_cab_votes'
        unique_together = [['change_request', 'user']]
        ordering = ['-voted_at']

    def __str__(self):
        return f'{self.user.username}: {self.get_decision_display()}'


# ---------------------------------------------------------------------------
# Phase 6.2 — Problem records + root-cause analysis
# ---------------------------------------------------------------------------


class Problem(models.Model):
    """
    ITIL Problem record — the underlying cause behind recurring incidents.
    Links N Tickets together so techs can spot patterns. Has a status
    pipeline distinct from any single ticket: investigating -> known_error
    -> resolved.
    """
    STATUS_CHOICES = [
        ('investigating', 'Investigating'),
        ('known_error', 'Known Error - Workaround Available'),
        ('resolved', 'Resolved - Permanent Fix Deployed'),
        ('closed', 'Closed'),
        ('duplicate', 'Duplicate of Another Problem'),
    ]
    PRIORITY_CHOICES = [
        ('critical', 'Critical'),
        ('high', 'High'),
        ('medium', 'Medium'),
        ('low', 'Low'),
    ]
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_problems',
    )
    problem_number = models.CharField(max_length=30, unique=True)  # PRB-YYYY-NNNNN
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='investigating')
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium')

    # Linked tickets (the recurring incidents that surfaced this problem)
    related_tickets = models.ManyToManyField(
        'psa.Ticket', related_name='problems', blank=True,
        help_text='Incidents that share this underlying root cause.',
    )
    duplicate_of = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='duplicates',
        help_text='If this problem turns out to be a duplicate, link to the canonical one.',
    )

    # RCA fields
    symptoms = models.TextField(
        blank=True,
        help_text='What the user / monitoring observed. The problem manifestation.',
    )
    root_cause = models.TextField(
        blank=True,
        help_text='Underlying cause. Required to flip status to known_error or resolved.',
    )
    workaround = models.TextField(
        blank=True,
        help_text='Temporary mitigation. Required when status=known_error.',
    )
    permanent_fix = models.TextField(
        blank=True,
        help_text='Permanent resolution. Required when status=resolved.',
    )
    fix_change_request = models.ForeignKey(
        'psa.ChangeRequest', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='problems_fixed',
        help_text='Optional link to the Change that deployed the permanent fix.',
    )

    # 5 Whys structured analysis
    five_whys = models.JSONField(
        default=list, blank=True,
        help_text='Optional structured 5-whys list - each entry is a string.',
    )

    # Lifecycle
    investigated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    assigned_to = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_problems_owned',
    )
    discovered_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_problems_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_problems'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'status', '-created_at']),
            models.Index(fields=['priority', 'status']),
        ]

    def __str__(self):
        return f'{self.problem_number} - {self.title[:60]}'

    @classmethod
    def next_number(cls):
        from django.utils import timezone
        from django.db.models import Max
        year = timezone.localdate().year
        prefix = f'PRB-{year}-'
        last = cls.objects.filter(problem_number__startswith=prefix).aggregate(
            Max('problem_number'))['problem_number__max']
        if not last:
            return f'{prefix}00001'
        try:
            n = int(last.split('-')[-1])
        except (ValueError, IndexError):
            n = 0
        return f'{prefix}{n + 1:05d}'

    def save(self, *args, **kwargs):
        if not self.problem_number:
            self.problem_number = self.next_number()
        super().save(*args, **kwargs)

    @property
    def related_ticket_count(self):
        return self.related_tickets.count()

    def can_advance_to(self, new_status):
        """Validate state transition + RCA requirements."""
        if new_status == 'known_error':
            return bool(self.root_cause and self.workaround)
        if new_status == 'resolved':
            return bool(self.root_cause and self.permanent_fix)
        return True


class ProblemNote(models.Model):
    """
    Investigation notes on a Problem. Append-only timeline of analysis
    progress. Distinct from ticket comments - these are the trail of
    "what we learned and when" during root-cause analysis.
    """
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='notes')
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    body = models.TextField()
    is_breakthrough = models.BooleanField(
        default=False,
        help_text='Mark when this note records a key analytical finding.',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_problem_notes'
        ordering = ['-created_at']

    def __str__(self):
        return f'Note on {self.problem.problem_number} @ {self.created_at:%Y-%m-%d}'


# ---------------------------------------------------------------------------
# Phase 6.3 — Release management + Service-catalog governance
# ---------------------------------------------------------------------------


class ReleaseWindow(models.Model):
    """
    A scheduled release window — bundles one or more ChangeRequest
    records into a single deployment. Provides freeze flags so other
    techs know not to land additional changes during the window.
    """
    STATUS_CHOICES = [
        ('planned', 'Planned'),
        ('frozen', 'Frozen — In Progress'),
        ('completed', 'Completed'),
        ('rolled_back', 'Rolled Back'),
        ('cancelled', 'Cancelled'),
    ]
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_release_windows',
    )
    release_number = models.CharField(max_length=30, unique=True)  # REL-YYYY-NNNNN
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='planned')

    # Window timing
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    actual_start = models.DateTimeField(null=True, blank=True)
    actual_end = models.DateTimeField(null=True, blank=True)

    # Freeze: when True (or status='frozen'), the engine prevents new
    # changes from being added to this window AND warns when other
    # changes target the same scheduled time.
    is_frozen = models.BooleanField(default=False,
        help_text='When true, no new changes can be added; existing changes locked.')

    # Bundled changes
    changes = models.ManyToManyField(
        'psa.ChangeRequest', related_name='release_windows', blank=True,
    )

    # Rollback
    rollback_plan = models.TextField(
        blank=True,
        help_text='If the release fails, what do we revert? Required '
                  'before status flips to frozen / completed.',
    )
    rolled_back_at = models.DateTimeField(null=True, blank=True)
    rolled_back_reason = models.TextField(blank=True)

    # People
    release_manager = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_release_windows_owned',
    )

    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_release_windows'
        ordering = ['-scheduled_start']
        indexes = [
            models.Index(fields=['organization', 'status', '-scheduled_start']),
            models.Index(fields=['scheduled_start', 'scheduled_end']),
        ]

    def __str__(self):
        return f'{self.release_number} — {self.title[:60]}'

    @classmethod
    def next_number(cls):
        from django.utils import timezone
        from django.db.models import Max
        year = timezone.localdate().year
        prefix = f'REL-{year}-'
        last = cls.objects.filter(release_number__startswith=prefix).aggregate(Max('release_number'))['release_number__max']
        if not last:
            return f'{prefix}00001'
        try:
            n = int(last.split('-')[-1])
        except (ValueError, IndexError):
            n = 0
        return f'{prefix}{n + 1:05d}'

    def save(self, *args, **kwargs):
        if not self.release_number:
            self.release_number = self.next_number()
        super().save(*args, **kwargs)

    @property
    def change_count(self):
        return self.changes.count()

    @property
    def is_currently_active(self):
        from django.utils import timezone
        now = timezone.now()
        return (
            self.status in ('frozen', 'planned')
            and self.scheduled_start <= now <= self.scheduled_end
        )

    def can_advance_to(self, new_status):
        if new_status == 'frozen':
            return self.changes.exists() and bool(self.rollback_plan)
        if new_status == 'completed':
            return self.status in ('frozen', 'planned')
        return True


class ServiceCatalogChange(models.Model):
    """
    A pending edit to a ServiceCatalogItem. When the item has
    requires_approval=True, edits go into this draft model first and
    must be approved before they update the live catalog item.
    Provides full audit trail of who changed what.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending Approval'),
        ('approved', 'Approved & Applied'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ]
    catalog_item = models.ForeignKey(
        'psa.ServiceCatalogItem', on_delete=models.CASCADE,
        related_name='change_proposals',
    )
    proposed_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    proposed_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    reason = models.TextField(blank=True)

    # Snapshot of all editable fields BEFORE + AFTER the change.
    # Stored as JSON so the schema stays flexible if catalog fields evolve.
    before_snapshot = models.JSONField(default=dict, blank=True)
    after_snapshot = models.JSONField(default=dict, blank=True)

    decided_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        db_table = 'psa_service_catalog_changes'
        ordering = ['-proposed_at']
        indexes = [
            models.Index(fields=['catalog_item', 'status']),
            models.Index(fields=['proposed_by', 'status']),
        ]

    def __str__(self):
        return f'Change to {self.catalog_item.name} ({self.get_status_display()})'

    def apply(self, decided_by):
        """Apply the after_snapshot to the catalog_item, mark approved.
        Returns True on success."""
        from django.utils import timezone
        item = self.catalog_item
        for field, value in (self.after_snapshot or {}).items():
            if hasattr(item, field):
                try:
                    setattr(item, field, value)
                except Exception:
                    continue
        item.last_published_at = timezone.now()
        item.last_published_by = decided_by
        item.save()
        # Guided-request availability lists are many-to-many, so they can't
        # be set with setattr above; snapshots carry them as id lists.
        for key, rel in (('include_organization_ids', 'include_organizations'),
                         ('exclude_organization_ids', 'exclude_organizations')):
            if key in (self.after_snapshot or {}):
                ids = [int(i) for i in (self.after_snapshot.get(key) or [])
                       if str(i).isdigit()]
                getattr(item, rel).set(ids)
        self.status = 'approved'
        self.decided_by = decided_by
        self.decided_at = timezone.now()
        self.save()
        return True


# ---------------------------------------------------------------------------
# Phase 7 — Outsourcing: ticket sharing with subcontractor / partner orgs
# ---------------------------------------------------------------------------


class TicketShare(models.Model):
    """
    Records that a Ticket has been shared with an outsourcing partner.
    The partner sees this ticket via their copy of Clientst0r — comments
    + status sync bidirectionally via the partner webhook.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending Acceptance'),
        ('accepted', 'Accepted by Partner'),
        ('declined', 'Declined by Partner'),
        ('completed', 'Work Completed'),
        ('recalled', 'Recalled by Originator'),
    ]
    ticket = models.ForeignKey(
        'psa.Ticket', on_delete=models.CASCADE,
        related_name='shares',
    )
    partner_org = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='inbound_shared_tickets',
        limit_choices_to={'is_outsourcing_partner': True},
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    shared_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    shared_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True,
        help_text='Optional context passed to the partner.')
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'psa_ticket_shares'
        ordering = ['-shared_at']
        unique_together = [['ticket', 'partner_org']]

    def __str__(self):
        return f'{self.ticket.ticket_number} -> {self.partner_org.name}'


# ---------------------------------------------------------------------------
# Phase 10.1 — Email-to-ticket threading: capture every inbound and outbound
# email by Message-ID so replies thread correctly via In-Reply-To/References,
# not just by subject-regex matching.
# ---------------------------------------------------------------------------

class EmailMessage(models.Model):
    """
    One record per email received or sent. Inbound rows are written by the
    `psa_poll_email` poller; outbound rows are written by the threaded-reply
    helper (Phase 10.4). The Message-ID is the join key that lets the next
    inbound reply chain back to the right ticket without depending on the
    customer keeping the `[PSA-YYYY-NNNNNN]` token in the subject line.

    Cross-org isolation is enforced at the (organization, message_id) unique
    constraint: org A's Message-ID never matches when org B receives a reply.
    """
    DIRECTION_CHOICES = [
        ('in', 'Inbound'),
        ('out', 'Outbound'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_email_messages',
    )
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE,
        related_name='email_messages',
        null=True, blank=True,
        help_text='Phase 10.3: NULL only for quarantined inbound mail '
                  'that was rejected before any ticket was created or '
                  'matched. Normal inbound + outbound rows always have '
                  'a ticket.',
    )
    ingestion_config = models.ForeignKey(
        EmailIngestionConfig,
        on_delete=models.SET_NULL, null=True, blank=True,
        related_name='email_messages',
    )

    direction = models.CharField(max_length=3, choices=DIRECTION_CHOICES)
    # v3.17.468 — message_id + in_reply_to reduced from 998 to 255 chars
    # to fit MySQL InnoDB's 3072-byte key limit (see migration 0027).
    # subject reduced to 512 — display fields don't need 998.
    message_id = models.CharField(max_length=255, db_index=True,
        help_text='RFC 5322 Message-ID, including angle brackets')
    in_reply_to = models.CharField(max_length=255, blank=True, db_index=True,
        help_text='Header value if this message replied to another')
    references = models.TextField(blank=True,
        help_text='Whitespace-separated chain of parent Message-IDs')

    from_email = models.CharField(max_length=320, blank=True)
    to_emails = models.JSONField(default=list, blank=True)
    subject = models.CharField(max_length=512, blank=True)

    # Which transport handled this message (issue #142). Blank for legacy rows.
    # Inbound Graph rows are tagged 'graph'; outbound rows record the transport
    # that actually sent them ('smtp' or 'graph').
    transport = models.CharField(max_length=10, blank=True)
    # For inbound Graph messages: the immutable Graph message id, stored so a
    # later staff reply can use POST /messages/{id}/reply and preserve the M365
    # conversation. Immutable ids survive the message moving between folders.
    graph_message_id = models.CharField(max_length=255, blank=True, db_index=True)

    headers_raw = models.TextField(blank=True,
        help_text='Full raw headers; useful for debugging threading + DMARC later')
    body_text = models.TextField(blank=True)
    body_html = models.TextField(blank=True)

    received_at = models.DateTimeField(default=timezone.now, db_index=True)

    # Phase 10.3: quarantine flag for inbound mail that was rejected before
    # ticket creation (auto-responder loop, DMARC fail, spam keywords).
    # Quarantined rows still exist so admins can audit what got filtered.
    # `ticket` may be NULL for quarantined inbound — there's no ticket to
    # attach to.
    was_quarantined = models.BooleanField(default=False, db_index=True,
        help_text='Phase 10.3: True when the message was filtered out of the '
                  'normal ingestion path (auto-responder, DMARC fail, spam).')
    quarantine_reason = models.CharField(max_length=200, blank=True,
        help_text='One-line reason; cross-check raw headers for detail.')

    class Meta:
        db_table = 'psa_email_messages'
        ordering = ['-received_at']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'message_id'],
                name='uniq_psa_email_message_per_org',
            ),
        ]
        indexes = [
            models.Index(fields=['ticket', 'received_at']),
            models.Index(fields=['organization', 'in_reply_to']),
            models.Index(fields=['organization', 'was_quarantined', 'received_at']),
        ]

    def __str__(self):
        return f'[{self.direction}] {self.message_id} -> {self.ticket.ticket_number}'

    @staticmethod
    def parse_references(value: str) -> list[str]:
        """
        References / In-Reply-To are whitespace-separated `<id@host>` tokens.
        Walk the chain right-to-left: the rightmost ID is the immediate parent.
        """
        if not value:
            return []
        return [tok.strip() for tok in value.split() if tok.strip().startswith('<')]


# ---------------------------------------------------------------------------
# Phase 10.3 — Routing rules. Sender-domain → client-org auto-routing so a
# generic MSP help@ mailbox can fan inbound mail out to the right client
# tenant + queue + priority. Lower `order` fires first; first match wins.
# ---------------------------------------------------------------------------

class EmailRoutingRule(models.Model):
    """
    Per-MSP-tenant rule mapping sender-email shape to a client organization
    (and optional queue / priority overrides).

    `sender_domain_glob` matches against the sender's domain (everything
    after the @). Supports plain domains (``acme.com``) and wildcard
    subdomain patterns (``*.acme.com``). Whole-string match on full email
    (``noreply@acme.com``) is also supported by including the @.
    """
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_email_routing_rules',
        help_text='MSP tenant that owns this rule.',
    )
    name = models.CharField(max_length=120,
        help_text='Free-text label shown in the rules list.')
    sender_domain_glob = models.CharField(max_length=200,
        help_text='Match pattern. Examples: "acme.com" (exact domain), '
                  '"*.acme.com" (any subdomain), "noreply@acme.com" '
                  '(specific sender). Case-insensitive.')

    target_client_org = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_routing_targeted_by',
        help_text='Client org to route matching alerts/tickets to.',
    )
    queue_override = models.ForeignKey(
        Queue, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='email_routing_rules',
        help_text='Optional queue override; falls back to the ingestion '
                  'config default when blank.',
    )
    priority_override = models.ForeignKey(
        TicketPriority, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='email_routing_rules',
        help_text='Optional priority override; falls back to the ingestion '
                  'config default when blank.',
    )

    enabled = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=100,
        help_text='Lower fires first; first match wins.')

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_email_routing_rules'
        ordering = ['order', 'name']
        indexes = [
            models.Index(fields=['organization', 'enabled', 'order']),
        ]

    def __str__(self):
        return f'{self.sender_domain_glob} → {self.target_client_org.name}'

    def matches(self, sender_email: str) -> bool:
        """
        True if this rule's pattern matches ``sender_email``. The pattern
        is matched against either the full email (when it contains @) or
        just the domain part (when it doesn't).
        """
        if not sender_email or not self.sender_domain_glob:
            return False
        sender = sender_email.strip().lower()
        pattern = self.sender_domain_glob.strip().lower()
        # Pattern with @ → full-email comparison.
        if '@' in pattern:
            return _glob_match(pattern, sender)
        # Otherwise compare against the domain only.
        if '@' not in sender:
            return False
        domain = sender.split('@', 1)[1]
        return _glob_match(pattern, domain)


def _glob_match(pattern: str, value: str) -> bool:
    """
    Tiny glob matcher: ``*`` matches any number of characters in any
    segment of the value. Used by ``EmailRoutingRule.matches`` and the
    auto-responder detector. Stdlib ``fnmatch`` is fine for this — kept
    explicit so the matching semantics are visible.
    """
    import fnmatch
    return fnmatch.fnmatchcase(value, pattern)


# ---------------------------------------------------------------------------
# Phase 13 v7 (v3.17.266) — Recurring purchase templates
# ---------------------------------------------------------------------------

class RecurringPurchaseTemplate(models.Model):
    """A reusable purchase template that auto-spawns a PurchaseRequisition
    on a schedule. Common case: "Monthly toner refill — 4 units of HP CF410X
    from Distributor X" — the template runs every month and lands a draft PR
    in the queue, ready for the buyer to review and approve."""
    RECURRENCE_CHOICES = [
        ('weekly', 'Weekly'),
        ('biweekly', 'Bi-weekly'),
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('yearly', 'Yearly'),
    ]
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='recurring_purchase_templates',
        help_text='MSP tenant that owns the template.',
    )
    client_org = models.ForeignKey(
        'core.Organization', on_delete=models.SET_NULL,
        related_name='recurring_purchase_templates_for_client',
        null=True, blank=True,
        help_text='Optional bill-to / drop-ship-to client.',
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    vendor_name = models.CharField(max_length=200, blank=True,
        help_text='Snapshot of the target vendor; line items are stored '
                  'as a JSON list of {description, sku, quantity, unit_price}.')
    line_items_snapshot = models.JSONField(
        default=list, blank=True,
        help_text='List of dicts: [{"description":"…","sku":"…",'
                  '"quantity":1,"unit_price":0,"distributor_provider":""}, …]',
    )
    recurrence = models.CharField(max_length=20, choices=RECURRENCE_CHOICES,
                                   default='monthly')
    next_run_at = models.DateField(
        help_text='Next date the cron should spawn a PR from this template.')
    last_run_at = models.DateField(null=True, blank=True)
    enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_recurring_purchase_templates'
        ordering = ['next_run_at', 'name']
        indexes = [
            models.Index(fields=['organization', 'enabled', 'next_run_at']),
        ]

    def __str__(self):
        return f'{self.name} ({self.get_recurrence_display()})'

    @staticmethod
    def _advance(date_in, recurrence: str):
        from datetime import timedelta as _td
        from dateutil.relativedelta import relativedelta as _rd
        if recurrence == 'weekly':
            return date_in + _td(days=7)
        if recurrence == 'biweekly':
            return date_in + _td(days=14)
        if recurrence == 'monthly':
            return date_in + _rd(months=1)
        if recurrence == 'quarterly':
            return date_in + _rd(months=3)
        if recurrence == 'yearly':
            return date_in + _rd(years=1)
        return date_in + _rd(months=1)

    def spawn_pr(self):
        """Create a PurchaseRequisition (draft) from this template's
        snapshot, advance ``next_run_at``, and stamp ``last_run_at``.
        Returns the new PR. Caller is responsible for saving the
        template after — `spawn_pr()` does that itself."""
        from datetime import date as _d
        from decimal import Decimal as _D
        from django.db import transaction

        # One transaction (153.85, RUN-11): a snapshot value that does not
        # parse used to leave the requisition (and its first lines) behind
        # with the template not advanced, so a partial draft every day.
        with transaction.atomic():
            return self._spawn_pr(_d, _D)

    def _spawn_pr(self, _d, _D):
        pr = PurchaseRequisition.objects.create(
            organization=self.organization,
            client_org=self.client_org,
            title=self.name,
            description=(self.description or
                         f'Auto-spawned from recurring template "{self.name}"')[:5000],
            status='draft',
        )
        for li in self.line_items_snapshot or []:
            PurchaseRequisitionLineItem.objects.create(
                requisition=pr,
                description=str(li.get('description') or '')[:300],
                sku=str(li.get('sku') or '')[:80],
                distributor_provider=str(li.get('distributor_provider') or '')[:40],
                quantity=_D(str(li.get('quantity') or '1')),
                unit_price=_D(str(li.get('unit_price') or '0')),
            )
        # Recompute totals from the line items
        total = sum((li.line_total for li in pr.line_items.all()), _D('0'))
        pr.subtotal = total
        pr.total = total  # tax left at 0 for templates
        pr.save(update_fields=['subtotal', 'total', 'updated_at'])

        self.last_run_at = timezone.localdate()
        self.next_run_at = self._advance(self.next_run_at, self.recurrence)
        self.save(update_fields=['last_run_at', 'next_run_at', 'updated_at'])
        return pr


# ---------------------------------------------------------------------------
# Phase 21 v13 (v3.17.311) — Site check-in / check-out (Field Mode).
# ---------------------------------------------------------------------------

class TicketKitItem(models.Model):
    """Phase 46 (v3.17.533): something the tech has to take to this job.

    One flat list covering three different things, because that is how it is
    read — a tech looks at one list before leaving, not three. `kind` says which
    of the two foreign keys is meaningful, or neither for a free-text line.

    Attached to the ticket rather than to the scheduled visit so the list
    survives rescheduling and shows wherever the ticket does. A ticket needing
    genuinely different kit on different days is better modelled as two tickets.
    """
    KIND_TOOL = 'tool'
    KIND_INVENTORY = 'inventory'
    KIND_OTHER = 'other'
    KIND_CHOICES = [
        (KIND_TOOL, 'Tool'),
        (KIND_INVENTORY, 'Inventory item'),
        (KIND_OTHER, 'Other / not stocked'),
    ]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_ticket_kit_items',
    )
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name='kit_items',
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)

    tool = models.ForeignKey(
        'inventory.Tool', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ticket_kit_items',
    )
    inventory_item = models.ForeignKey(
        'inventory.InventoryItem', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='ticket_kit_items',
    )
    # Free text for an 'other' line, and a copy of the name for the other two.
    # Denormalised on purpose: the FKs are SET_NULL, and a packing list that
    # goes blank because somebody retired a tool is worse than a stale label.
    description = models.CharField(max_length=255, blank=True)

    quantity = models.PositiveIntegerField(default=1)
    notes = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveIntegerField(default=0)

    # The point of the feature: a tech ticks things off while loading the van.
    packed = models.BooleanField(default=False)
    packed_at = models.DateTimeField(null=True, blank=True)
    packed_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_kit_items_packed',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_ticket_kit_items'
        ordering = ['sort_order', 'kind', 'pk']
        indexes = [
            models.Index(fields=['ticket', 'kind']),
            models.Index(fields=['organization', 'packed']),
        ]
        constraints = [
            # The same tool or part listed twice on one ticket is a data-entry
            # slip, not a request for two lines. Quantity is the way to ask for
            # more than one.
            models.UniqueConstraint(
                fields=['ticket', 'tool'],
                condition=models.Q(tool__isnull=False),
                name='uniq_kit_tool_per_ticket'),
            models.UniqueConstraint(
                fields=['ticket', 'inventory_item'],
                condition=models.Q(inventory_item__isnull=False),
                name='uniq_kit_item_per_ticket'),
        ]

    def __str__(self):
        return f'{self.quantity}x {self.label}'

    @property
    def label(self) -> str:
        """What to show. Falls back to the stored copy if the row is gone."""
        if self.kind == self.KIND_TOOL and self.tool_id:
            return str(self.tool)
        if self.kind == self.KIND_INVENTORY and self.inventory_item_id:
            return self.inventory_item.name
        return self.description or '(unnamed)'

    @property
    def where(self) -> str:
        """Where to find it — the other half of "what to take"."""
        if self.kind == self.KIND_TOOL and self.tool_id:
            return self.tool.home
        if self.kind == self.KIND_INVENTORY and self.inventory_item_id:
            location = getattr(self.inventory_item, 'location', None)
            return location.name if location else ''
        return ''

    @property
    def stock_shortfall(self) -> int:
        """How many short stock is for this line, or 0.

        Only meaningful for inventory: telling a tech to take eight of
        something there are three of is the failure this list exists to avoid.
        """
        if self.kind != self.KIND_INVENTORY or not self.inventory_item_id:
            return 0
        available = self.inventory_item.quantity or 0
        return max(0, self.quantity - available)

    def clean(self):
        """Keep `kind` and the foreign keys honest.

        Without this a row can claim to be a tool while carrying an inventory
        item, and every reader downstream has to second-guess it.
        """
        from django.core.exceptions import ValidationError

        if self.kind == self.KIND_TOOL:
            if not self.tool_id:
                raise ValidationError({'tool': 'A tool line needs a tool.'})
            if self.inventory_item_id:
                raise ValidationError(
                    {'inventory_item': 'A tool line cannot also carry an inventory item.'})
        elif self.kind == self.KIND_INVENTORY:
            if not self.inventory_item_id:
                raise ValidationError(
                    {'inventory_item': 'An inventory line needs an item.'})
            if self.tool_id:
                raise ValidationError(
                    {'tool': 'An inventory line cannot also carry a tool.'})
        else:
            if self.tool_id or self.inventory_item_id:
                raise ValidationError(
                    'An "other" line must not reference a tool or inventory item.')
            if not (self.description or '').strip():
                raise ValidationError(
                    {'description': 'Describe the item so the tech knows what to bring.'})

    def save(self, *args, **kwargs):
        # Keep the display copy in step so `label` survives the FK being nulled.
        if self.kind == self.KIND_TOOL and self.tool_id:
            self.description = str(self.tool)[:255]
        elif self.kind == self.KIND_INVENTORY and self.inventory_item_id:
            self.description = self.inventory_item.name[:255]
        super().save(*args, **kwargs)


class TicketAppointment(models.Model):
    """Phase 114.1: a ticket's scheduled time with a technician.

    Separate from the ticket's due dates (its SLA deadlines): a ticket with a
    due date is not scheduled until it has an appointment. A ticket may have
    several (a second visit). Created and changed only through
    psa.dispatch (permissions, conflicts, concurrency, audit); the dispatch
    board shows them. `version` goes up on every change so a dispatcher
    working from an older copy is told instead of overwriting; returning a
    ticket to the queue sets status=cancelled rather than deleting the row,
    so other open boards see the change and undo can restore it.
    """
    STATUS_SCHEDULED = 'scheduled'
    STATUS_COMPLETED = 'completed'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_SCHEDULED, 'Scheduled'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_CANCELLED, 'Returned to the queue'),
    ]
    MODE_CHOICES = [('remote', 'Remote'), ('onsite', 'Onsite')]

    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, related_name='psa_ticket_appointments')
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='appointments')
    technician = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='psa_ticket_appointments')
    start = models.DateTimeField()
    end = models.DateTimeField()
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default='remote')
    site = models.ForeignKey(
        'locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='psa_ticket_appointments', help_text='Where an onsite visit takes place')
    notes = models.TextField(blank=True, max_length=2000, help_text='Dispatch notes for the technician')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_SCHEDULED)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_ticket_appointments'
        ordering = ['start']
        indexes = [
            models.Index(fields=['technician', 'start']),
            models.Index(fields=['start', 'end']),
            models.Index(fields=['ticket', 'status']),
            models.Index(fields=['updated_at']),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(end__gt=models.F('start')),
                                   name='psa_appt_end_after_start'),
        ]

    def __str__(self):
        return f'{self.ticket_id} {self.technician_id} {self.start:%Y-%m-%d %H:%M}'

    @property
    def duration_minutes(self):
        return int((self.end - self.start).total_seconds() // 60)


class SiteVisit(models.Model):
    """A tech's "I have arrived / I have left" record against an active
    ticket. Distinct from the generic Timeclock because it captures
    per-ticket onsite-duration evidence usable for billing line items
    and SLA forensics.

    Lifecycle:
      open (checked in) → closed (checked out)
    `duration_minutes` is computed at checkout. Open visits show on
    the dispatcher dashboard as "tech is currently onsite at X."
    """
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_site_visits',
    )
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name='site_visits',
    )
    technician = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_site_visits',
    )

    checked_in_at = models.DateTimeField(auto_now_add=True)
    checked_out_at = models.DateTimeField(null=True, blank=True)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)

    # Geolocation captured from the PWA at check-in / check-out
    arrival_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                        null=True, blank=True)
    arrival_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                        null=True, blank=True)
    departure_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                          null=True, blank=True)
    departure_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                          null=True, blank=True)
    # 21.13: accuracy radius (metres) of each fix; null when no fix was taken.
    arrival_accuracy_m = models.PositiveIntegerField(null=True, blank=True)
    departure_accuracy_m = models.PositiveIntegerField(null=True, blank=True)

    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'psa_site_visits'
        ordering = ['-checked_in_at']
        indexes = [
            models.Index(fields=['ticket', '-checked_in_at']),
            models.Index(fields=['technician', '-checked_in_at']),
            models.Index(fields=['organization', 'checked_out_at']),
        ]

    def __str__(self):
        state = 'open' if self.checked_out_at is None else f'{self.duration_minutes}m'
        return f'{self.technician} @ {self.ticket.ticket_number} ({state})'

    @property
    def is_open(self):
        return self.checked_out_at is None

    def check_out(self, *, lat=None, lng=None, notes='', accuracy_m=None, at=None):
        """Mark the visit closed and compute `duration_minutes`. `at` is the
        time the technician left (an offline check-out synced later); never
        before the check-in."""
        from django.utils import timezone as _tz
        if self.checked_out_at:
            return False  # already checked out
        self.checked_out_at = max(at or _tz.now(), self.checked_in_at)
        if lat is not None:
            self.departure_lat = lat
        if lng is not None:
            self.departure_lng = lng
        if accuracy_m is not None:
            self.departure_accuracy_m = accuracy_m
        if notes:
            self.notes = (self.notes + ('\n' if self.notes else '')
                          + notes)[:5000]
        delta = self.checked_out_at - self.checked_in_at
        self.duration_minutes = max(0, int(delta.total_seconds() / 60))
        self.save(update_fields=[
            'checked_out_at', 'departure_lat', 'departure_lng', 'departure_accuracy_m',
            'duration_minutes', 'notes',
        ])
        return True


# ---------------------------------------------------------------------------
# Phase 21 v14 (v3.17.311) — Mileage and trip logging.
# ---------------------------------------------------------------------------

class MileageLog(models.Model):
    """Per-tech / per-ticket trip log. Auto-distance is computed by the
    haversine formula against the previous SiteVisit's departure
    coordinates when the new SiteVisit's arrival lands; manual entries
    bypass the geo computation."""
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='psa_mileage_logs',
    )
    ticket = models.ForeignKey(
        Ticket, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='mileage_logs',
    )
    technician = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='psa_mileage_logs',
    )

    trip_date = models.DateField()
    miles = models.DecimalField(max_digits=8, decimal_places=2,
                                  help_text='Distance in miles')
    is_auto = models.BooleanField(
        default=False,
        help_text='True when computed from geofences; False when entered manually.',
    )
    start_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                      null=True, blank=True)
    start_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                      null=True, blank=True)
    end_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                    null=True, blank=True)
    end_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                    null=True, blank=True)
    purpose = models.CharField(
        max_length=200, blank=True,
        help_text='Optional label, e.g. "Onsite at ACME / Boston site"',
    )
    notes = models.TextField(blank=True)
    # 21.14: an automatic trip is the straight-line distance between the
    # previous visit's departure and this visit's arrival. A technician may
    # correct it (road distance); the computed figure is kept.
    from_visit = models.ForeignKey(
        'psa.SiteVisit', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    to_visit = models.ForeignKey(
        'psa.SiteVisit', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='arrival_trips')
    computed_miles = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        help_text='Straight-line distance computed for an automatic trip, kept when corrected.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        db_table = 'psa_mileage_logs'
        ordering = ['-trip_date', '-created_at']
        indexes = [
            models.Index(fields=['technician', '-trip_date']),
            models.Index(fields=['organization', '-trip_date']),
        ]

    def __str__(self):
        kind = 'auto' if self.is_auto else 'manual'
        return f'{self.miles} mi ({kind}) on {self.trip_date}'

    @staticmethod
    def haversine_miles(lat1, lng1, lat2, lng2):
        """Great-circle distance between two lat/lng pairs, in miles.
        Used by the auto-distance hook on SiteVisit check-in.
        Returns 0 if any coordinate is None."""
        from math import radians, sin, cos, asin, sqrt
        if any(v is None for v in (lat1, lng1, lat2, lng2)):
            return 0
        lat1, lng1, lat2, lng2 = (float(lat1), float(lng1),
                                    float(lat2), float(lng2))
        R_miles = 3958.8
        dlat = radians(lat2 - lat1)
        dlng = radians(lng2 - lng1)
        a = (sin(dlat / 2) ** 2 +
             cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2)
        return round(2 * R_miles * asin(sqrt(a)), 2)


# ---------------------------------------------------------------------------
# Phase 21 v7 (v3.17.312) — Technician completion signature.
# ---------------------------------------------------------------------------

class TicketSignature(models.Model):
    """Customer / on-site sign-off captured on the PWA completion screen.
    Mirrors `QuoteSignature` shape; one-to-one per ticket.

    The `signature_data` is a base64 data URI of the PNG drawn on a
    canvas pad. Stored verbatim — no server-side rendering needed.
    """
    ticket = models.OneToOneField(
        Ticket, on_delete=models.CASCADE,
        related_name='completion_signature',
    )
    signed_by_name = models.CharField(max_length=200)
    signed_by_title = models.CharField(max_length=200, blank=True)
    signature_data = models.TextField(
        help_text='Base64 data URI of the drawn signature (image/png)',
    )
    signed_at = models.DateTimeField(auto_now_add=True)
    captured_lat = models.DecimalField(max_digits=10, decimal_places=7,
                                          null=True, blank=True)
    captured_lng = models.DecimalField(max_digits=11, decimal_places=7,
                                          null=True, blank=True)
    captured_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )

    class Meta:
        db_table = 'psa_ticket_signatures'
        indexes = [
            models.Index(fields=['ticket']),
        ]

    def __str__(self):
        return f'{self.ticket.ticket_number} signed by {self.signed_by_name} @ {self.signed_at:%Y-%m-%d}'


# ---------------------------------------------------------------------------
# Phase 21 v8 (v3.17.312) — Onsite checklist enforcement.
# ---------------------------------------------------------------------------

class TicketChecklistItem(models.Model):
    """Per-ticket checklist step. The `Ticket.has_outstanding_checklist`
    property is True until every required, applicable step is settled.

    Phase 115.7 / 115.8 (Service Intelligence, Workflow Intelligence): the
    item is the per-ticket step of checklists and process flows. `status` is
    the step's state; `is_completed` stays the "settled" flag every older
    reader uses (True for done, failed, skipped and not applicable), and
    `save()` keeps the two in step for writers that only set
    `is_completed`. The rules for changing a step live in
    service_intelligence.workflows (dependencies, branches, evidence,
    reasons, approval, audit)."""
    STATUS_PENDING = 'pending'
    STATUS_DONE = 'done'
    STATUS_SKIPPED = 'skipped'
    STATUS_FAILED = 'failed'
    STATUS_NOT_APPLICABLE = 'not_applicable'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_DONE, 'Done'),
        (STATUS_SKIPPED, 'Skipped'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_NOT_APPLICABLE, 'Not applicable'),
    ]
    OUTCOME_CHOICES = [('', 'No outcome'), ('pass', 'Pass'), ('fail', 'Fail')]
    BRANCH_CHOICES = [
        ('', 'Always (after the step it depends on)'),
        ('pass', 'Only when that step passed'),
        ('fail', 'Only when that step failed'),
    ]

    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE,
        related_name='checklist_items',
    )
    label = models.CharField(max_length=300)
    is_required = models.BooleanField(default=True)
    is_completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    sort_order = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Phase 115.7 — step details.
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    outcome = models.CharField(max_length=4, choices=OUTCOME_CHOICES, blank=True, default='')
    description = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    rollback_instructions = models.TextField(blank=True)
    procedure_reference = models.CharField(max_length=300, blank=True,
                                           help_text='Reference only; nothing is run from a checklist.')
    assigned_to = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    estimated_minutes = models.PositiveIntegerField(null=True, blank=True)
    actual_minutes = models.PositiveIntegerField(null=True, blank=True)
    skip_reason = models.TextField(blank=True)
    failure_reason = models.TextField(blank=True)
    requires_evidence = models.BooleanField(default=False)
    evidence_note = models.TextField(blank=True)
    evidence_attachment = models.ForeignKey(
        'psa.TicketAttachment', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    requires_customer_ack = models.BooleanField(default=False)
    customer_acknowledged = models.BooleanField(default=False)
    customer_acknowledged_at = models.DateTimeField(null=True, blank=True)
    requires_approval = models.BooleanField(default=False)
    approved_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='+',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    # Phase 115.8 — dependencies and IF/THEN branches.
    depends_on = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='dependents',
    )
    branch_on = models.CharField(max_length=4, choices=BRANCH_CHOICES, blank=True, default='')
    na_by_branch = models.BooleanField(
        default=False, help_text='Set not applicable because its branch was not taken (undone on reopen).')
    awaiting_branch = models.BooleanField(
        default=False, help_text='On a branch (or below one) whose deciding step has no outcome yet.')
    kb_article = models.ForeignKey('docs.Document', on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL,
                              null=True, blank=True, related_name='+')
    source_template = models.ForeignKey(
        'service_intelligence.ChecklistTemplate', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='ticket_steps',
    )
    source_template_version = models.PositiveIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)
    # Phase 115.9 — onsite visit phase (the visit sheet groups steps by it).
    PHASE_CHOICES = [('', 'Any time'), ('pre', 'Before the visit'), ('onsite', 'On site'),
                     ('post', 'After the visit')]
    phase = models.CharField(max_length=8, choices=PHASE_CHOICES, blank=True, default='')

    class Meta:
        db_table = 'psa_ticket_checklist_items'
        ordering = ['sort_order', 'pk']
        indexes = [
            models.Index(fields=['ticket', 'is_completed']),
        ]

    def __str__(self):
        check = '☑' if self.is_completed else '☐'
        return f'{check} {self.label}'

    @staticmethod
    def outstanding_q(prefix=''):
        """Q for steps that block closing: required, not settled, and not
        waiting for a branch decision. (A branch that was not taken is
        settled as not applicable, with everything below it.)"""
        from django.db.models import Q
        return Q(**{f'{prefix}is_required': True, f'{prefix}is_completed': False,
                    f'{prefix}awaiting_branch': False})

    @property
    def branch_state(self):
        """'none' (not on an undecided or untaken branch), 'taken',
        'awaiting' or 'not_taken'. Reads `depends_on` for branch steps
        (select_related it when listing)."""
        if self.na_by_branch:
            return 'not_taken'
        if self.awaiting_branch:
            return 'awaiting'
        if self.branch_on and self.depends_on_id:
            return 'taken'
        return 'none'

    @property
    def blocks_close(self):
        return self.is_required and not self.is_completed and not self.awaiting_branch

    def save(self, *args, **kwargs):
        # Writers from before 115.7 only set is_completed: keep status in step.
        if self.is_completed and self.status == self.STATUS_PENDING:
            self.status = self.STATUS_DONE
        elif not self.is_completed and self.status != self.STATUS_PENDING:
            self.status = self.STATUS_PENDING
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and 'is_completed' in update_fields and 'status' not in update_fields:
            kwargs['update_fields'] = list(update_fields) + ['status']
        super().save(*args, **kwargs)

    def complete(self, *, user=None):
        from django.utils import timezone as _tz
        if self.is_completed:
            return False
        self.is_completed = True
        self.status = self.STATUS_DONE
        self.completed_at = _tz.now()
        self.completed_by = user
        self.save(update_fields=['is_completed', 'status', 'completed_at',
                                  'completed_by'])
        return True


# ---------------------------------------------------------------------------
# Phase 21 v9 (v3.17.313) — Web Push notifications.
# ---------------------------------------------------------------------------

class WebPushSubscription(models.Model):
    """A browser's Web Push subscription endpoint registered by the
    PWA. The mobile dispatcher calls `send_push(subscription, payload)`
    to deliver a notification (e.g. "New ticket assigned to you").

    Signed with the install's own key pair (`WebPushVapidKey`).
    """
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='web_push_subscriptions',
    )
    endpoint = models.URLField(
        max_length=600,
        help_text='Browser-issued push endpoint URL.',
    )
    p256dh_key = models.CharField(
        max_length=200,
        help_text='Public key from the browser (base64).',
    )
    auth_secret = EncryptedTextField(
        help_text='Auth secret from the browser (base64). Encrypted at rest.',
    )
    user_agent = models.CharField(max_length=400, blank=True)
    is_active = models.BooleanField(default=True)
    last_delivery_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_web_push_subscriptions'
        unique_together = [['user', 'endpoint']]
        indexes = [
            models.Index(fields=['user', 'is_active']),
        ]

    def __str__(self):
        return f'{self.user} push @ {self.endpoint[:60]}…'

    def send(self, *, title: str, body: str = '', url: str = ''):
        """Deliver one notification to this subscription now (blocking,
        bounded timeouts) and return a result dict. Callers on a request
        path use `psa.webpush.notify_user`, which delivers off the request
        on a background thread. The VAPID key pair is
        generated once per install (psa.webpush.vapid_keys)."""
        from . import webpush
        return webpush.deliver(self, {'title': title, 'body': body, 'url': url})


# ---------------------------------------------------------------------------
# 21.1 / 21.6 / 21.9 — Field Mode preferences, offline sync receipts, VAPID.
# ---------------------------------------------------------------------------

class FieldModePreference(models.Model):
    """A technician's own Field Mode choices. Location is captured only
    while `location_consent` is on; nothing in the app requires it."""
    user = models.OneToOneField(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='field_mode_preference')
    location_consent = models.BooleanField(
        default=False,
        help_text='Attach the device location to timer start/stop and site check-in/out.')
    location_consent_changed_at = models.DateTimeField(null=True, blank=True)
    push_assignments = models.BooleanField(
        default=True,
        help_text='Send a browser notification when a ticket is assigned or scheduled for me.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_field_mode_preferences'

    def __str__(self):
        return f'Field mode for {self.user}'

    @classmethod
    def for_user(cls, user):
        pref = cls.objects.filter(user=user).first()
        return pref or cls(user=user)


class FieldSyncReceipt(models.Model):
    """One field action replayed from a device's offline queue. The client
    sends a random `client_id` with every queued action; a second delivery
    of the same id (a retry after a lost response) is answered without
    acting twice."""
    user = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='+')
    client_id = models.CharField(max_length=64)
    action = models.CharField(max_length=40)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_field_sync_receipts'
        unique_together = [['user', 'client_id']]

    def __str__(self):
        return f'{self.action} {self.client_id}'


class WebPushVapidKey(models.Model):
    """The install's VAPID key pair for Web Push, generated on first use
    (or carried over from the environment by 0132, 59.26). One row; replacing
    it ends every browser subscription."""
    public_key = models.CharField(max_length=120, help_text='Uncompressed P-256 point, base64url.')
    private_key = EncryptedTextField(help_text='PKCS#8 PEM. Encrypted at rest.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_web_push_vapid_keys'

    def __str__(self):
        return f'VAPID key {self.public_key[:12]}…'


class EmailOutboundJob(models.Model):
    """Issue #142 (outbound) — a durable, idempotent outbound-send record for
    the Microsoft Graph transport.

    Graph send actions return HTTP 202 Accepted (queued for processing, NOT a
    delivery confirmation), and can fail transiently (429/5xx), so outbound
    Graph sends go through this job:
      * idempotency_key + a locking status transition prevent duplicate sends,
      * transient failures retry with backoff (honoring Retry-After),
      * permanent auth/validation errors fail fast,
      * a read-timeout AFTER submission is marked 'uncertain' and never auto-resent.

    The row also serves as the outbound audit trail (tenant, mailbox, sender,
    recipients, ticket, Graph operation + request id, submission time, result,
    error category, retry count). Full message bodies are stored here only so
    the send can be retried — they are never written to the application log.

    SMTP outbound stays synchronous and does NOT create a job (existing behavior
    is unchanged).
    """
    STATUS_QUEUED = 'queued'
    STATUS_SENDING = 'sending'
    STATUS_SENT = 'sent'
    STATUS_FAILED = 'failed'
    STATUS_UNCERTAIN = 'uncertain'
    STATUS_CHOICES = [
        (STATUS_QUEUED, 'Queued'),
        (STATUS_SENDING, 'Sending'),
        (STATUS_SENT, 'Sent (accepted)'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_UNCERTAIN, 'Uncertain — needs review'),
    ]

    OP_SEND = 'send'
    OP_REPLY = 'reply'
    OP_REPLY_ALL = 'reply_all'
    OP_CHOICES = [
        (OP_SEND, 'sendMail'),
        (OP_REPLY, 'reply'),
        (OP_REPLY_ALL, 'replyAll'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='email_outbound_jobs')
    ticket = models.ForeignKey(Ticket, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='email_outbound_jobs')
    config = models.ForeignKey(EmailIngestionConfig, on_delete=models.SET_NULL,
                               null=True, blank=True, related_name='outbound_jobs')
    email_message = models.ForeignKey(EmailMessage, on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name='outbound_job')

    transport = models.CharField(max_length=10, default='graph')
    operation = models.CharField(max_length=12, choices=OP_CHOICES, default=OP_SEND)

    # Sender is always the server-configured mailbox — never caller-supplied.
    mailbox = models.CharField(max_length=320)
    # Immutable Graph id of the ingested message being replied to (reply ops).
    graph_message_id = models.CharField(max_length=255, blank=True)

    to_recipients = models.JSONField(default=list, blank=True)
    cc_recipients = models.JSONField(default=list, blank=True)
    bcc_recipients = models.JSONField(default=list, blank=True)
    reply_to = models.JSONField(default=list, blank=True)

    subject = models.CharField(max_length=998, blank=True)
    body_html = models.TextField(blank=True)
    body_text = models.TextField(blank=True)
    save_to_sent_items = models.BooleanField(default=True)
    attachment_ids = models.JSONField(default=list, blank=True)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES,
                              default=STATUS_QUEUED, db_index=True)
    retry_count = models.PositiveIntegerField(default=0)
    max_retries = models.PositiveIntegerField(default=5)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    accepted_at = models.DateTimeField(null=True, blank=True)

    ms_request_id = models.CharField(max_length=200, blank=True)
    last_error = models.TextField(blank=True)
    # transient | auth | validation | permanent | uncertain
    error_category = models.CharField(max_length=20, blank=True)

    locked_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=64, unique=True)

    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_email_outbound_jobs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'next_attempt_at']),
            models.Index(fields=['organization', 'status']),
        ]

    def __str__(self):
        return f'[{self.transport}:{self.operation}] {self.status} -> {self.to_recipients}'

    @property
    def is_terminal(self):
        return self.status in (self.STATUS_SENT, self.STATUS_FAILED, self.STATUS_UNCERTAIN)


# ---------------------------------------------------------------------------
# Phase 35.1 (v3.17.548) — project templates
# ---------------------------------------------------------------------------

class ProjectTemplate(models.Model):
    """A reusable work breakdown for a kind of project.

    Server migrations, M365 cutovers and network refreshes are the same twenty
    tasks every time, and retyping them is where steps get forgotten. A
    template is applied *by copying*: the resulting tasks are ordinary
    `ProjectTask` rows with no link back, because a project that silently
    changed shape when somebody edited the template months later would be
    worse than no template at all.
    """
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE,
        related_name='project_templates',
        help_text='The MSP that owns this template.')

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(
        default=True,
        help_text='Retire a template without deleting it — projects built '
                  'from it keep their tasks either way.')

    default_is_billable = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='project_templates_created')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_project_templates'
        ordering = ['name']
        unique_together = [['organization', 'name']]

    def __str__(self):
        return self.name

    @property
    def task_count(self):
        return self.template_tasks.count()

    @property
    def total_estimated_hours(self):
        total = self.template_tasks.aggregate(
            total=models.Sum('estimated_hours'))['total']
        return total or 0

    def apply_to(self, project, *, created_by=None, start_date=None):
        """Copy this template's tasks onto `project`.

        Returns the created tasks. Appends rather than replaces: applying a
        template to a project that already has work must not delete it, and an
        operator who wanted a clean slate can delete the tasks themselves.

        `due_offset_days` is measured from `start_date` — the project's start
        if it has one, otherwise today. A template cannot carry real dates
        because it is used in March and again in November.
        """

        anchor = start_date or project.start_date or timezone.localdate()
        # Start one past the highest existing order so appended tasks sort
        # after the work already there rather than tying with it. Checked
        # against None rather than falsiness: an only task at sort_order 0 is
        # still a task, and `or 0` would put the first copied task on top of it.
        highest = project.tasks.aggregate(m=models.Max('sort_order'))['m']
        base_order = 0 if highest is None else highest + 1

        created = []
        # Parents first so a child can find the parent it was copied from.
        copied_by_template_id = {}
        for tpl_task in self.template_tasks.filter(parent__isnull=True).order_by('sort_order'):
            created.extend(self._copy_task(
                tpl_task, project, anchor, base_order, created_by,
                copied_by_template_id, parent=None))
        return created

    def _copy_task(self, tpl_task, project, anchor, base_order, created_by,
                   copied, parent):
        from datetime import timedelta

        due = None
        if tpl_task.due_offset_days is not None:
            due = anchor + timedelta(days=tpl_task.due_offset_days)

        task = ProjectTask.objects.create(
            project=project,
            parent=parent,
            title=tpl_task.title,
            description=tpl_task.description,
            is_milestone=tpl_task.is_milestone,
            estimated_hours=tpl_task.estimated_hours,
            due_date=due,
            sort_order=base_order + tpl_task.sort_order,
            created_by=created_by,
        )
        copied[tpl_task.pk] = task
        out = [task]
        for child in tpl_task.children.order_by('sort_order'):
            out.extend(self._copy_task(
                child, project, anchor, base_order, created_by, copied,
                parent=task))
        return out


class ProjectTemplateTask(models.Model):
    """One line of a template's work breakdown.

    Carries an *offset* rather than a date. A template is used in March and
    again in November, and a stored date would be wrong both times.
    """
    template = models.ForeignKey(
        ProjectTemplate, on_delete=models.CASCADE, related_name='template_tasks')
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='children')

    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    is_milestone = models.BooleanField(default=False)
    estimated_hours = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True)
    due_offset_days = models.IntegerField(
        null=True, blank=True,
        help_text='Days from the project start. 0 is the start date itself; '
                  'leave empty for a task with no date.')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'psa_project_template_tasks'
        ordering = ['sort_order', 'id']

    def __str__(self):
        return self.title


# ---------------------------------------------------------------------------
# Ticket workspace — reply drafts + presence (collision warning).
# ---------------------------------------------------------------------------

class TicketDraft(models.Model):
    """An unsent reply / internal note, autosaved from the ticket composer.

    Private to its author: every read and write is keyed on
    ``(request.user, ticket)``, and the ticket itself is resolved through the
    caller's ticket scope, so a draft never reaches another user.
    """
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='psa_ticket_drafts',
    )
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name='drafts',
    )
    body = models.TextField(blank=True)
    is_internal = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_ticket_drafts'
        constraints = [
            models.UniqueConstraint(fields=['user', 'ticket'],
                                    name='psa_ticket_draft_user_ticket_uniq'),
        ]

    def __str__(self):
        return f'draft by {self.user_id} on {self.ticket_id}'


class TicketPresence(models.Model):
    """Who has a ticket open right now, refreshed by a ~20s heartbeat.

    A table rather than the cache: the configured cache is per-process
    LocMem, so gunicorn workers would not see each other's heartbeats.
    Rows older than ``STALE_AFTER_SECONDS`` are ignored and pruned lazily.
    """
    MODE_VIEWING = 'viewing'
    MODE_REPLYING = 'replying'
    MODE_CHOICES = [
        (MODE_VIEWING, 'Viewing'),
        (MODE_REPLYING, 'Replying'),
    ]
    STALE_AFTER_SECONDS = 60

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='psa_ticket_presence',
    )
    ticket = models.ForeignKey(
        Ticket, on_delete=models.CASCADE, related_name='presence',
    )
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default=MODE_VIEWING)
    last_seen = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'psa_ticket_presence'
        constraints = [
            models.UniqueConstraint(fields=['user', 'ticket'],
                                    name='psa_ticket_presence_user_ticket_uniq'),
        ]

    def __str__(self):
        return f'{self.user_id} {self.mode} {self.ticket_id}'

    @classmethod
    def active_for(cls, ticket, *, exclude_user=None):
        cutoff = timezone.now() - timezone.timedelta(seconds=cls.STALE_AFTER_SECONDS)
        qs = cls.objects.filter(ticket=ticket, last_seen__gte=cutoff).select_related('user')
        if exclude_user is not None:
            qs = qs.exclude(user=exclude_user)
        return qs.order_by('user__username')


# ---------------------------------------------------------------------------
# Affected devices (Clientst0r ↔ RMM Phase 4). A ticket's own `related_asset`
# stays its primary device; these rows add the other devices the same
# problem touches. Always the ticket's own customer: `save()` refuses an
# asset from anywhere else, and every reader filters on the organization
# again (psa/affected.py).
# ---------------------------------------------------------------------------

class TicketAffectedAsset(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='affected_asset_links')
    asset = models.ForeignKey('assets.Asset', on_delete=models.CASCADE, related_name='affected_ticket_links')
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    added_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name='+')
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_affected_assets'
        ordering = ['added_at', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['ticket', 'asset'], name='psa_ticket_affected_asset_once'),
        ]
        indexes = [models.Index(fields=['asset', 'organization'])]

    def save(self, *args, **kwargs):
        if self.ticket.organization_id != self.asset.organization_id:
            raise ValueError('An affected device must belong to the ticket\'s own customer.')
        self.organization_id = self.ticket.organization_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.ticket_id} affects asset {self.asset_id}'


class TicketReminder(models.Model):
    """A private, per-technician reminder on a ticket (roadmap 52.21).

    Only its owner ever sees it. The scheduler job `psa_ticket_reminders`
    stamps ``fired_at`` once when ``remind_at`` passes; a fired reminder that
    is not completed shows in My Work and counts in the top bar's bell.
    """
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='reminders')
    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='psa_ticket_reminders')
    remind_at = models.DateTimeField(db_index=True)
    note = models.CharField(max_length=200, blank=True)
    fired_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_ticket_reminders'
        ordering = ['remind_at', 'pk']
        indexes = [models.Index(fields=['user', 'completed_at', 'remind_at'])]

    def __str__(self):
        return f'{self.ticket_id} @ {self.remind_at:%Y-%m-%d %H:%M}'



# ---------------------------------------------------------------------------
# Roadmap 93.1 / 93.5 — working-hours calendars for SLA clocks
# ---------------------------------------------------------------------------

class SLACalendar(models.Model):
    """When SLA clocks run: working hours per weekday in one time zone, minus
    holidays (resourcing.Holiday). Arithmetic in psa.sla_calendar."""
    name = models.CharField(max_length=120, unique=True)
    description = models.CharField(max_length=255, blank=True)
    time_zone = models.CharField(max_length=64, blank=True,
                                 help_text='IANA time zone, e.g. America/New_York. Blank = the install time zone.')
    always_open = models.BooleanField(
        default=False, help_text='Around the clock (24×7): every minute counts and holidays are ignored.')
    weekly_hours = models.JSONField(
        default=dict, blank=True,
        help_text='{"0": [["08:00", "17:00"]], ...} — Monday is 0; "24:00" ends a day.')
    observe_shared_holidays = models.BooleanField(
        default=True, help_text="Skip the install-wide holidays and the customer's own holidays.")
    is_default = models.BooleanField(
        default=False, help_text='Install default: used when neither the contract nor the customer picks one.')
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_sla_calendars'
        ordering = ['-is_default', 'name']

    def __str__(self):
        return self.name

    @transaction.atomic
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            SLACalendar.objects.filter(is_default=True).exclude(pk=self.pk).update(is_default=False)

    @property
    def summary(self):
        from psa.sla_calendar import weekly_summary
        if self.always_open:
            return 'Around the clock (24×7)'
        return weekly_summary(self.weekly_hours)

    @property
    def zone_label(self):
        return self.time_zone or str(django_settings.TIME_ZONE)


class CustomerSLACalendar(models.Model):
    """A customer's working-hours calendar (93.1). No row = the parent
    customer's, else the install default."""
    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='sla_calendar_setting')
    calendar = models.ForeignKey(SLACalendar, on_delete=models.CASCADE, related_name='customers')
    updated_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_customer_sla_calendars'

    def __str__(self):
        return f'{self.organization} → {self.calendar}'


class ContractSLACoverage(models.Model):
    """Priority-specific coverage (93.5): tickets of this priority under this
    contract run on `calendar` (e.g. 24×7 for P1 while the contract is 8×5)."""
    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='sla_coverages')
    priority = models.ForeignKey(TicketPriority, on_delete=models.CASCADE, related_name='+')
    calendar = models.ForeignKey(SLACalendar, on_delete=models.CASCADE, related_name='coverages')

    class Meta:
        db_table = 'psa_contract_sla_coverage'
        constraints = [models.UniqueConstraint(fields=['contract', 'priority'],
                                               name='psa_contract_sla_coverage_unique')]

    def __str__(self):
        return f'{self.contract} {self.priority.code}: {self.calendar}'


# 92.2-92.4: independently counted usage and the adjustments it proposes.
from psa.models_usage import UsageAdjustmentRequest, UsageSnapshot  # noqa: F401
# Roadmap 103 / 104: quote templates, payment schedules, deposits and change
# orders live in their own module; importing it here registers the models.
from .models_quote_cash import (  # noqa: F401
    BillingScheduleItem,
    ChangeOrder,
    DepositApplication,
    QuoteTemplate,
    QuoteTemplateVersion,
)
