"""
Core admin configuration
"""
from django.contrib import admin
from django.contrib import messages
from .models import DeliveryOutbox, Organization, Tag, WebhookOutbox


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['name', 'slug']
    prepopulated_fields = {'slug': ('name',)}
    readonly_fields = ['created_at', 'updated_at']

    def get_deleted_objects(self, objs, request):
        """Roadmap 117.75: a customer holding finalized financial records is
        listed as protected, so the admin delete page and the bulk delete
        action refuse it (deactivate it instead)."""
        from core.customer_deletion import finalized_financial_records, refusal_message
        deleted, model_count, perms_needed, protected = super().get_deleted_objects(objs, request)
        protected = list(protected)
        for obj in objs:
            records = finalized_financial_records(obj)
            if records:
                protected.append(refusal_message(obj, records))
        return deleted, model_count, perms_needed, protected

    def delete_model(self, request, obj):
        """Override delete to show warning with data counts."""
        # Count related data
        counts = {
            'Assets': obj.assets.count() if hasattr(obj, 'assets') else 0,
            'Passwords': obj.passwords.count() if hasattr(obj, 'passwords') else 0,
            'Documents': obj.documents.count() if hasattr(obj, 'documents') else 0,
            'Contacts': obj.contacts.count() if hasattr(obj, 'contacts') else 0,
            'Processes': obj.processes.count() if hasattr(obj, 'processes') else 0,
            'Locations': obj.locations.count() if hasattr(obj, 'locations') else 0,
            'Integrations': (
                obj.psa_connections.count() + obj.rmm_connections.count()
                if hasattr(obj, 'psa_connections') and hasattr(obj, 'rmm_connections')
                else 0
            ),
        }

        # Show warning message
        total = sum(counts.values())
        if total > 0:
            detail = ', '.join([f"{k}: {v}" for k, v in counts.items() if v > 0])
            messages.warning(
                request,
                f"Deleting organization '{obj.name}' will cascade delete {total} related records: {detail}. "
                f"Audit logs will be preserved."
            )

        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        """Override bulk delete to show warning."""
        total_orgs = queryset.count()
        messages.warning(
            request,
            f"Deleting {total_orgs} organizations will cascade delete all their related data. "
            f"Audit logs will be preserved. This action cannot be undone."
        )
        super().delete_queryset(request, queryset)


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ['name', 'organization', 'color', 'created_at']
    list_filter = ['organization', 'created_at']
    search_fields = ['name']
    prepopulated_fields = {'slug': ('name',)}


class _OutboxAdmin(admin.ModelAdmin):
    """Stored background deliveries (51.98, 59.19): read only, with an
    action to try dead or cancelled rows again. Rows hold ids and display
    text only (never a secret)."""
    list_filter = ['status', 'created_at']
    readonly_fields = ['event_id', 'status', 'attempts', 'next_attempt_at', 'claimed_until', 'last_error',
                       'created_at', 'delivered_at']
    actions = ['retry_now']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.action(description='Try the selected deliveries again now', permissions=['retry'])
    def retry_now(self, request, queryset):
        from django.utils import timezone
        n = queryset.exclude(status='delivered').update(status='pending', attempts=0, claimed_until=None,
                                                        next_attempt_at=timezone.now())
        messages.info(request, f'{n} deliver{"y" if n == 1 else "ies"} queued again; the scheduler sends '
                               f'them within a minute.')

    def has_retry_permission(self, request):
        return request.user.is_superuser


@admin.register(WebhookOutbox)
class WebhookOutboxAdmin(_OutboxAdmin):
    list_display = ['event_type', 'webhook', 'status', 'attempts', 'next_attempt_at', 'last_error', 'created_at']
    list_filter = ['status', 'event_type', 'created_at']
    readonly_fields = _OutboxAdmin.readonly_fields + ['webhook', 'event_type', 'data']


@admin.register(DeliveryOutbox)
class DeliveryOutboxAdmin(_OutboxAdmin):
    list_display = ['kind', 'status', 'attempts', 'next_attempt_at', 'expires_at', 'last_error', 'created_at']
    list_filter = ['status', 'kind', 'created_at']
    readonly_fields = _OutboxAdmin.readonly_fields + ['kind', 'payload', 'progress', 'expires_at']
