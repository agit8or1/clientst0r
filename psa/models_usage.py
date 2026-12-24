"""92.2-92.4: usage counted independently of the invoice, and the reviewed
adjustments a difference produces.

A UsageSnapshot is what the customer's synced inventory said about one usage
meter for one billing period: the count, each source with its count and how
fresh it was, the devices or seats it was counted from (so the count can be
checked later) and whether it can be relied on. It never changes a meter or
an invoice.

A UsageAdjustmentRequest is the difference between what a reliable snapshot
counted and what is (or will be) billed. Owner decision 2026-12-10: nothing
changes a bill automatically; a person with the billing permission for the
customer approves or rejects each request (psa.billing.usage).
"""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class UsageSnapshot(models.Model):
    STATUS_OK = 'ok'
    STATUS_STALE = 'stale'
    STATUS_UNAVAILABLE = 'unavailable'
    STATUS_CONFLICT = 'conflict'
    STATUS_CHOICES = (
        (STATUS_OK, 'Counted from current data'),
        (STATUS_STALE, 'A source has not synced recently'),
        (STATUS_UNAVAILABLE, 'No source could be counted'),
        (STATUS_CONFLICT, 'Sources disagree about a device'),
    )
    RELIABLE = (STATUS_OK,)

    meter = models.ForeignKey('psa.ContractMeter', on_delete=models.CASCADE, related_name='usage_snapshots')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+',
                                   help_text='The customer counted (the agreement\'s customer).')
    period_start = models.DateField(help_text='The billing period the count is for.')
    taken_at = models.DateTimeField(default=timezone.now)
    count_basis = models.CharField(max_length=20)
    observed_quantity = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                            help_text='Empty when nothing could be counted.')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES)
    status_note = models.CharField(max_length=500, blank=True)
    # [{'source', 'label', 'count', 'as_of', 'stale'}]
    sources = models.JSONField(default=list, blank=True)
    duplicates_merged = models.PositiveIntegerField(default=0,
                                                    help_text='Records counted once because they are the same device.')
    excluded = models.PositiveIntegerField(default=0, help_text='Devices left out by the meter\'s exclusions.')
    conflicts = models.JSONField(default=list, blank=True)
    # The identities counted (asset:12, serial:ABC, host:pc-1, license:7 ...),
    # at most IDENTITY_LIMIT of them, and a digest of the full list: two
    # snapshots with the same digest counted the same things.
    identities = models.JSONField(default=list, blank=True)
    identity_digest = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', help_text='Empty when the scheduled count took it.')

    IDENTITY_LIMIT = 5000

    class Meta:
        db_table = 'psa_usage_snapshots'
        ordering = ['-taken_at', '-pk']
        indexes = [models.Index(fields=['meter', 'period_start', '-taken_at']),
                   models.Index(fields=['client_org', '-taken_at'])]

    def __str__(self):
        return f'{self.meter} {self.period_start}: {self.observed_quantity} ({self.status})'

    @property
    def reliable(self):
        return self.status in self.RELIABLE and self.observed_quantity is not None


class UsageAdjustmentRequest(models.Model):
    STATE_OPEN = 'open'
    STATE_APPROVED = 'approved'
    STATE_REJECTED = 'rejected'
    STATE_SUPERSEDED = 'superseded'
    STATE_CHOICES = (
        (STATE_OPEN, 'Waiting for review'),
        (STATE_APPROVED, 'Approved'),
        (STATE_REJECTED, 'Rejected'),
        (STATE_SUPERSEDED, 'Replaced by a newer count'),
    )
    UNDER = 'under'
    OVER = 'over'
    DIRECTION_CHOICES = ((UNDER, 'Under-billed'), (OVER, 'Over-billed'))
    MODE_UPCOMING = 'upcoming'
    MODE_INVOICED = 'invoiced'
    MODE_CHOICES = ((MODE_UPCOMING, 'Period not invoiced yet: corrects the count'),
                    (MODE_INVOICED, 'Period already invoiced: raises a charge or credit'))

    meter = models.ForeignKey('psa.ContractMeter', on_delete=models.CASCADE, related_name='adjustment_requests')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+')
    snapshot = models.ForeignKey(UsageSnapshot, on_delete=models.PROTECT, related_name='adjustment_requests')
    period_start = models.DateField()
    mode = models.CharField(max_length=10, choices=MODE_CHOICES)
    invoice = models.ForeignKey('psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                help_text='The invoice of the period, when it was already invoiced.')
    billed_quantity = models.DecimalField(max_digits=12, decimal_places=2,
                                          help_text='Billable units on the invoice or the meter.')
    expected_quantity = models.DecimalField(max_digits=12, decimal_places=2,
                                            help_text='Billable units from the counted quantity.')
    counted_quantity = models.DecimalField(max_digits=12, decimal_places=2)
    delta_quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    amount = models.DecimalField(max_digits=12, decimal_places=2, help_text='Positive: under-billed.')
    direction = models.CharField(max_length=6, choices=DIRECTION_CHOICES)
    state = models.CharField(max_length=12, choices=STATE_CHOICES, default=STATE_OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    charge = models.ForeignKey('psa.Charge', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                               help_text='The charge or credit an approval raised.')
    applied_quantity = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                           help_text='The count an approval set on the meter.')

    class Meta:
        db_table = 'psa_usage_adjustment_requests'
        ordering = ['-created_at', '-pk']
        constraints = [
            # One open request per meter and period: a recount replaces it.
            # An approved correction counts as billed for the next comparison
            # (psa.billing.usage.compare), so replaying a period never raises
            # the same charge again.
            models.UniqueConstraint(fields=['meter', 'period_start'], condition=Q(state='open'),
                                    name='psa_usage_adj_one_open'),
        ]
        indexes = [models.Index(fields=['client_org', 'state'])]

    def __str__(self):
        return f'{self.meter} {self.period_start}: {self.get_direction_display()} {self.delta_quantity}'
