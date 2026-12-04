"""116.5 Customer vendor accounts.

`assets.Vendor` is the install-wide vendor catalog (one install is one MSP, so
the catalog is shared by every customer). `CustomerVendorAccount` is one
customer's own relationship with a catalog vendor: their account number, who
may call the vendor, the contract dates, and what the vendor supports.

Credentials are referenced, never stored: `credential` is a foreign key to a
`vault.Password` row of the same customer, shown only to users who may see
that vault entry (vault.permissions.visible_passwords).

Contract renewals are tracked through the existing expiry machinery: while an
account is active, not archived and has a contract end date, exactly one
`monitoring.Expiration` row (type "contract") mirrors it — see
customer360.vendor_accounts.sync_renewal.
"""
from django.conf import settings
from django.db import models

from core.models import BaseModel, Organization
from core.utils import OrganizationManager

from customer360.validators import web_url_validator


class CustomerVendorAccount(BaseModel):
    BILLING_MSP = 'msp'
    BILLING_CUSTOMER = 'customer'
    BILLING_THIRD_PARTY = 'third_party'
    BILLING_CHOICES = [
        (BILLING_CUSTOMER, 'Customer pays the vendor'),
        (BILLING_MSP, 'MSP pays the vendor'),
        (BILLING_THIRD_PARTY, 'Third party pays the vendor'),
    ]

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='vendor_accounts')
    vendor = models.ForeignKey(
        'assets.Vendor', on_delete=models.PROTECT, related_name='customer_accounts',
        help_text='Vendor from the shared catalog')
    services_provided = models.TextField(
        blank=True, help_text='What this vendor provides to the customer')
    account_number = models.CharField(max_length=120, blank=True)

    # The customer's own people (assets.Contact rows of this customer).
    primary_contact = models.ForeignKey(
        'assets.Contact', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text="Customer's primary contact for this vendor")
    technical_contact = models.ForeignKey(
        'assets.Contact', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        help_text="Customer's technical contact for this vendor")
    authorized_contacts = models.ManyToManyField(
        'assets.Contact', blank=True, related_name='authorized_vendor_accounts',
        help_text='Customer contacts the vendor accepts support requests from')

    # The vendor's own people (free text: they are not the customer's contacts).
    vendor_primary_contact = models.CharField(
        max_length=255, blank=True, help_text="Vendor's account manager or primary contact")
    vendor_technical_contact = models.CharField(
        max_length=255, blank=True, help_text="Vendor's technical contact")

    support_phone = models.CharField(max_length=50, blank=True)
    support_email = models.EmailField(blank=True)
    portal_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    sla = models.TextField(blank=True, help_text='Service level the vendor committed to')
    escalation_procedure = models.TextField(blank=True)

    billing_responsibility = models.CharField(
        max_length=20, choices=BILLING_CHOICES, default=BILLING_CUSTOMER)
    billing_party = models.CharField(
        max_length=255, blank=True, help_text='Who pays, when a third party does')

    contract_start = models.DateField(null=True, blank=True)
    contract_end = models.DateField(null=True, blank=True, help_text='Contract expiry or renewal date')
    renewal_terms = models.TextField(blank=True)
    auto_renew = models.BooleanField(default=False)
    renewal_notice_days = models.PositiveSmallIntegerField(
        default=30, help_text='Days before the contract end date to warn')

    locations = models.ManyToManyField('locations.Location', blank=True, related_name='vendor_accounts')
    assets = models.ManyToManyField('assets.Asset', blank=True, related_name='vendor_accounts')
    services = models.ManyToManyField('assets.Service', blank=True, related_name='vendor_accounts')

    credential = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vendor_accounts',
        help_text='Vault entry with the portal login (a reference; nothing secret is stored here)')

    # The monitoring.Expiration row that carries the renewal alert.
    expiration = models.OneToOneField(
        'monitoring.Expiration', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vendor_account', editable=False)

    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, help_text='The customer currently uses this vendor')
    archived = models.BooleanField(default=False, editable=False)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', editable=False)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_vendor_accounts'
        ordering = ['vendor__name', 'account_number']
        indexes = [
            models.Index(fields=['organization', 'archived'], name='c360_vacct_org_arch'),
            models.Index(fields=['contract_end'], name='c360_vacct_end'),
        ]

    def __str__(self):
        if self.account_number:
            return f'{self.vendor} ({self.account_number})'
        return str(self.vendor)

    @property
    def is_isp(self):
        return getattr(self.vendor, 'category', '') == 'isp'
