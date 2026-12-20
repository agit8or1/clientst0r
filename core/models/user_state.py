"""Recent clients, devices and pages, page favorites, saved views, dashboard role defaults, readiness results, off-host backups, training progress, offline devices and custom menu links.

core.models.user_state: moved verbatim from core/models.py (roadmap 153.71).
"""
from django.db import models
from vault.secret_fields import EncryptedTextField
from .organization import Organization


class RecentClient(models.Model):
    """
    A client a user switched to, for the "Recent" list in the client switcher.

    One row per (user, client); switching again bumps `switched_at`. Rows are
    never trusted for access: the switcher filters them against the user's
    current access on every request, so a revoked membership drops the client
    from the list without touching this table. See core/client_switcher.py.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_clients')
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='+')
    switched_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_recent_clients'
        unique_together = [['user', 'organization']]
        ordering = ['-switched_at']
        indexes = [
            models.Index(fields=['user', '-switched_at']),
        ]

    def __str__(self):
        return f"{self.user_id} -> {self.organization_id} @ {self.switched_at}"


class RecentDevice(models.Model):
    """
    A device page a user opened, for "Recent devices" on My Work and in the
    global search box.

    One row per (user, kind, object); opening it again bumps `opened_at`.
    Written by core.workspace.RecentDeviceMiddleware only after the device's
    own view answered 200, so a row never records something the user could
    not open. Rows are still never trusted for access: core.workspace
    re-reads each device through the same customer and role scoping on every
    render, so a revoked membership or a device moved to another customer
    drops out of the list without touching this table.
    """
    from django.contrib.auth.models import User

    KIND_ASSET = 'asset'
    KIND_RMM = 'rmm_device'
    KIND_HARDWARE = 'hardware'
    KIND_CHOICES = [
        (KIND_ASSET, 'Asset'),
        (KIND_RMM, 'RMM device'),
        (KIND_HARDWARE, 'Hardware device'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_devices')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    object_id = models.PositiveIntegerField()
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='+')
    opened_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_recent_devices'
        unique_together = [['user', 'kind', 'object_id']]
        ordering = ['-opened_at']
        indexes = [models.Index(fields=['user', '-opened_at'])]

    def __str__(self):
        return f"{self.user_id} -> {self.kind}:{self.object_id} @ {self.opened_at}"


class PageFavorite(models.Model):
    """A page the user starred from the top bar's Favorites menu or the
    command palette: a navigation destination (a module or settings page)
    or a record page (ticket, project, document, report, device).

    Records that already have a content-type favorite (passwords, assets,
    clients) keep using `Favorite`; this table holds the rest by path only.
    No label is stored: core.palette resolves every path again on each read,
    against the user's current navigation and the record's own scoping, so a
    revoked permission, a disabled module or a deleted record drops the entry
    without touching this table.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='page_favorites')
    path = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'core_page_favorites'
        unique_together = [['user', 'path']]
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user_id} * {self.path}"


class RecentPage(models.Model):
    """A page the user opened, for the top bar's Recent menu and the command
    palette. Path only (never a query string), one row per (user, path),
    capped per user by core.palette.record_recent_page. Written only after
    the page answered 200; re-checked on every read like PageFavorite.
    Devices and clients keep their own tables (RecentDevice, RecentClient).
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_pages')
    path = models.CharField(max_length=255)
    visited_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = 'core_recent_pages'
        unique_together = [['user', 'path']]
        ordering = ['-visited_at']
        indexes = [models.Index(fields=['user', '-visited_at'])]

    def __str__(self):
        return f"{self.user_id} -> {self.path} @ {self.visited_at}"


class SavedView(models.Model):
    """
    A technician's named filter set for a dense list (tickets, devices).

    `list_key` names a list in core.workspace.SAVED_VIEW_LISTS; `query` is the
    list's own query string, re-validated against that list's allowed
    parameters when saved and again when applied. A saved view is only ever a
    URL the user could type themselves: it carries no access of its own, and
    the list view scopes the rows exactly as it would for that URL.

    `is_default` (at most one per user and list) opens the list with that
    view when the user arrives with no filters of their own.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_views')
    list_key = models.CharField(max_length=40)
    name = models.CharField(max_length=60)
    query = models.CharField(max_length=1000, blank=True)
    is_default = models.BooleanField(default=False)
    # 113.19: a shared queue. Saved by someone allowed to manage shared
    # queues (core.workspace.may_manage_shared); visible to the access group
    # below, or to every MSP technician when it is empty. Sharing shares the
    # filters only: each viewer's rows and counts come from their own scope.
    shared = models.BooleanField(default=False)
    shared_group = models.ForeignKey(
        'tech_access.TechnicianGroup', on_delete=models.CASCADE, null=True, blank=True,
        related_name='shared_views',
        help_text='Shared with this access group only; empty = every technician with ticket access.')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_saved_views'
        ordering = ['list_key', 'name']
        unique_together = [['user', 'list_key', 'name']]
        indexes = [models.Index(fields=['user', 'list_key'])]

    def __str__(self):
        return f"{self.user_id} {self.list_key}: {self.name}"


class DashboardRoleDefault(models.Model):
    """Phase 67: an administrator's default dashboard layout for one built-in
    role preset (core.dashboard_widgets.PRESET_KEYS). Applied to users of
    that preset who have no layout of their own. Installation-wide, so only
    superusers and MSP staff whose global role grants `roles_manage` save
    it. The layout orders and hides widgets only; every widget's own
    permission check still runs."""
    from django.conf import settings as _settings

    SIDEBAR_CHOICES = [('', 'No preference'), ('expanded', 'Expanded'), ('rail', 'Icon rail')]

    preset = models.CharField(max_length=20, unique=True)
    layout = models.JSONField(default=dict, blank=True)
    # v3.17.681 role configuration. Every one of these only narrows what the
    # widget gates and view checks already allow; none grants anything.
    disabled_widgets = models.JSONField(default=list, blank=True,
        help_text='Widget keys users of this role may not show or add.')
    disabled_actions = models.JSONField(default=list, blank=True,
        help_text='Header and quick-action keys removed for this role.')
    landing = models.CharField(max_length=300, blank=True, default='',
        help_text='Page opened after sign-in instead of the dashboard (a local path). '
                  'Used only when the user may open it.')
    sidebar_mode = models.CharField(max_length=10, blank=True, default='', choices=SIDEBAR_CHOICES,
        help_text="Default sidebar mode; a user's own choice wins.")
    updated_by = models.ForeignKey(_settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_dashboard_role_defaults'
        ordering = ['preset']

    def __str__(self):
        return f'Dashboard default: {self.preset}'


class DashboardRoleMapping(models.Model):
    """v3.17.681: which dashboard preset an MSP role uses, chosen by an
    administrator instead of the built-in seed-key rules
    (core.dashboard_widgets.preset_for_user). A role an administrator adds
    later (a dispatcher role, say) is mapped here without a code change.
    Mapping decides the default layout only; it never grants a permission,
    and customer users always get the customer preset."""
    from django.conf import settings as _settings

    role_template = models.OneToOneField('accounts.RoleTemplate', on_delete=models.CASCADE,
                                         related_name='dashboard_mapping')
    preset = models.CharField(max_length=20)
    updated_by = models.ForeignKey(_settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_dashboard_role_mappings'

    def __str__(self):
        return f'Dashboard mapping: {self.role_template_id} -> {self.preset}'


class ReadinessResult(models.Model):
    """The latest result of a slow install check (core.readiness), one row per
    key, so pages show the stored result instead of re-running the check.

    Keys: ``install`` (the composite readiness list) and
    ``default_password:<user id>`` (whether that superuser still signs in
    with the installer's password, tied to a fingerprint of the stored hash
    so a password change invalidates it). Never holds a password or secret.
    """
    key = models.CharField(max_length=100, unique=True)
    data = models.JSONField(default=dict)
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_readiness_result'

    def __str__(self):
        return f'{self.key} @ {self.checked_at:%Y-%m-%d %H:%M}'


class OffhostBackupConfig(models.Model):
    """Scheduled, encrypted backups of this install to another host
    (Phase 94.3, SR-17). One row, pk=1; see core.offhost_backup.

    Off until an administrator configures a destination, generates the backup
    key, confirms it is escrowed and switches it on. The host-key fields use
    the names netconfig.hostkeys expects, so SFTP destinations get the same
    approve-before-use pinning as network device collection.
    """
    DEST_SFTP = 'sftp'
    DEST_LOCAL = 'local'
    DESTINATION_CHOICES = [
        (DEST_SFTP, 'SFTP server'),
        (DEST_LOCAL, 'Mounted directory (NFS / SMB / removable disk)'),
    ]

    enabled = models.BooleanField(default=False)
    destination_type = models.CharField(max_length=10, choices=DESTINATION_CHOICES, default=DEST_SFTP)

    sftp_host = models.CharField(max_length=255, blank=True)
    sftp_port = models.PositiveIntegerField(default=22)
    sftp_username = models.CharField(max_length=150, blank=True)
    sftp_password = EncryptedTextField(blank=True)
    sftp_private_key = EncryptedTextField(blank=True, help_text='OpenSSH private key (encrypted)')
    sftp_path = models.CharField(max_length=500, blank=True, help_text='Remote directory')
    allow_legacy_ssh_rsa = models.BooleanField(default=False)
    host_key_type = models.CharField(max_length=40, blank=True)
    host_key = models.TextField(blank=True)
    host_key_fingerprint = models.CharField(max_length=80, blank=True)
    host_key_approved_at = models.DateTimeField(null=True, blank=True)
    host_key_approved_by = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    pending_host_key_type = models.CharField(max_length=40, blank=True)
    pending_host_key = models.TextField(blank=True)
    pending_host_key_fingerprint = models.CharField(max_length=80, blank=True)
    pending_host_key_seen_at = models.DateTimeField(null=True, blank=True)

    local_path = models.CharField(max_length=500, blank=True,
                                  help_text='A directory on another disk or a network mount')

    backup_interval_hours = models.PositiveIntegerField(default=24)
    verify_interval_days = models.PositiveIntegerField(default=7)
    keep_daily = models.PositiveIntegerField(default=7)
    keep_weekly = models.PositiveIntegerField(default=4)
    alert_after_days = models.PositiveIntegerField(default=2)

    backup_key = EncryptedTextField(blank=True, help_text='Backup encryption key (sealed with the app secret key)')
    backup_key_fingerprint = models.CharField(max_length=40, blank=True)
    backup_key_created_at = models.DateTimeField(null=True, blank=True)
    backup_key_acknowledged_at = models.DateTimeField(null=True, blank=True)
    backup_key_acknowledged_by = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    last_backup_at = models.DateTimeField(null=True, blank=True)
    last_backup_status = models.CharField(max_length=10, blank=True)
    last_backup_detail = models.TextField(blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_success_name = models.CharField(max_length=255, blank=True)
    last_verify_at = models.DateTimeField(null=True, blank=True)
    last_verify_status = models.CharField(max_length=10, blank=True)
    last_verify_detail = models.TextField(blank=True)
    last_verified_name = models.CharField(max_length=255, blank=True,
                                          help_text='Newest archive that passed verification; never pruned')
    last_verified_ok_at = models.DateTimeField(null=True, blank=True)
    backup_requested_at = models.DateTimeField(null=True, blank=True)
    verify_requested_at = models.DateTimeField(null=True, blank=True)

    # An administrator's statement that backups are made outside Clientst0r
    # (another backup product, host snapshots, ...). While off-host backups
    # are not configured or switched off, the readiness check shows this
    # statement instead of a warning; Clientst0r does not check those backups.
    external_backup_note = models.CharField(max_length=300, blank=True)
    external_backup_acknowledged_at = models.DateTimeField(null=True, blank=True)
    external_backup_acknowledged_by = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    updated_at = models.DateTimeField(auto_now=True)

    # netconfig.hostkeys audit hooks
    organization = None
    audit_object_type = 'offhost_backup'

    class Meta:
        db_table = 'core_offhost_backup_config'

    def __str__(self):
        return f'Off-host backup ({self.destination_label()})'

    @property
    def host(self):
        return self.sftp_host

    @property
    def port(self):
        return self.sftp_port

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def destination_label(self):
        if self.destination_type == self.DEST_SFTP:
            if not self.sftp_host:
                return 'SFTP, not configured'
            return f'sftp://{self.sftp_username}@{self.sftp_host}:{self.sftp_port}/{self.sftp_path.lstrip("/")}'
        return self.local_path or 'directory, not configured'

    def destination_configured(self):
        if self.destination_type == self.DEST_SFTP:
            return bool(self.sftp_host and self.sftp_username and (self.sftp_password or self.sftp_private_key))
        return bool(self.local_path)


class OffhostBackupRun(models.Model):
    """One off-host backup or restore-verification run. Never holds a secret."""
    KIND_CHOICES = [('backup', 'Backup'), ('verify', 'Restore verification')]
    STATUS_CHOICES = [('running', 'Running'), ('success', 'Success'), ('failed', 'Failed')]

    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    trigger = models.CharField(max_length=20, default='scheduler')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='running')
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    remote_name = models.CharField(max_length=255, blank=True)
    size_bytes = models.BigIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    key_fingerprint = models.CharField(max_length=40, blank=True)
    destination = models.CharField(max_length=600, blank=True)
    detail = models.TextField(blank=True)
    checks = models.JSONField(default=list, blank=True)
    requested_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')

    class Meta:
        db_table = 'core_offhost_backup_run'
        ordering = ['-started_at', '-id']

    def __str__(self):
        return f'{self.get_kind_display()} {self.status} @ {self.started_at:%Y-%m-%d %H:%M}'


class TrainingStepProgress(models.Model):
    """
    One step of a training path (core.training_paths, roadmap 113.11) that a
    user has ticked as done. Paths and steps are defined in code; a row whose
    step no longer exists is ignored. A user's own progress only: it grants
    nothing and nobody else reads it.
    """
    from django.contrib.auth.models import User

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='training_progress')
    path_key = models.CharField(max_length=40)
    step_key = models.CharField(max_length=40)
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'core_training_step_progress'
        unique_together = [['user', 'path_key', 'step_key']]
        indexes = [models.Index(fields=['user', 'path_key'])]

    def __str__(self):
        return f"{self.user_id} {self.path_key}/{self.step_key}"


class OfflineDevice(models.Model):
    """A browser enrolled for offline access (roadmap 21.1).

    "Managed device" for offline pages and the offline queue: a browser that
    holds the random enrolment token (an HttpOnly cookie, only its SHA-256
    is stored here) of a row an administrator approved for that technician.
    The technician requests enrolment from Field Mode on that browser;
    a superuser approves or revokes it in Settings -> Offline access. With
    the offline mode set to "managed" only approved browsers keep pages and
    queue drafts. One enrolment per browser: a new request replaces the
    browser's token.
    """
    PENDING, APPROVED, REVOKED = 'pending', 'approved', 'revoked'
    STATUS_CHOICES = [(PENDING, 'Pending approval'), (APPROVED, 'Approved'), (REVOKED, 'Revoked')]

    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='offline_devices')
    label = models.CharField(max_length=80)
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING, db_index=True)
    user_agent = models.CharField(max_length=255, blank=True, default='')
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-requested_at']

    def __str__(self):
        return f'{self.label} ({self.user}, {self.status})'


class CustomMenuLink(models.Model):
    """A link an administrator adds to the left sidebar (roadmap 113.37).

    Install-global (one MSP per install): Settings → General → Menu Links.
    The sidebar draws the enabled links the user may see in a "Links" group
    (core.menu_links); the customer portal never shows them. The URL is an
    absolute http(s) address or a path on this site starting with one "/"
    (core.menu_links.validate_menu_url); the icon is a Font Awesome class.
    Hiding a link is presentation: the target page keeps its own checks.
    """
    EVERYONE, STAFF, SUPERUSERS = 'everyone', 'staff', 'superusers'
    VISIBILITY_CHOICES = [
        (EVERYONE, 'Everyone signed in'),
        (STAFF, 'MSP staff only'),
        (SUPERUSERS, 'Superusers only'),
    ]

    name = models.CharField(max_length=60)
    url = models.CharField(max_length=2000)
    icon = models.CharField(max_length=60, default='fa-link')
    visibility = models.CharField(max_length=12, choices=VISIBILITY_CHOICES, default=STAFF)
    open_in_new_tab = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'name', 'pk']

    def __str__(self):
        return self.name

    def clean(self):
        from core.menu_links import validate_icon, validate_menu_url
        from django.core.exceptions import ValidationError
        errors = {}
        for field, check in (('url', validate_menu_url), ('icon', validate_icon)):
            try:
                setattr(self, field, check(getattr(self, field)))
            except ValidationError as exc:
                errors[field] = exc.messages
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from core.menu_links import changed
        changed()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        from core.menu_links import changed
        changed()
        return result
