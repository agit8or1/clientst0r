"""
REST API Views for Clientst0r
Provides full CRUD operations via RESTful API
"""
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django_filters.rest_framework import DjangoFilterBackend
import logging

from django.db import transaction
from django.db.models import Q

from rest_framework.exceptions import PermissionDenied

from accounts.permission_utils import (
    can_act_on_record, filter_by_org_perm, has_perm_for_org, orgs_with_perm, user_has_org_perm,
)
from assets.models import Asset, Contact
from docs.models import Document
from vault.models import Password
from vault.disclosure import DisclosureAuditError, DisclosureReadError, disclose, no_store, record_disclosure
from vault.permissions import (
    RevealDenied, can_access_password, denial_body, gate_reveal,
)
from core.models import Tag, Organization

from audit.guard import AuditUnavailable, audit_or_report, require_audit

from .authentication import AuditUnavailableError
from .permissions import is_machine_identity, key_level_label, key_role_allows
from .scoping import (
    accessible_org_ids, resolve_scope_org_ids, resolve_create_org,
)
from .serializers import (
    AssetSerializer, ContactSerializer, DocumentSerializer,
    PasswordListSerializer, PasswordDetailSerializer,
    TagSerializer, OrganizationSerializer
)

logger = logging.getLogger(__name__)


class OrganizationScopedViewSet(viewsets.ModelViewSet):
    """
    Base viewset that scopes every request to the organization(s) the caller
    may address.

    Single-organization keys and web sessions behave exactly as before. Keys
    with a broader `scope` (issue #134), and any caller passing
    ``?organization=<id|slug|all>``, can read/write across multiple client
    organizations. See `api.scoping` for the resolution rules.

    `view_perm` names the role flag (RoleTemplate / simple-role default) that
    gates reading this resource. It is applied on top of the key/session org
    scoping: a row is reachable only when its customer is both in scope AND a
    customer where the user holds `view_perm`. Every detail route and custom
    action goes through `get_object()` -> `get_queryset()`, so a row the user
    may not view answers 404 everywhere, not just on the list.
    """
    permission_classes = [IsAuthenticated]
    view_perm = None
    # Role flags for writes. Checked in the row's customer (and the target
    # customer on a move), and against the API key's Permission Level.
    create_perm = None
    edit_perm = None
    delete_perm = None

    def get_queryset(self):
        """Filter queryset to the org(s) resolved for this request."""
        base_queryset = super().get_queryset()
        if not hasattr(base_queryset.model, 'organization'):
            return base_queryset
        org_ids = resolve_scope_org_ids(self.request)
        return self.filter_view_perm(
            base_queryset.filter(organization_id__in=org_ids)
        )

    def filter_view_perm(self, queryset):
        """Narrow to customers where the user holds `view_perm`."""
        if not self.view_perm:
            return queryset
        if not key_role_allows(self.request, self.view_perm):
            return queryset.none()
        return self.filter_record_scope(
            filter_by_org_perm(queryset, self.request.user, self.view_perm), self.view_perm)

    def filter_record_scope(self, queryset, perm):
        """For API keys, also the record scope of the owner's grants (117.8):
        a member limited to their own or assigned records reaches only those
        through a key. A model without such fields gives a record-scoped grant
        nothing (accounts.scope denies by default)."""
        if getattr(self.request, 'api_key', None) is None:
            return queryset
        from accounts.scope import scoped_queryset
        names = {f.name for f in queryset.model._meta.get_fields()}
        return scoped_queryset(
            queryset, self.request.user, perm,
            owner_fields=tuple(f for f in ('created_by',) if f in names),
            assignee_fields=tuple(f for f in ('assigned_to',) if f in names))

    def require_perm(self, organization, perm, what, instance=None):
        """403 unless both the API key's level (if any) and the user's role
        in `organization` grant `perm`.

        117.41: with `instance` (edit / delete of an existing row) one grant
        holding `perm` must cover that row, so a member limited to own or
        assigned records acts on exactly those; without it (create) the
        permission is a capability at the customer, whatever the grant's
        record scope (the new row is the user's own)."""
        if not perm:
            return
        if not key_role_allows(self.request, perm):
            raise PermissionDenied(
                f"This API key's permission level ({key_level_label(self.request)}) "
                f"does not allow {what}."
            )
        user = self.request.user
        if instance is not None and organization is not None \
                and any(f.name == 'organization' for f in type(instance)._meta.get_fields()):
            allowed = can_act_on_record(user, instance, perm)
        elif organization is not None:
            allowed = user_has_org_perm(user, organization, perm)
        else:
            allowed = has_perm_for_org(user, organization, perm)
        if not allowed:
            raise PermissionDenied(f"You do not have permission to {what} here.")

    def check_tags(self, serializer, organization):
        """Tags attached through `tag_ids` must belong to the row's customer;
        the field accepted any tag id, so a row could carry (and echo back)
        another customer's tag."""
        tags = serializer.validated_data.get('tags')
        if tags and organization is not None and any(
                t.organization_id != organization.id for t in tags):
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'tag_ids': ["Tags must belong to the record's organization."]})

    def require_view_perm(self, organization):
        """403 unless the user holds `view_perm` in `organization`. Used on
        create / move so nobody writes rows into a customer they cannot read."""
        if self.view_perm and not (user_has_org_perm(self.request.user, organization, self.view_perm)
                                   if organization is not None
                                   else has_perm_for_org(self.request.user, organization, self.view_perm)):
            raise PermissionDenied(
                "You do not have permission to view this module for the "
                "target organization."
            )

    def perform_create(self, serializer):
        """Set organization (param > body > primary, access-checked) + created_by."""
        kwargs = {}
        model = serializer.Meta.model
        if hasattr(model, 'organization'):
            kwargs['organization'] = resolve_create_org(self.request, serializer)
            self.require_view_perm(kwargs['organization'])
            self.require_perm(kwargs['organization'], self.create_perm, 'create this')
            self.check_tags(serializer, kwargs['organization'])
        if hasattr(model, 'created_by'):
            kwargs['created_by'] = self.request.user
        serializer.save(**kwargs)

    def perform_update(self, serializer):
        """Set last_modified_by; block moving a row to an inaccessible org."""
        kwargs = {}
        instance_org = getattr(serializer.instance, 'organization', None)
        self.require_perm(instance_org, self.edit_perm, 'edit this', instance=serializer.instance)
        target_org = serializer.validated_data.get('organization')
        if target_org is not None and target_org.id not in set(
            accessible_org_ids(self.request)
        ):
            raise PermissionDenied(
                "You do not have access to the target organization for this object."
            )
        if target_org is not None and target_org.id != getattr(instance_org, 'id', None):
            # Moving a row to another customer needs org-wide view and edit there.
            if self.view_perm and not has_perm_for_org(self.request.user, target_org, self.view_perm):
                raise PermissionDenied("You do not have permission to view this module for the "
                                       "target organization.")
            if self.edit_perm and not has_perm_for_org(self.request.user, target_org, self.edit_perm):
                raise PermissionDenied("You do not have permission to edit this here.")
            self.require_perm(target_org, self.edit_perm, 'edit this')
        self.check_tags(serializer, target_org or instance_org)
        if hasattr(serializer.Meta.model, 'last_modified_by'):
            kwargs['last_modified_by'] = self.request.user
        serializer.save(**kwargs)

    def perform_destroy(self, instance):
        self.require_perm(getattr(instance, 'organization', None), self.delete_perm, 'delete this',
                          instance=instance)
        instance.delete()


class AssetViewSet(OrganizationScopedViewSet):
    """
    API endpoint for assets.

    list: Get all assets
    create: Create new asset
    retrieve: Get single asset
    update: Update asset
    destroy: Delete asset

    Filtering: ?asset_type=server&is_active=true
    Search: ?search=hostname
    """
    api_resource = 'assets'  # 51.85
    # 153.13: customer, creator and tags read with the page, not per row.
    queryset = Asset.objects.select_related('organization', 'created_by').prefetch_related('tags')
    serializer_class = AssetSerializer
    view_perm = 'assets_view'
    create_perm = 'assets_create'
    edit_perm = 'assets_edit'
    delete_perm = 'assets_delete'
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    # Asset doesn't have `is_active` or `location` columns — those were
    # carried over from an old model spec and crashed every list request
    # with `TypeError: 'Meta.fields' must not contain non-model field names`
    # until v3.17.193 caught it via the new api/ test suite.
    filterset_fields = ['asset_type', 'needs_reorder']
    # Phase 21 v3/v4 (v3.17.318): mac_address + ip_address join the
    # search field set so a tech who scans a MAC or IP barcode/QR
    # (or pastes one from a label scanner) finds the asset directly
    # via /api/assets/?search=<scanned-value>.
    search_fields = ['name', 'serial_number', 'model', 'manufacturer',
                     'mac_address', 'ip_address']
    ordering_fields = ['name', 'created_at', 'updated_at']
    ordering = ['-created_at']


class ContactViewSet(OrganizationScopedViewSet):
    """
    API endpoint for contacts. Contacts live in the assets module, so they
    are governed by `assets_view`.
    """
    api_resource = 'contacts'  # 51.85
    queryset = Contact.objects.select_related('organization')  # 153.13
    view_perm = 'assets_view'
    create_perm = 'assets_create'
    edit_perm = 'assets_edit'
    delete_perm = 'assets_delete'
    serializer_class = ContactSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['first_name', 'last_name', 'email', 'phone']
    ordering_fields = ['last_name', 'first_name', 'created_at']
    ordering = ['last_name', 'first_name']


class ReaderTextSearchFilter(filters.SearchFilter):
    """`?search=` over the text the caller may read: for customer users a word
    found only in an internal-only block does not match (117.177), the rule of
    the web, portal and mobile searches (docs.kb_visibility.text_search_q)."""

    def filter_queryset(self, request, queryset, view):
        from docs.kb_visibility import text_search_q
        from docs.permissions import is_customer_user
        customer = is_customer_user(request.user)
        for term in self.get_search_terms(request):
            queryset = queryset.filter(text_search_q(
                queryset, term, customer_copy=customer, fields=view.search_fields))
        return queryset


class DocumentViewSet(OrganizationScopedViewSet):
    """
    API endpoint for documents.

    Filtering: ?is_published=true&category=sop
    Search: ?search=server
    """
    api_resource = 'documents'  # 51.85
    # 153.13: customer, creator (and the creator's profile, which decides
    # whether a customer user gets the full source) and tags with the page.
    queryset = (Document.objects.select_related('organization', 'created_by__profile')
                .prefetch_related('tags'))
    serializer_class = DocumentSerializer
    view_perm = 'docs_view'
    create_perm = 'docs_create'
    edit_perm = 'docs_edit'
    delete_perm = 'docs_delete'
    filter_backends = [DjangoFilterBackend, ReaderTextSearchFilter, filters.OrderingFilter]
    filterset_fields = ['is_published', 'is_template', 'is_archived', 'category', 'content_type']
    search_fields = ['title', 'body']
    ordering_fields = ['title', 'created_at', 'updated_at']
    ordering = ['-updated_at']

    def get_queryset(self):
        """Same reader rule as the web app and GraphQL: customer users never
        get internal-only documentation, and drafts / pending-review rows
        need edit rights in their customer (before this release every row the
        caller could view was returned)."""
        from django.db.models import Q
        from docs.permissions import _django_staff_without_role, visible_documents
        qs = visible_documents(super().get_queryset(), self.request.user)
        user = self.request.user
        if _django_staff_without_role(user):
            return qs
        live = Q(is_published=True, is_draft=False) | Q(is_template=True)
        editable = orgs_with_perm(user, 'docs_edit')
        publishable = orgs_with_perm(user, 'docs_publish')
        if editable is None or publishable is None:
            return qs
        return qs.filter(live | Q(organization_id__in=set(editable) | set(publishable)))

    def _require_kb_rights(self, document, action):
        """Global KB articles follow the KB rules of the web app
        (docs.permissions: kb_edit_articles / kb_publish_articles; delete by
        superusers only), not the docs_* flags of the customer that holds them."""
        if not getattr(document, 'is_global', False):
            return
        from docs import permissions as doc_perms
        check = {'edit': doc_perms.can_edit, 'publish': doc_perms.can_publish,
                 'delete': doc_perms.can_delete}[action]
        if not check(self.request.user, document):
            raise PermissionDenied(f'You may not {action} global knowledge base articles.')

    def _require_source_access(self, document):
        from docs.permissions import may_see_full_source
        if not may_see_full_source(self.request.user, document):
            raise PermissionDenied('This document is maintained by your provider.')

    def _require_publish_if_changed(self, serializer, current):
        """Publishing or unpublishing through the `is_published` field needs
        `docs_publish`, like the publish action. On create a missing field
        means the model default (published), so it counts as publishing."""
        wanted = serializer.validated_data.get('is_published')
        if wanted is None and serializer.instance is None:
            wanted = Document._meta.get_field('is_published').default
        if wanted is not None and wanted != current:
            org = (serializer.validated_data.get('organization')
                   or getattr(serializer.instance, 'organization', None)
                   or resolve_create_org(self.request, serializer))
            self.require_perm(org, 'docs_publish', 'publish or unpublish documents',
                              instance=serializer.instance)

    def perform_create(self, serializer):
        self._require_publish_if_changed(serializer, False)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self._require_source_access(serializer.instance)
        self._require_kb_rights(serializer.instance, 'edit')
        if 'is_published' in serializer.validated_data and \
                serializer.validated_data['is_published'] != serializer.instance.is_published:
            self._require_kb_rights(serializer.instance, 'publish')
        if serializer.instance.requires_approval and not serializer.instance.is_template:
            # As on the web (docs.permissions.apply_publish_rules): every edit
            # of an approval-gated document takes it offline into a draft.
            serializer.validated_data['is_published'] = False
        else:
            self._require_publish_if_changed(serializer, serializer.instance.is_published)
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self._require_kb_rights(instance, 'delete')
        super().perform_destroy(instance)

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        """Publish a document."""
        document = self.get_object()
        self._require_source_access(document)
        self._require_kb_rights(document, 'publish')
        self.require_perm(document.organization, 'docs_publish', 'publish documents', instance=document)
        document.is_published = True
        document.save()
        return Response({'status': 'published'})

    @action(detail=True, methods=['post'])
    def archive(self, request, pk=None):
        """Archive a document."""
        document = self.get_object()
        self._require_source_access(document)
        self._require_kb_rights(document, 'edit')
        self.require_perm(document.organization, 'docs_edit', 'archive documents', instance=document)
        document.is_archived = True
        document.save()
        return Response({'status': 'archived'})


class VaultMetadataSearchFilter(filters.SearchFilter):
    """``?search=`` for vault entries (151.17): plaintext columns by substring as
    before, metadata the install stores encrypted by exact blind index only
    (vault.metadata.search_q), never by a substring of its ciphertext."""

    def filter_queryset(self, request, queryset, view):
        from vault.metadata import search_q
        terms = self.get_search_terms(request)
        fields = tuple(getattr(view, 'search_fields', ()) or ())
        if not terms or not fields:
            return queryset
        for term in terms:
            queryset = queryset.filter(search_q(term, fields))
        return queryset


class PasswordViewSet(OrganizationScopedViewSet):
    """
    API endpoint for passwords.

    SECURITY NOTICE:
    - List endpoint returns metadata only (no passwords)
    - Retrieve endpoint returns passwords only with ?reveal=true
    - All password access is logged for audit

    Filtering: ?password_type=otp&is_expired=false
    Search: ?search=github
    """
    api_resource = 'vault'  # 51.85
    queryset = Password.objects.all()
    view_perm = 'vault_view'
    filter_backends = [DjangoFilterBackend, VaultMetadataSearchFilter, filters.OrderingFilter]
    filterset_fields = ['password_type']
    search_fields = ['title', 'username', 'url']
    ordering_fields = ['title', 'created_at', 'updated_at']
    ordering = ['title']

    def get_serializer_class(self):
        """Use different serializers for list vs detail."""
        if self.action == 'list':
            return PasswordListSerializer
        return PasswordDetailSerializer

    def filter_view_perm(self, queryset):
        """Org-scoped shared entries need `vault_view` in their customer; the
        caller's own personal (My Vault) entries stay visible regardless.
        Other users' personal entries are never visible."""
        user = self.request.user
        if not key_role_allows(self.request, self.view_perm):
            return queryset.none()
        own_personal = Q(is_personal=True, personal_owner=user)
        allowed = orgs_with_perm(user, self.view_perm)
        if allowed is None:
            shared = Q(is_personal=False)
        else:
            shared = Q(is_personal=False, organization_id__in=allowed)
        if getattr(self.request, 'api_key', None) is not None:
            scoped = self.filter_record_scope(queryset.filter(shared), self.view_perm)
            return queryset.filter(Q(pk__in=scoped.values('pk')) | own_personal)
        return queryset.filter(shared | own_personal)

    # --- 151.5 (WP-02b): every path through vault.policy.decide() ----------

    def get_throttles(self):
        """The user / key throttles, plus the vault's reveal and one-time-code
        counters (INVENTORY G-03): shared with the web app, extension and
        portal (`vault.reveal`, 30/h) and the TOTP limit (`vault.totp`, 100/h)."""
        from .throttles import VaultRevealRateThrottle, VaultTotpRateThrottle
        return super().get_throttles() + [VaultRevealRateThrottle(), VaultTotpRateThrottle()]

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, 'action', None) == 'list':
            # Lockdown, suspension and identity, per customer (decide(action='list')).
            from vault.channel_access import filter_listable
            queryset = filter_listable(self.request, 'api', queryset)
            # 153.13: customer and tags read with the page, not per row.
            queryset = queryset.select_related('organization').prefetch_related('tags')
        return queryset

    def finalize_response(self, request, response, *args, **kwargs):
        """Vault responses are never cached (INVENTORY G-12): metadata
        included, not only secrets."""
        response = super().finalize_response(request, response, *args, **kwargs)
        return no_store(response)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        if response.status_code == 200:
            from vault.channel_access import audit_metadata
            data = response.data
            count = data.get('count') if isinstance(data, dict) else len(data or [])
            audit_metadata(request, 'api', count=count, query=request.query_params.get('search', ''))
        return response

    def _decide(self, action, password=None, **kwargs):
        from vault.channel_access import check
        return check(self.request, 'api', action, password, **kwargs)

    def _raise_refused(self, decision, password=None):
        """A refused write: the decision's status and stable code."""
        from rest_framework.exceptions import APIException
        from vault.channel_access import refusal_body
        exc = APIException(detail=refusal_body(decision, password, message_key='detail', user=self.request.user))
        exc.status_code = decision.status
        raise exc

    def _denied(self, password, denial, channel):
        audit_or_report(
            f'credential_{channel}_refused', request=self.request,
            organization=password.organization,
            user=self.request.user,
            action='reveal_blocked',
            object_type='password',
            object_id=password.id,
            object_repr=password.title,
            description=f"API {channel} blocked: {denial.detail}",
            success=False,
            extra_data={'channel': 'api', 'code': denial.code},
        )
        # Stable `code` for clients (117.93); legacy flags kept.
        return Response(denial_body(denial, password, user=self.request.user), status=denial.status)

    def _require_key(self, perm, what):
        if not key_role_allows(self.request, perm):
            raise PermissionDenied(
                f"This API key's permission level ({key_level_label(self.request)}) "
                f"does not allow {what}."
            )

    def _key_reveal_denial(self, password=None):
        """RevealDenied when the API key's level may not see secrets, its
        resource scope gives the vault read-only access (151.5, G-06), or the
        entry needs an approval: an approval is granted to a person for an
        interactive reveal, and a machine identity never uses it (117.8)."""
        if not key_role_allows(self.request, 'vault_view_password'):
            return RevealDenied(
                403, f"This API key's permission level ({key_level_label(self.request)}) "
                     "does not allow revealing passwords.")
        from vault.channel_access import api_key_may_reveal, api_scope_refusal
        if not api_key_may_reveal(self.request):
            return api_scope_refusal()
        if password is not None and is_machine_identity(self.request):
            return self._approval_denial(password)
        return None

    def _approval_denial(self, password):
        """The refusal for a machine identity when the entry needs an approval,
        by its own flag or by its classification policy; None otherwise. A
        policy that cannot be read refuses."""
        from vault.approvals import approval_needed, policy_for
        try:
            needed = approval_needed(password, policy_for(password, self.request))
        except Exception:  # fail closed
            logger.exception('vault policy unavailable for entry %s', password.pk)
            return RevealDenied(503, 'The vault policy could not be evaluated; nothing was revealed.')
        if not needed:
            return None
        return RevealDenied(
            403, 'This credential needs an approval before reveal; approved reveals are made by '
                 'signing in to Clientst0r, not with an API key.')

    def _audit_change(self, password, *, operation, action, description, fields=None):
        """Durable audit entry for a REST vault change, written inside the
        change's transaction (51.93): when it cannot be written the change is
        rolled back and the caller gets the 117.10 503. Field names only,
        never values."""
        extra = {'channel': 'api'}
        if fields is not None:
            extra['fields'] = sorted(fields)
        try:
            require_audit(operation, request=self.request, user=self.request.user, action=action,
                          organization=password.organization, object_type='password',
                          object_id=password.pk, object_repr=(password.title or '')[:255],
                          description=description, extra_data=extra)
        except AuditUnavailable:
            logger.exception('API vault %s refused for entry %s: the audit entry could not be written; '
                             'change rolled back', operation, password.pk)
            raise AuditUnavailableError() from None

    def perform_create(self, serializer):
        self._require_key('vault_create', 'creating passwords')
        org = resolve_create_org(self.request, serializer)
        if not user_has_org_perm(self.request.user, org.id, 'vault_create'):
            raise PermissionDenied('You do not have permission to create passwords.')
        _, decision = self._decide('create', organization_id=org.id)
        if not decision.allowed:
            self._raise_refused(decision)
        fields = list(serializer.validated_data.keys())
        with transaction.atomic():
            super().perform_create(serializer)
            password = serializer.instance
            self._audit_change(password, operation='vault_create', action='create',
                               description=f"Password '{password.title}' created via API", fields=fields)

    def perform_update(self, serializer):
        self._require_key('vault_edit', 'editing passwords')
        instance = serializer.instance
        if not can_access_password(self.request.user, instance, 'vault_edit'):
            raise PermissionDenied('You do not have permission to edit this password.')
        target_org = serializer.validated_data.get('organization')
        moving = ('organization' in serializer.validated_data
                  and getattr(target_org, 'pk', None) != instance.organization_id)
        if moving:
            # 151.5 (G-04): a move needs vault_edit in the source and
            # vault_create + vault_edit in the target (decide(action='move')).
            # A refusal is audited (vault_access_denied with its code); the
            # answer stays the 51.148 400 either way, so clients see no change.
            self._decide('move', instance, target_organization_id=getattr(target_org, 'pk', None))
            # Moves are refused (51.148) even when decide() allows them: the
            # stored secrets are bound to their organization and re-encrypting
            # them for the target arrives with envelope encryption v3 (151.6).
            # Same-organization values are accepted unchanged.
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'organization': [
                'Vault entries cannot be moved to another organization. Create the entry in the '
                'target organization and delete the original.']})
        _, decision = self._decide('edit', instance)
        if not decision.allowed:
            self._raise_refused(decision, instance)
        # Secret fields are read-only in PasswordDetailSerializer, so REST
        # never overwrites a secret (G-13 does not arise here).
        fields = list(serializer.validated_data.keys())
        rotated = bool({'password', 'otp_secret', 'license_key', 'secure_notes'} & set(fields))
        with transaction.atomic():
            super().perform_update(serializer)
            password = serializer.instance
            self._audit_change(password, operation='vault_rotate' if rotated else 'vault_update',
                               action='update', fields=fields,
                               description=f"Password '{password.title}' updated via API"
                                           + (f" (changed: {', '.join(sorted(fields))})" if fields else ''))

    def perform_destroy(self, instance):
        self._require_key('vault_delete', 'deleting passwords')
        if not can_access_password(self.request.user, instance, 'vault_delete'):
            raise PermissionDenied('You do not have permission to delete this password.')
        _, decision = self._decide('delete', instance)
        if not decision.allowed:
            self._raise_refused(decision, instance)
        with transaction.atomic():
            # Written first: the row (and its id) still exist; a failure
            # rolls the deletion back with it.
            self._audit_change(instance, operation='vault_delete', action='delete',
                               description=f"Password '{instance.title}' deleted via API")
            super().perform_destroy(instance)

    def _disclose_fields(self, request, password, *, description, with_otp):
        """Audit each disclosed field (password, license key, one-time code)
        durably, spend the approval, then read them (117.50, 151.5 G-05):
        nothing is decrypted before its audit row is written, and a failed
        write or read discloses nothing."""
        from vault.policy import AccessRequest
        has_license = bool(password.license_key)
        otp = with_otp and password.password_type == 'otp' and bool(password.otp_secret)
        access = AccessRequest(user=request.user, request=request, channel='api', action='reveal_password',
                               credential=password)
        extra = {'scope_transition': True} if getattr(request, '_vault_read_scope_transition', False) else None

        def read():
            values = {'password': password.get_password()}
            if has_license:
                values['license_key'] = password.get_license_key()  # envelope-v3 aware (151.6)
            if otp:
                values['otp_code'] = password.generate_otp()
            return values

        with transaction.atomic():
            if has_license:
                self._gate_field(request, password, 'reveal_license_key')
                record_disclosure(request, password, action='reveal', channel='api', field='license_key',
                                  description=f"License key of '{password.title}' revealed via API", extra=extra)
            if otp:
                self._gate_field(request, password, 'totp_code')
                record_disclosure(request, password, action='read', channel='api', field='totp_code',
                                  description=f"OTP generated for '{password.title}' via API", extra=extra)
            return disclose(request, password, channel='api', field='password', description=description,
                            reveal=read, access=access, extra=extra)

    def _gate_field(self, request, password, action):
        gate_reveal(request, password, channel='api', action=action)

    def retrieve(self, request, *args, **kwargs):
        """Metadata (audited, decide(action='view_metadata')); with
        ?reveal=true the secrets, through the reveal gate and disclose()."""
        instance = self.get_object()
        revealing = request.query_params.get('reveal') == 'true'
        if revealing:
            denial = self._key_reveal_denial(instance)
            if denial is not None:
                return self._denied(instance, denial, 'reveal')
            try:
                gate_reveal(request, instance, channel='api')
            except RevealDenied as denial:
                return self._denied(instance, denial, 'reveal')
        else:
            _, decision = self._decide('view_metadata', instance)
            if not decision.allowed:
                from vault.channel_access import refusal_body
                return Response(refusal_body(decision, instance, user=request.user), status=decision.status)
        org = instance.organization

        # The serializer never decrypts (151.5, G-05): secrets are masked
        # unless disclose() has audited them and put them in the context.
        if revealing:
            try:
                values = self._disclose_fields(request, instance, with_otp=True,
                                               description=f"Password '{instance.title}' revealed via API")
            except RevealDenied as denial:
                return self._denied(instance, denial, 'reveal')
            except DisclosureReadError:
                return Response({'error': 'Failed to decrypt password'},
                                status=status.HTTP_500_INTERNAL_SERVER_ERROR)
            except DisclosureAuditError as e:
                return no_store(Response({'error': str(e)}, status=e.status))
            serializer = self.get_serializer(instance, context={**self.get_serializer_context(),
                                                                'revealed': values})
            return no_store(Response(serializer.data))
        serializer = self.get_serializer(instance)
        data = serializer.data
        # A metadata read continues when the audit entry cannot be written;
        # the failure is reported (117.10).
        audit_or_report('credential_metadata_read', request=request, organization=org,
                        user=request.user, action='read', object_type='password',
                        object_id=instance.id, object_repr=instance.title,
                        description=f"Password '{instance.title}' accessed via API",
                        extra_data={'channel': 'api'})
        return Response(data)

    @action(detail=True, methods=['post'])
    def reveal(self, request, pk=None):
        """
        Explicitly reveal password (alternative to ?reveal=true).
        POST /api/passwords/{id}/reveal/
        """
        password = self.get_object()
        denial = self._key_reveal_denial(password)
        if denial is not None:
            return self._denied(password, denial, 'reveal')
        try:
            gate_reveal(request, password, channel='api')
        except RevealDenied as denial:
            return self._denied(password, denial, 'reveal')

        try:
            values = self._disclose_fields(request, password, with_otp=False,
                                           description=f"Password '{password.title}' revealed via API")
        except RevealDenied as denial:
            return self._denied(password, denial, 'reveal')
        except DisclosureReadError:
            return Response({'error': 'Failed to decrypt password'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except DisclosureAuditError as e:
            return no_store(Response({'error': str(e)}, status=e.status))
        body = {'password': values['password']}
        if 'license_key' in values:
            body['license_key'] = values['license_key']
        return no_store(Response(body))

    @action(detail=True, methods=['get'])
    def otp(self, request, pk=None):
        """
        Generate OTP code.
        GET /api/passwords/{id}/otp/
        """
        password = self.get_object()
        denial = self._key_reveal_denial(password)
        if denial is not None:
            return self._denied(password, denial, 'otp')
        try:
            gate_reveal(request, password, channel='api', action='totp_code')
        except RevealDenied as denial:
            return self._denied(password, denial, 'otp')

        if password.password_type != 'otp':
            return Response(
                {'error': 'Not an OTP entry'},
                status=status.HTTP_400_BAD_REQUEST
            )
        if not password.otp_secret:
            return Response({'error': 'OTP secret not configured'}, status=status.HTTP_400_BAD_REQUEST)

        def generate():
            code = password.generate_otp()
            if not code:
                raise ValueError('no code')
            return code

        # The audit row is written before the code is generated (117.50,
        # 151.5 G-05); a code that cannot be generated rolls it back.
        from vault.policy import AccessRequest
        access = AccessRequest(user=request.user, request=request, channel='api', action='totp_code',
                               credential=password)
        try:
            otp_code = disclose(request, password, action='read', consume=False, channel='api',
                                field='totp_code', description=f"OTP generated for '{password.title}' via API",
                                reveal=generate, access=access)
        except RevealDenied as denial:
            return self._denied(password, denial, 'otp')
        except DisclosureReadError:
            return Response({'error': 'OTP secret not configured'}, status=status.HTTP_400_BAD_REQUEST)
        except DisclosureAuditError as e:
            return no_store(Response({'error': str(e)}, status=e.status))
        return no_store(Response({'otp': otp_code}))


class TagViewSet(OrganizationScopedViewSet):
    """
    API endpoint for tags.
    """
    api_resource = 'tags'  # 51.85
    queryset = Tag.objects.all()
    serializer_class = TagSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name']
    ordering = ['name']

    def _require_tag_admin(self):
        """Tag management is superuser-only in the web app (core.tag_views);
        the API let any member create, rename and delete tags."""
        if not self.request.user.is_superuser:
            raise PermissionDenied('Only superusers can manage tags.')
        if not key_role_allows(self.request, 'assets_edit'):
            raise PermissionDenied(
                f"This API key's permission level ({key_level_label(self.request)}) "
                "does not allow managing tags."
            )

    def perform_create(self, serializer):
        self._require_tag_admin()
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self._require_tag_admin()
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self._require_tag_admin()
        super().perform_destroy(instance)


class OrganizationViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint for organizations (read-only).

    Returns every organization the caller may address — for a multi-org key
    (issue #134) this is the full client list, so a single-pane-of-glass
    consumer can discover which organizations to query.
    """
    api_resource = 'organizations'  # 51.85
    queryset = Organization.objects.all()
    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """Only show organizations the caller has access to."""
        return Organization.objects.filter(
            id__in=accessible_org_ids(self.request),
            is_active=True,
        ).distinct()
