"""116.39 Physical security systems: door access control, video surveillance
and intrusion alarms, per customer.

* AccessControlSystem     — the door access platform: product, hosted or on
                            premises, provider / installer / monitoring vendor
                            accounts (116.5), admin portal, the locations it
                            covers, its controllers / panels (assets), the
                            credential types in use, who may request badge
                            changes (contacts) and the badge provisioning and
                            deprovisioning procedure.
* AccessDoor              — one door / reader of an access control system.
* VideoSurveillanceSystem — NVR, VMS or cloud video: recorders (assets),
                            retention, remote viewing, who may view and who may
                            export footage (contacts), the footage request
                            procedure.
* Camera                  — one camera of a video system.
* IntrusionAlarmSystem    — the alarm panel, its monitoring company and
                            account number, zones, arm / disarm schedule, call
                            list (contacts) and the procedure on an alarm.

"Access control" here means physical doors; IT access controls are part of the
security profile (116.17). Nothing is copied: locations, assets, contacts and
vendor accounts are foreign keys to their own records. Admin logins, alarm
codes and the verbal passcode are foreign keys to ``vault.Password`` only —
no field here holds a secret, and the pages show a vault entry's title only to
users the vault allows (vault.permissions.visible_passwords). Nothing is
controlled remotely and nothing calls out.
"""
from django.core.exceptions import ValidationError
from django.db import models

from core.models import Organization

from customer360.validators import web_url_validator

from .sites import _Authored

__all__ = ['AccessControlSystem', 'AccessDoor', 'VideoSurveillanceSystem', 'Camera', 'IntrusionAlarmSystem']

HOSTING_CHOICES = [
    ('on_prem', 'On premises'),
    ('hosted', 'Hosted / cloud'),
    ('hybrid', 'Hybrid'),
    ('unknown', 'Unknown'),
]

CREDENTIAL_TYPE_FIELDS = (
    ('uses_cards', 'Cards'),
    ('uses_fobs', 'Fobs'),
    ('uses_mobile', 'Mobile credentials'),
    ('uses_pin', 'PIN'),
    ('uses_biometric', 'Biometric'),
)


def _vendor_fk(related_name, help_text):
    return models.ForeignKey(
        'customer360.CustomerVendorAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name=related_name, help_text=help_text)


def _vault_fk(related_name, help_text):
    return models.ForeignKey(
        'vault.Password', on_delete=models.SET_NULL, null=True, blank=True, related_name=related_name,
        help_text=help_text)


class _CustomerRecord(_Authored):
    """Location / asset / child records must belong to the same customer."""

    class Meta:
        abstract = True

    def _check_same_customer(self, errors, field, obj, message):
        if obj is not None and self.organization_id and getattr(obj, 'organization_id', None) not in (
                None, self.organization_id):
            errors[field] = message


class AccessControlSystem(_CustomerRecord):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE,
                                     related_name='access_control_systems')
    name = models.CharField(max_length=255, help_text='e.g. "Main office door access"')
    platform = models.CharField(max_length=255, blank=True, help_text='Product / platform and version')
    hosting = models.CharField(max_length=10, choices=HOSTING_CHOICES, default='unknown')
    provider_account = _vendor_fk('access_control_provided', 'Vendor account of the platform provider')
    installer_account = _vendor_fk('access_control_installed', 'Vendor account of the installer / integrator')
    monitoring_account = _vendor_fk('access_control_monitored', 'Vendor account of the monitoring company, if any')
    admin_portal_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    admin_credential = _vault_fk('access_control_admin', 'Vault entry with the admin login (a reference only)')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='access_control_systems')
    controllers = models.ManyToManyField(
        'assets.Asset', blank=True, related_name='access_control_systems',
        help_text='Controllers, panels and servers of the system (existing assets)')
    uses_cards = models.BooleanField('Cards', default=False)
    uses_fobs = models.BooleanField('Fobs', default=False)
    uses_mobile = models.BooleanField('Mobile credentials', default=False)
    uses_pin = models.BooleanField('PIN', default=False)
    uses_biometric = models.BooleanField('Biometric', default=False)
    authorized_contacts = models.ManyToManyField(
        'assets.Contact', blank=True, related_name='badge_authorities',
        help_text='Customer contacts who may request adding or removing badges')
    provisioning_procedure = models.TextField(
        'Badge provisioning', blank=True, help_text='How a new person gets a badge (part of onboarding)')
    deprovisioning_procedure = models.TextField(
        'Badge deprovisioning', blank=True, help_text='How a badge is revoked when someone leaves (offboarding)')
    integrations = models.TextField(blank=True, help_text='e.g. directory sync, video, alarm, visitor management')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_access_control_systems'
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def credential_types(self):
        return [label for field, label in CREDENTIAL_TYPE_FIELDS if getattr(self, field)]


class AccessDoor(_CustomerRecord):
    READER_CHOICES = [
        ('card', 'Card / fob reader'),
        ('keypad', 'Keypad'),
        ('card_keypad', 'Card reader with keypad'),
        ('mobile', 'Mobile / Bluetooth reader'),
        ('biometric', 'Biometric reader'),
        ('intercom', 'Intercom / video entry'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='access_doors')
    system = models.ForeignKey(AccessControlSystem, on_delete=models.CASCADE, related_name='doors')
    name = models.CharField(max_length=255, help_text='e.g. "Front entrance", "Server room"')
    location = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='access_doors')
    reader_type = models.CharField(max_length=20, choices=READER_CHOICES, default='card')
    schedule = models.TextField(blank=True, help_text='Unlock schedule and who may enter when')
    controller = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='access_doors', help_text='Controller / panel this door is wired to')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_access_doors'
        ordering = ['name']

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        if self.system_id and self.organization_id and self.system.organization_id != self.organization_id:
            errors['system'] = 'That system belongs to a different customer.'
        self._check_same_customer(errors, 'location', self.location if self.location_id else None,
                                  'That location belongs to a different customer.')
        self._check_same_customer(errors, 'controller', self.controller if self.controller_id else None,
                                  'That asset belongs to a different customer.')
        if errors:
            raise ValidationError(errors)


class VideoSurveillanceSystem(_CustomerRecord):
    TYPE_CHOICES = [
        ('nvr', 'NVR / DVR'),
        ('vms', 'Video management software (VMS)'),
        ('cloud', 'Cloud video'),
        ('hybrid', 'Hybrid'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='video_systems')
    name = models.CharField(max_length=255)
    system_type = models.CharField('Type', max_length=10, choices=TYPE_CHOICES, default='nvr')
    platform = models.CharField(max_length=255, blank=True, help_text='Product / platform and version')
    provider_account = _vendor_fk('video_provided', 'Vendor account of the platform / cloud provider')
    installer_account = _vendor_fk('video_installed', 'Vendor account of the installer / integrator')
    recorders = models.ManyToManyField('assets.Asset', blank=True, related_name='video_systems',
                                       help_text='Recorders / servers (existing assets)')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='video_systems')
    retention_days = models.PositiveIntegerField(
        null=True, blank=True, help_text='How many days footage is kept. Leave blank when unknown.')
    storage = models.CharField(max_length=255, blank=True, help_text='Where footage is stored and how much space')
    remote_viewing = models.TextField(blank=True, help_text='How footage is viewed remotely (app, portal, VPN)')
    viewers = models.ManyToManyField('assets.Contact', blank=True, related_name='video_viewer_of',
                                     help_text='Customer contacts who may view footage')
    exporters = models.ManyToManyField('assets.Contact', blank=True, related_name='video_exporter_of',
                                       help_text='Customer contacts who may request or approve footage exports')
    export_procedure = models.TextField(
        'Footage request / export procedure', blank=True,
        help_text='Who approves a request, how footage is exported and handed over')
    admin_portal_url = models.URLField(max_length=500, blank=True, validators=[web_url_validator])
    admin_credential = _vault_fk('video_admin', 'Vault entry with the admin login (a reference only)')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_video_systems'
        ordering = ['name']
        verbose_name = 'video surveillance system'

    def __str__(self):
        return self.name

    @property
    def retention_missing(self):
        return self.retention_days is None


class Camera(_CustomerRecord):
    TYPE_CHOICES = [
        ('dome', 'Dome'),
        ('bullet', 'Bullet'),
        ('ptz', 'PTZ'),
        ('fisheye', 'Fisheye / 360°'),
        ('turret', 'Turret'),
        ('doorbell', 'Doorbell / intercom'),
        ('other', 'Other'),
    ]

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='cameras')
    system = models.ForeignKey(VideoSurveillanceSystem, on_delete=models.CASCADE, related_name='cameras')
    name = models.CharField(max_length=255)
    location = models.ForeignKey('locations.Location', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='cameras')
    placement = models.CharField(max_length=255, blank=True, help_text='Area / mounting position')
    camera_type = models.CharField('Type', max_length=10, choices=TYPE_CHOICES, default='dome')
    asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='camera_records', help_text='The camera as an asset, if recorded')
    coverage_notes = models.TextField(blank=True, help_text='What it sees, blind spots, lighting')

    class Meta:
        db_table = 'customer360_cameras'
        ordering = ['name']

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        if self.system_id and self.organization_id and self.system.organization_id != self.organization_id:
            errors['system'] = 'That system belongs to a different customer.'
        self._check_same_customer(errors, 'location', self.location if self.location_id else None,
                                  'That location belongs to a different customer.')
        self._check_same_customer(errors, 'asset', self.asset if self.asset_id else None,
                                  'That asset belongs to a different customer.')
        if errors:
            raise ValidationError(errors)


class IntrusionAlarmSystem(_CustomerRecord):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='alarm_systems')
    name = models.CharField(max_length=255)
    panel = models.CharField(max_length=255, blank=True, help_text='Panel make and model')
    panel_asset = models.ForeignKey('assets.Asset', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='alarm_systems', help_text='The panel as an asset, if recorded')
    panel_location = models.CharField(
        'Where the panel and keypads are', max_length=255, blank=True,
        help_text='e.g. "Panel in the IT closet, keypads at the front and rear doors"')
    locations = models.ManyToManyField('locations.Location', blank=True, related_name='alarm_systems')
    monitoring_account = _vendor_fk('alarm_monitored', 'Vendor account of the monitoring company')
    installer_account = _vendor_fk('alarm_installed', 'Vendor account of the installer / service company')
    account_number = models.CharField(
        'Monitoring account number', max_length=120, blank=True,
        help_text='The account number the monitoring company uses (not a code or passcode)')
    zones = models.TextField(blank=True, help_text='Zones and what each covers')
    schedule = models.TextField('Arm / disarm schedule', blank=True)
    alarm_codes = models.ManyToManyField(
        'vault.Password', blank=True, related_name='alarm_code_of',
        help_text='Vault entries with arm / disarm codes (references; codes stay in the vault)')
    passcode = _vault_fk('alarm_passcode_of',
                         'Vault entry with the verbal passcode for the monitoring company (a reference only)')
    call_list = models.ManyToManyField('assets.Contact', blank=True, related_name='alarm_call_lists',
                                       help_text='Customer contacts the monitoring company calls')
    call_order = models.TextField('Call order', blank=True, help_text='Order and conditions of the call list')
    alarm_procedure = models.TextField('Procedure on an alarm', blank=True,
                                       help_text='What a technician does when the alarm goes off')
    notes = models.TextField(blank=True)

    class Meta:
        db_table = 'customer360_alarm_systems'
        ordering = ['name']
        verbose_name = 'intrusion alarm system'

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        self._check_same_customer(errors, 'panel_asset', self.panel_asset if self.panel_asset_id else None,
                                  'That asset belongs to a different customer.')
        if errors:
            raise ValidationError(errors)
