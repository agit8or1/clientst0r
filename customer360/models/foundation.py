"""Customer 360 foundations (Phase 116.1, 116.3, 116.4).

* RecordVerification  — verification metadata for any registered record
                        (customer360.verification holds the API).
* CustomerProfile     — the customer overview fields that have no home yet.
                        Counts (workstations, servers, locations) are computed
                        from assets and locations, never stored here.
* CustomerTerm        — customer-specific terminology (glossary rows).
* ContactRole         — what a contact is for this customer (decision maker,
                        billing, emergency, ...); one row per contact and role.
* ContactPreference   — how a contact prefers to be reached.

One install is one MSP: ``core.Organization`` is a customer, and every row
here belongs to exactly one customer.
"""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.validators import MaxValueValidator
from django.db import models

__all__ = ['RecordVerification', 'CustomerProfile', 'CustomerTerm', 'ContactRole', 'ContactPreference']


class RecordVerification(models.Model):
    """When and by whom a record was last confirmed to be accurate.

    One row per record (generic FK). ``organization`` is the customer the
    record belongs to, copied from the registered organization getter so
    rows can be scoped and listed per customer without resolving each
    generic FK. Documents are not stored here: their own owner /
    last_reviewed_at / review_interval_days are read through an adapter.
    """
    STATUS_VERIFIED = 'verified'
    STATUS_PENDING = 'pending'
    STATUS_UNKNOWN = 'unknown'
    STATUS_NOT_APPLICABLE = 'not_applicable'
    STATUS_MISSING = 'missing'
    STATUS_CHOICES = [
        (STATUS_VERIFIED, 'Verified'),
        (STATUS_PENDING, 'Pending verification'),
        (STATUS_UNKNOWN, 'Unknown'),
        (STATUS_NOT_APPLICABLE, 'Not applicable'),
        (STATUS_MISSING, 'Missing'),
    ]

    SOURCE_MANUAL = 'manual'
    SOURCE_IMPORTED = 'imported'
    SOURCE_SYNCED = 'synced'
    SOURCE_DISCOVERED = 'discovered'
    SOURCE_CHOICES = [
        (SOURCE_MANUAL, 'Manual'),
        (SOURCE_IMPORTED, 'Imported'),
        (SOURCE_SYNCED, 'Synchronized'),
        (SOURCE_DISCOVERED, 'Discovered'),
    ]

    CONFIDENCE_HIGH = 'high'
    CONFIDENCE_MEDIUM = 'medium'
    CONFIDENCE_LOW = 'low'
    CONFIDENCE_CHOICES = [
        (CONFIDENCE_HIGH, 'High'),
        (CONFIDENCE_MEDIUM, 'Medium'),
        (CONFIDENCE_LOW, 'Low'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_verifications')
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='+')
    object_id = models.PositiveBigIntegerField()
    record = GenericForeignKey('content_type', 'object_id')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_UNKNOWN)
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_MANUAL)
    confidence = models.CharField(max_length=10, choices=CONFIDENCE_CHOICES, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+', help_text='Who keeps this record accurate.')
    frequency_days = models.PositiveIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(3650)],
        help_text='Re-verify every this many days. Blank = the default for this kind of record; 0 = never.')
    note = models.CharField(max_length=500, blank=True)
    status_changed_at = models.DateTimeField(null=True, blank=True)
    status_changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                          blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_record_verifications'
        constraints = [models.UniqueConstraint(fields=['content_type', 'object_id'],
                                               name='c360_verification_one_per_record')]
        indexes = [models.Index(fields=['organization', 'status'], name='c360_verif_org_status')]

    def __str__(self):
        return f'{self.content_type.model} #{self.object_id}: {self.get_status_display()}'


class CustomerProfile(models.Model):
    """Customer overview fields that no other model holds (116.3).

    Legal name, address, phone and website stay on ``core.Organization``;
    counts are computed; assigned technicians are
    ``psa.CustomerTechnicianPreference``; business-critical services are
    ``assets.Service`` rows by criticality.
    """
    BUSINESS_TYPE_CHOICES = [
        ('', '—'),
        ('sole_proprietor', 'Sole proprietor'),
        ('partnership', 'Partnership'),
        ('llc', 'LLC'),
        ('corporation', 'Corporation'),
        ('nonprofit', 'Nonprofit'),
        ('government', 'Government / public sector'),
        ('education', 'Education'),
        ('other', 'Other'),
    ]

    organization = models.OneToOneField('core.Organization', on_delete=models.CASCADE,
                                        related_name='c360_profile')
    dba = models.CharField('Doing business as', max_length=255, blank=True)
    industry = models.CharField(max_length=120, blank=True)
    business_type = models.CharField(max_length=30, choices=BUSINESS_TYPE_CHOICES, blank=True)
    account_manager = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                        blank=True, related_name='c360_managed_customers')
    employee_count = models.PositiveIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(10_000_000)],
        help_text='Entered by hand; blank when not known.')
    special_instructions = models.TextField(
        'Special support instructions', blank=True, max_length=4000,
        help_text='A short summary technicians should read before working for this customer.')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_customer_profiles'

    def __str__(self):
        return f'Profile of {self.organization}'


class CustomerTerm(models.Model):
    """A word or abbreviation this customer uses, and what it means."""
    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE, related_name='c360_terms')
    term = models.CharField(max_length=120)
    meaning = models.CharField(max_length=500)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_customer_terms'
        ordering = ['term']
        constraints = [models.UniqueConstraint(fields=['organization', 'term'], name='c360_term_unique')]

    def __str__(self):
        return self.term


class ContactRole(models.Model):
    """One role a contact holds for their customer (116.4).

    ``organization`` is always the contact's own customer (set on save), so
    rows are scoped without a join and a role can never point across
    customers."""
    DECISION_MAKER = 'decision_maker'
    AUTHORIZED_REQUESTOR = 'authorized_requestor'
    BILLING = 'billing'
    EMERGENCY = 'emergency'
    PURCHASING_APPROVAL = 'purchasing_approval'
    SECURITY_COMPLIANCE = 'security_compliance'
    TECHNICAL = 'technical'
    AFTER_HOURS = 'after_hours'
    ROLE_CHOICES = [
        (DECISION_MAKER, 'IT decision maker'),
        (AUTHORIZED_REQUESTOR, 'Authorized requestor'),
        (BILLING, 'Billing contact'),
        (EMERGENCY, 'Emergency contact'),
        (PURCHASING_APPROVAL, 'Purchasing approval'),
        (SECURITY_COMPLIANCE, 'Security and compliance'),
        (TECHNICAL, 'Technical contact'),
        (AFTER_HOURS, 'After-hours contact'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_contact_roles')
    contact = models.ForeignKey('assets.Contact', on_delete=models.CASCADE, related_name='c360_roles')
    role = models.CharField(max_length=30, choices=ROLE_CHOICES)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_contact_roles'
        ordering = ['role', 'contact__last_name', 'contact__first_name']
        constraints = [models.UniqueConstraint(fields=['contact', 'role'], name='c360_contact_role_unique')]
        indexes = [models.Index(fields=['organization', 'role'], name='c360_role_org_role')]

    def save(self, *args, **kwargs):
        self.organization_id = self.contact.organization_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.contact}: {self.get_role_display()}'


class ContactPreference(models.Model):
    """How a contact prefers to be reached (one row per contact)."""
    CHANNEL_CHOICES = [
        ('', 'No preference'),
        ('email', 'E-mail'),
        ('phone', 'Phone call'),
        ('sms', 'Text message'),
        ('portal', 'Customer portal'),
        ('chat', 'Chat / Teams'),
        ('in_person', 'In person'),
    ]

    organization = models.ForeignKey('core.Organization', on_delete=models.CASCADE,
                                     related_name='c360_contact_preferences')
    contact = models.OneToOneField('assets.Contact', on_delete=models.CASCADE, related_name='c360_preference')
    preferred_channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, blank=True)
    note = models.CharField(max_length=255, blank=True,
                            help_text='E.g. "mobile only after 5pm" or "copy the office manager".')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'c360_contact_preferences'

    def save(self, *args, **kwargs):
        self.organization_id = self.contact.organization_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.contact}: {self.get_preferred_channel_display() or "no preference"}'
