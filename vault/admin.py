"""
Vault admin configuration
"""
from django.contrib import admin
from .models import Password, PasswordRelation


@admin.register(Password)
class PasswordAdmin(admin.ModelAdmin):
    """151.9 (INVENTORY G-19): the Django admin is not a vault channel. It
    never shows a secret or its ciphertext (password, secure notes, TOTP seed
    including legacy plaintext otpauth:// seeds, license key) or the free-form
    custom fields (imports put card and identity data there), never lists
    another user's personal entry, and cannot change who may see an entry,
    its customer, classification or approval gate, or delete entries: those
    go through the vault pages, where vault.policy decides and every change
    is audited."""
    list_display = ['title', 'username', 'organization', 'created_by', 'created_at']
    list_filter = ['organization', 'created_at']
    search_fields = ['title', 'username', 'url']
    exclude = ['encrypted_password', 'encrypted_notes', 'otp_secret', 'license_key', 'custom_fields']
    readonly_fields = ['created_at', 'updated_at', 'organization', 'is_personal', 'personal_owner',
                       'requires_reveal_approval', 'classification', 'usage', 'protection',
                       'policy_overrides', 'record_uuid', 'crypto_version']
    raw_id_fields = ['created_by', 'last_modified_by']
    filter_horizontal = ['tags']

    def get_queryset(self, request):
        from django.db.models import Q
        qs = super().get_queryset(request)
        # Personal (My Vault) entries: their owner only, here as everywhere.
        return qs.filter(Q(is_personal=False) | Q(personal_owner=request.user))

    def get_readonly_fields(self, request, obj=None):
        # Never show decrypted password in admin
        return self.readonly_fields

    def has_add_permission(self, request):
        return False  # secrets are set through the vault pages (encryption, policy, audit)

    def has_delete_permission(self, request, obj=None):
        return False  # deletion is audited and decided in the vault pages

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop('delete_selected', None)
        return actions


@admin.register(PasswordRelation)
class PasswordRelationAdmin(admin.ModelAdmin):
    list_display = ['password', 'relation_type', 'relation_id', 'created_at']
    list_filter = ['relation_type']
    raw_id_fields = ['password']


# --- vault security state (151.2): read-only, no secrets -----------------------------

from .models_security import VaultLockdown, VaultSecurityIncident  # noqa: E402


class _ReadOnlyAdmin(admin.ModelAdmin):
    """Evidence: viewable in the admin, never added, edited or deleted
    there (lockdown and recovery go through their own audited flows)."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(VaultSecurityIncident)
class VaultSecurityIncidentAdmin(_ReadOnlyAdmin):
    list_display = ['id', 'severity', 'status', 'rule_key', 'actor_id', 'organization', 'occurrences',
                    'last_seen']
    list_filter = ['severity', 'status', 'rule_key']
    readonly_fields = ['severity', 'status', 'rule_key', 'actor_id', 'source', 'organization', 'dedupe_key',
                       'first_seen', 'last_seen', 'occurrences', 'summary', 'acknowledged_by',
                       'acknowledged_at', 'resolved_by', 'resolved_at', 'resolution', 'ticket', 'lockdown']


@admin.register(VaultLockdown)
class VaultLockdownAdmin(_ReadOnlyAdmin):
    list_display = ['id', 'scope', 'organization', 'target_user', 'activated_by', 'activated_at',
                    'recovered_at', 'recovery_method']
    list_filter = ['scope', 'recovery_method']
    readonly_fields = ['scope', 'organization', 'target_user', 'classification', 'reason', 'activated_by',
                       'activated_at', 'activation_generation', 'recovered_at', 'recovered_by',
                       'recovery_method', 'incident']
