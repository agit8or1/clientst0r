"""116.38 phone systems: the customer's telephone platform, its numbers,
its trunks and circuits, and how calls are routed.

Reference, never copy:

* The provider and every carrier are the customer's vendor accounts
  (116.5 ``CustomerVendorAccount``); support contacts, support phone, portal
  and contract / renewal dates are read from the account, not repeated here.
* Sites are existing ``locations.Location`` rows; an E911 / emergency address
  is a location, never free text.
* PBX, gateway and handset hardware are existing ``assets.Asset`` rows; a
  plain handset count is kept only for endpoints that are not inventoried.
* The admin login and a porting PIN are references to ``vault.Password``
  entries of the same customer. Nothing secret is stored here.
* A SIP trunk or circuit may name the existing ``locations.WAN`` record it
  rides on.

Call flow is documentation text. Nothing here talks to a PBX or carrier.
"""
import re

from django.conf import settings
from django.db import models

from core.models import BaseModel, Organization
from core.utils import OrganizationManager

from customer360.validators import web_url_validator


def number_digits(value):
    """The digits of a phone number, for duplicate checks and search."""
    return re.sub(r'\D', '', value or '')[:32]


class _PhoneRecord(BaseModel):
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

    class Meta:
        abstract = True


class PhoneSystem(_PhoneRecord):
    PLATFORM_CHOICES = [
        ('hosted', 'Hosted / cloud PBX'),
        ('onprem', 'On-premises PBX'),
        ('hybrid', 'Hybrid'),
        ('teams', 'Teams Phone'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='phone_systems')
    name = models.CharField(max_length=200, help_text='e.g. "Main office phones"')
    platform = models.CharField(max_length=10, choices=PLATFORM_CHOICES, default='hosted')
    product = models.CharField(max_length=200, blank=True, help_text='Product or service name')
    version = models.CharField(max_length=100, blank=True)
    vendor_account = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='phone_systems',
        help_text="The customer's account with the phone provider (support contacts, contract and renewal)")
    admin_portal_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    credential = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name='phone_systems',
        help_text='Vault entry with the admin login (a reference; nothing secret is stored here)')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='phone_systems',
                                       help_text='Sites this system serves')
    default_emergency_location = models.ForeignKey(
        'locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='default_emergency_phone_systems',
        help_text="E911 / emergency address for this system's numbers that have none of their own")
    hardware_assets = models.ManyToManyField(
        'assets.Asset', blank=True, related_name='phone_systems',
        help_text='On-premises PBX, gateways and other phone hardware (existing assets)')
    endpoint_assets = models.ManyToManyField(
        'assets.Asset', blank=True, related_name='phone_system_endpoints',
        help_text='Handsets and other endpoints recorded as assets')
    endpoint_count = models.PositiveIntegerField(
        null=True, blank=True, help_text='Handsets, softphones and other endpoints not recorded as assets')

    business_hours_routing = models.TextField(blank=True, help_text='Where calls go during business hours')
    after_hours_routing = models.TextField(blank=True, help_text='Where calls go outside business hours')
    holiday_routing = models.TextField(blank=True)
    auto_attendant = models.TextField(blank=True, help_text='Auto attendant / IVR menu: greeting and options')
    ring_groups = models.TextField(blank=True, help_text='Ring groups and queues, and who is in each')
    voicemail = models.TextField(blank=True, help_text='Voicemail boxes and voicemail-to-email delivery')

    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, help_text='The customer currently uses this system')

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_phone_systems'
        ordering = ['name']
        indexes = [models.Index(fields=['organization', 'archived'], name='c360_phone_org_arch')]

    def __str__(self):
        return self.name

    @property
    def has_call_flow(self):
        return any((self.business_hours_routing, self.after_hours_routing, self.holiday_routing,
                    self.auto_attendant, self.ring_groups, self.voicemail))


class PhoneNumber(_PhoneRecord):
    TYPE_CHOICES = [
        ('main', 'Main number'),
        ('did', 'Direct (DID)'),
        ('toll_free', 'Toll-free'),
        ('fax', 'Fax'),
        ('e911', 'E911 callback'),
    ]
    PORTING_CHOICES = [
        ('none', 'Not porting'),
        ('planned', 'Port planned'),
        ('submitted', 'Port submitted'),
        ('scheduled', 'Port date confirmed'),
        ('complete', 'Ported'),
        ('rejected', 'Port rejected'),
    ]
    # Numbers that only receive calls are not E911 endpoints.
    NO_EMERGENCY_TYPES = ('toll_free',)

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='phone_numbers')
    phone_system = models.ForeignKey(PhoneSystem, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='numbers')
    number = models.CharField(max_length=40, help_text='As dialled, e.g. +1 555 010 0100')
    digits = models.CharField(max_length=32, editable=False, db_index=True)
    number_type = models.CharField(max_length=10, choices=TYPE_CHOICES, default='did')
    assigned_to = models.CharField(
        max_length=200, blank=True,
        help_text='Department, user, contact, ring group or auto attendant the number rings')
    carrier = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='phone_numbers', help_text="The customer's account with the carrier that holds the number")
    porting_status = models.CharField(max_length=10, choices=PORTING_CHOICES, default='none')
    porting_date = models.DateField(null=True, blank=True)
    porting_pin = models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name='phone_numbers',
        help_text='Vault entry with the account PIN / port-out passcode (a reference)')
    emergency_location = models.ForeignKey(
        'locations.Location', on_delete=models.SET_NULL, null=True, blank=True, related_name='emergency_numbers',
        help_text='Registered E911 / emergency address')
    notes = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_phone_numbers'
        ordering = ['number']
        indexes = [models.Index(fields=['organization', 'archived'], name='c360_phnum_org_arch')]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        self.digits = number_digits(self.number)
        uf = kwargs.get('update_fields')
        if uf is not None and 'number' in uf and 'digits' not in uf:
            kwargs['update_fields'] = list(uf) + ['digits']
        super().save(*args, **kwargs)

    @property
    def tel(self):
        """The number for a tel: link."""
        return ('+' if (self.number or '').strip().startswith('+') else '') + self.digits

    @property
    def system_emergency_location(self):
        """The phone system's default emergency address, when this number has
        none of its own (None otherwise)."""
        if self.emergency_location_id or not self.phone_system_id:
            return None
        return self.phone_system.default_emergency_location

    @property
    def effective_emergency_location(self):
        return self.emergency_location or self.system_emergency_location

    @property
    def needs_emergency_address(self):
        return (not self.archived and not self.emergency_location_id
                and not (self.phone_system_id and self.phone_system.default_emergency_location_id)
                and self.number_type not in self.NO_EMERGENCY_TYPES)


class PhoneTrunk(_PhoneRecord):
    TYPE_CHOICES = [
        ('sip', 'SIP trunk'),
        ('pri', 'PRI'),
        ('pots', 'POTS / analog lines'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='phone_trunks')
    phone_system = models.ForeignKey(PhoneSystem, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='trunks')
    name = models.CharField(max_length=200)
    trunk_type = models.CharField(max_length=10, choices=TYPE_CHOICES, default='sip')
    carrier = models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='phone_trunks', help_text="The customer's account with the carrier")
    channels = models.PositiveSmallIntegerField(null=True, blank=True,
                                                help_text='Concurrent call paths / lines')
    location = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='phone_trunks')
    circuit_id = models.CharField(max_length=200, blank=True)
    wan_connection = models.ForeignKey(
        'locations.WAN', on_delete=models.SET_NULL, null=True, blank=True, related_name='phone_trunks',
        help_text='The WAN / internet circuit the trunk uses, when recorded')
    notes = models.TextField(blank=True)

    objects = OrganizationManager()

    class Meta:
        db_table = 'customer360_phone_trunks'
        ordering = ['name']
        indexes = [models.Index(fields=['organization', 'archived'], name='c360_phtrunk_org_arch')]

    def __str__(self):
        return self.name
