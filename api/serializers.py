"""
REST API Serializers for Clientst0r
"""
from rest_framework import serializers
from django.contrib.auth.models import User
from assets.models import Asset, Contact
from docs.models import Document
from vault.models import Password
from core.models import Organization, Tag


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name']
        read_only_fields = ['id']


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ['id', 'name', 'slug', 'color']
        read_only_fields = ['id', 'slug']


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ['id', 'name', 'slug', 'description', 'created_at']
        read_only_fields = ['id', 'slug', 'created_at']


class OrganizationScopedSerializerMixin(serializers.ModelSerializer):
    """
    Surfaces the owning organization on every API resource (issue #134) so a
    single-pane-of-glass consumer can tell which client a row belongs to, and
    optionally target a client on create via the writable `organization` field.
    Access to the requested org is enforced server-side in the viewset.
    """
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(), required=False
    )
    organization_name = serializers.CharField(
        source='organization.name', read_only=True
    )


class AssetSerializer(OrganizationScopedSerializerMixin):
    tags = TagSerializer(many=True, read_only=True)
    tag_ids = serializers.PrimaryKeyRelatedField(
        many=True, write_only=True, queryset=Tag.objects.all(), source='tags', required=False
    )
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)
    # Built-in or custom asset type code (v3.17.621).
    asset_type = serializers.CharField(max_length=50, required=False)
    asset_type_display = serializers.CharField(source='get_asset_type_display', read_only=True)
    custom_fields = serializers.JSONField(required=False)

    def validate_asset_type(self, value):
        from assets.custom_types import is_valid_asset_type
        if not is_valid_asset_type(value):
            raise serializers.ValidationError(f'Unknown asset type "{value}".')
        return value

    def validate_custom_fields(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError('custom_fields must be a JSON object.')
        return value

    class Meta:
        model = Asset
        # `location` and `is_active` were carried over from an older Asset
        # spec and crashed every list/detail request with
        # `ImproperlyConfigured: Field name 'location' is not valid for
        # model 'Asset'`. Removed in v3.17.193 alongside the matching fix
        # in AssetViewSet.filterset_fields.
        fields = [
            'id', 'organization', 'organization_name',
            'name', 'asset_type', 'asset_type_display', 'serial_number', 'model', 'manufacturer',
            'hostname', 'ip_address', 'notes', 'custom_fields', 'tags', 'tag_ids',
            'needs_reorder', 'created_at', 'updated_at', 'created_by', 'created_by_name'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'created_by']


class ContactSerializer(OrganizationScopedSerializerMixin):
    class Meta:
        model = Contact
        fields = [
            'id', 'organization', 'organization_name',
            'first_name', 'last_name', 'email', 'phone', 'title',
            'notes', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class DocumentSerializer(OrganizationScopedSerializerMixin):
    tags = TagSerializer(many=True, read_only=True)
    tag_ids = serializers.PrimaryKeyRelatedField(
        many=True, write_only=True, queryset=Tag.objects.all(), source='tags', required=False
    )
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)

    class Meta:
        model = Document
        fields = [
            'id', 'organization', 'organization_name',
            'title', 'slug', 'body', 'content_type', 'category',
            'is_published', 'is_template', 'is_archived',
            'is_client_visible', 'is_featured_in_portal',
            'tags', 'tag_ids', 'created_at', 'updated_at',
            'created_by', 'created_by_name'
        ]
        # Portal visibility is set in the web UI (a publishing decision); the
        # API reports it so integrations can tell internal from external.
        read_only_fields = ['id', 'slug', 'created_at', 'updated_at', 'created_by',
                            'is_client_visible', 'is_featured_in_portal']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request is not None and 'body' in data:
            # Customer users get MSP-written articles without internal blocks.
            from docs.permissions import body_source_for
            data['body'] = body_source_for(request.user, instance)
        return data


class PasswordListSerializer(serializers.ModelSerializer):
    """
    Limited serializer for password list (no actual password data).
    """
    tags = TagSerializer(many=True, read_only=True)
    password_type_display = serializers.CharField(source='get_password_type_display', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    # 151.16: a client-side protected entry opens only in the web app; clients
    # show that instead of offering a reveal (the server refuses it anyway).
    high_security = serializers.SerializerMethodField()

    class Meta:
        model = Password
        fields = [
            'id', 'organization', 'organization_name',
            'title', 'password_type', 'password_type_display',
            'username', 'url', 'tags', 'expires_at', 'is_expired',
            'created_at', 'updated_at', 'high_security',
        ]
        read_only_fields = ['id', 'organization', 'created_at', 'updated_at', 'is_expired']

    def get_high_security(self, obj):
        return getattr(obj, 'protection', 'server') == 'host_proof'


class PasswordDetailSerializer(OrganizationScopedSerializerMixin):
    """
    Detailed serializer - requires special permission to access password field.
    """
    tags = TagSerializer(many=True, read_only=True)
    tag_ids = serializers.PrimaryKeyRelatedField(
        many=True, write_only=True, queryset=Tag.objects.all(), source='tags', required=False
    )
    password = serializers.SerializerMethodField()
    otp_code = serializers.SerializerMethodField()
    license_key = serializers.SerializerMethodField()

    class Meta:
        model = Password
        fields = [
            'id', 'organization', 'organization_name',
            'title', 'password_type', 'username', 'password', 'url',
            'otp_issuer', 'otp_code', 'license_key', 'notes', 'expires_at', 'tags', 'tag_ids',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'password', 'otp_code', 'license_key', 'created_at', 'updated_at']

    def _revealed(self):
        """The values PasswordViewSet put in the context after disclose()
        audited them (151.5, INVENTORY G-05). The serializer itself never
        decrypts: without them every secret is masked, so a response can only
        carry what was audited first. Create/update responses never carry
        secrets."""
        revealed = self.context.get('revealed')
        return revealed if isinstance(revealed, dict) else None

    def get_password(self, obj):
        revealed = self._revealed()
        if revealed is not None and 'password' in revealed:
            return revealed['password']
        return '**********'

    def get_license_key(self, obj):
        """Software license key, under the same rule as the password."""
        revealed = self._revealed()
        if revealed is not None and 'license_key' in revealed:
            return revealed['license_key']
        if not obj.license_key:
            return None
        return '**********'

    def get_otp_code(self, obj):
        """Current OTP code, only when it was disclosed (audited) first."""
        revealed = self._revealed()
        if revealed is not None:
            return revealed.get('otp_code')
        return None
