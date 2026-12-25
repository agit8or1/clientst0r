"""Quote templates (103.3), payment schedules and deposits (104.2) and change
orders (104.3).

Imported at the end of psa/models.py, so every model here is a psa model
(`psa.QuoteTemplate`, ...). The services that write them are
psa.quote_templates, psa.billing.deposits and psa.billing.change_orders.
Money is Decimal, rounded half-up to the cent with core.money.
"""
from __future__ import annotations

from django.conf import settings as django_settings
from django.db import models
from django.utils import timezone


class QuoteTemplateImmutable(ValueError):
    """A saved quote template version cannot change."""


class QuoteTemplate(models.Model):
    """103.3: a reusable proposal. organization NULL: for every customer."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='psa_quote_templates')
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'psa_quote_templates'
        ordering = ('name',)

    def __str__(self):
        return self.name

    @property
    def latest_version(self):
        return self.versions.order_by('-version_number').first()


class QuoteTemplateVersion(models.Model):
    """One saved version of a quote template, never changed after it is
    saved (the pattern of contracts.ContractTemplateVersion): quotes created
    from it keep pointing at exactly what they were built from.

    data: {title, description, valid_days, tax_rate, contract_terms,
    service_plan_id, lines: [{description, quantity, unit_price, is_taxable,
    price_book_item_id, group_name, group_kind, is_optional, is_selected,
    requires (index into lines or null)}]}. Customer prices only; costs come
    from the price book when a quote is created."""
    template = models.ForeignKey(QuoteTemplate, on_delete=models.CASCADE, related_name='versions')
    version_number = models.PositiveIntegerField()
    data = models.JSONField(default=dict)
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'psa_quote_template_versions'
        ordering = ('-version_number',)
        constraints = (models.UniqueConstraint(fields=['template', 'version_number'],
                                               name='psa_quote_template_version_unique'),)

    def __str__(self):
        return f'{self.template.name} v{self.version_number}'

    def save(self, *args, **kwargs):
        if self.pk and QuoteTemplateVersion.objects.filter(pk=self.pk).exists():
            raise QuoteTemplateImmutable('A saved template version cannot be changed; save a new version.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise QuoteTemplateImmutable('A saved template version is kept; deactivate the template instead.')


class BillingScheduleItem(models.Model):
    """104.2: one entry of a quote's or project's payment schedule.

    kind deposit: a prepayment billed on its own invoice (`invoice`). It is
    a liability, not earned revenue, until it is applied to a later invoice
    as a credit line (DepositApplication, at most once) or refunded through
    a credit memo (`refund_memo`). kind installment: a part of the agreed
    price billed on a due date or when a milestone completes; the final
    project invoice bills only what remains (psa.billing.deposits).
    """
    DEPOSIT, INSTALLMENT = 'deposit', 'installment'
    KINDS = ((DEPOSIT, 'Deposit'), (INSTALLMENT, 'Installment'))

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+',
                                     help_text='MSP tenant')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                   related_name='psa_billing_schedule')
    quote = models.ForeignKey('psa.Quote', on_delete=models.CASCADE, null=True, blank=True,
                              related_name='billing_schedule')
    project = models.ForeignKey('psa.Project', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='billing_schedule')
    kind = models.CharField(max_length=12, choices=KINDS)
    sequence = models.PositiveIntegerField(default=1)
    label = models.CharField(max_length=200)
    percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                                  help_text='Set when the amount was a percentage of the base amount.')
    base_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                      help_text='The amount the percentage was taken of (before tax).')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    due_date = models.DateField(null=True, blank=True)
    milestone = models.ForeignKey('psa.ProjectTask', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+', help_text='Due when this milestone is completed.')
    invoice = models.OneToOneField('psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='schedule_item')
    refund_memo = models.OneToOneField('psa.Invoice', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='refunded_schedule_item')
    refunded_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_billing_schedule_items'
        ordering = ('sequence', 'pk')
        indexes = (models.Index(fields=['client_org', 'kind']),)

    def __str__(self):
        return f'{self.get_kind_display()} {self.label}: {self.amount}'

    @property
    def is_deposit(self):
        return self.kind == self.DEPOSIT

    @property
    def live_invoice(self):
        inv = self.invoice
        return inv if inv is not None and inv.status != 'void' else None

    @property
    def amount_paid(self):
        from decimal import Decimal
        inv = self.live_invoice
        if inv is None:
            return Decimal('0.00')
        return min(Decimal(str(inv.amount_paid or 0)), Decimal(str(self.amount)))

    @property
    def application(self):
        return DepositApplication.objects.filter(schedule_item=self).select_related('invoice').first()

    @property
    def status(self) -> str:
        if self.cancelled_at:
            return 'cancelled'
        if self.refunded_at:
            return 'refunded'
        if self.is_deposit and DepositApplication.objects.filter(schedule_item=self).exists():
            return 'applied'
        inv = self.live_invoice
        if inv is None:
            return 'planned'
        if inv.status == 'paid':
            return 'paid'
        return 'partially_paid' if inv.amount_paid else 'invoiced'


class DepositApplication(models.Model):
    """104.2: a paid deposit applied to a later invoice as a negative credit
    line. One row per deposit (unique), so a deposit is never applied twice,
    whatever the timing; written under the customer's billing lock."""
    schedule_item = models.OneToOneField(BillingScheduleItem, on_delete=models.PROTECT,
                                         related_name='+')
    invoice = models.ForeignKey('psa.Invoice', on_delete=models.PROTECT, related_name='deposit_applications')
    invoice_line = models.OneToOneField('psa.InvoiceLineItem', on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='deposit_application')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    applied_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    applied_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'psa_deposit_applications'

    def __str__(self):
        return f'Deposit {self.schedule_item_id} applied to invoice {self.invoice_id}: {self.amount}'


class ChangeOrder(models.Model):
    """104.3: a priced change to a project or an agreement.

    The customer approves it in the portal (a client psa.PSAApproval, like
    extra work, 102.9) or staff record a decision the customer gave
    elsewhere. Once submitted its content cannot change: a change makes a
    new revision (`previous`, `revision`) and the old one is superseded.
    An approved change order on a project adds its amount to the project's
    billable total (billed once, by the project invoice); one on an
    agreement becomes a one-time account charge. A disputed change order is
    not billed until the dispute is resolved. Cost is never stored here.
    """
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('pending', 'Waiting for the customer'),
        ('approved', 'Approved by the customer'),
        ('declined', 'Declined by the customer'),
        ('disputed', 'Disputed by the customer'),
        ('withdrawn', 'Withdrawn'),
        ('superseded', 'Superseded by a revision'),
    )
    CONTENT_FIELDS = ('title', 'description', 'amount', 'effective_date')

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='+',
                                     help_text='MSP tenant')
    client_org = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                   related_name='psa_change_orders')
    project = models.ForeignKey('psa.Project', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='change_orders')
    contract = models.ForeignKey('psa.Contract', on_delete=models.CASCADE, null=True, blank=True,
                                 related_name='change_orders')
    number = models.CharField(max_length=32, unique=True)
    revision = models.PositiveIntegerField(default=1)
    previous = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='next_revision')
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2,
                                 help_text='Price change to the customer; negative reduces the total.')
    effective_date = models.DateField()
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='draft')
    content_hash = models.CharField(max_length=64, blank=True, default='', editable=False)
    approval = models.ForeignKey('psa.PSAApproval', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    decided_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True, default='')
    decision_via = models.CharField(max_length=40, blank=True, default='')
    decided_content_hash = models.CharField(max_length=64, blank=True, default='', editable=False)
    dispute_reason = models.TextField(blank=True)
    disputed_at = models.DateTimeField(null=True, blank=True)
    amendment_document = models.ForeignKey('contracts.ContractDocument', on_delete=models.SET_NULL, null=True,
                                           blank=True, related_name='psa_change_orders')
    charge = models.OneToOneField('psa.Charge', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='change_order')
    created_by = models.ForeignKey(django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'psa_change_orders'
        ordering = ('-created_at', '-pk')
        indexes = (models.Index(fields=['client_org', 'status']),)

    def __str__(self):
        return f'{self.number} {self.title}'

    def content_snapshot(self) -> dict:
        from core.money import money
        return {'schema': 'clientst0r.change-order.v1', 'number': self.number, 'revision': self.revision,
                'client': self.client_org_id, 'project': self.project_id, 'contract': self.contract_id,
                'title': self.title, 'description': self.description, 'amount': f'{money(self.amount)}',
                'effective_date': self.effective_date.isoformat() if self.effective_date else ''}

    def compute_hash(self) -> str:
        import hashlib
        import json
        raw = json.dumps(self.content_snapshot(), sort_keys=True, separators=(',', ':')).encode('utf-8')
        return hashlib.sha256(raw).hexdigest()

    def save(self, *args, **kwargs):
        if self.pk:
            prior = type(self).objects.filter(pk=self.pk).first()
            if prior is not None and prior.status != 'draft' and prior.compute_hash() != self.compute_hash():
                from .billing.change_orders import ChangeOrderError
                raise ChangeOrderError(f'{self.number} was sent to the customer; revise it instead of editing it.')
        self.content_hash = self.compute_hash()
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = list(set(update_fields) | {'content_hash'})
        super().save(*args, **kwargs)

    @property
    def counts_toward_total(self) -> bool:
        return self.status == 'approved'
