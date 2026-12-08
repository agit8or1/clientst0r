"""
Documentation readiness: what an MSP has decided must be documented for its
customers, and the per-customer exceptions it has accepted.

A DocumentationStandard says "for every customer in scope we must have
documented A, B, C". Each StandardRequirement is one checkable rule (see
`readiness.params` for the kinds and their parameters). Scores are computed
on read by `readiness.scoring`; nothing here stores a result.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.models import Organization


def agreement_types():
    """{contract_type: label} of the PSA service agreements (psa.Contract)."""
    from psa.models import Contract
    return dict(Contract.CONTRACT_TYPES)


class DocumentationStandard(models.Model):
    SCOPE_ALL = 'all'
    SCOPE_ORG_TYPE = 'org_type'
    SCOPE_ASSET_TYPE = 'asset_type'
    SCOPE_INDUSTRY = 'industry'
    SCOPE_AGREEMENT = 'agreement'
    SCOPE_CHOICES = [
        (SCOPE_ALL, 'Every customer'),
        (SCOPE_ORG_TYPE, 'Customers of a given type'),
        (SCOPE_ASSET_TYPE, 'Customers with assets of a given type'),
        (SCOPE_INDUSTRY, 'Customers in an industry'),
        (SCOPE_AGREEMENT, 'Customers with an active agreement of a given type'),
    ]

    name = models.CharField(max_length=200, unique=True)
    description = models.TextField(blank=True)
    scope = models.CharField(max_length=20, choices=SCOPE_CHOICES, default=SCOPE_ALL)
    # Organization.organization_type value for SCOPE_ORG_TYPE, Asset.asset_type
    # value for SCOPE_ASSET_TYPE, the industry (Customer 360 profile, matched
    # without regard to case) for SCOPE_INDUSTRY, a psa.Contract.contract_type
    # for SCOPE_AGREEMENT, blank for SCOPE_ALL.
    scope_value = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    # Phase 116.22: open a PSA ticket for a customer when one of this
    # standard's critical requirements is unmet (readiness.tickets).
    open_tickets = models.BooleanField(
        default=False,
        help_text='Open a ticket for a customer when a critical requirement of this standard is unmet.')
    version = models.PositiveIntegerField(
        default=1, help_text='Bumped every time the standard or its requirements are edited.')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='readiness_standards_created')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'readiness_standards'
        ordering = ['name']

    def __str__(self):
        return self.name

    def clean(self):
        from assets.models import Asset
        if self.scope == self.SCOPE_ALL:
            self.scope_value = ''
        elif self.scope == self.SCOPE_ORG_TYPE:
            valid = {k for k, _ in Organization.ORGANIZATION_TYPE_CHOICES if k}
            if self.scope_value not in valid:
                raise ValidationError({'scope_value': 'Choose a customer type.'})
        elif self.scope == self.SCOPE_ASSET_TYPE:
            valid = {k for k, _ in Asset.ASSET_TYPES}
            if self.scope_value not in valid:
                raise ValidationError({'scope_value': 'Choose an asset type.'})
        elif self.scope == self.SCOPE_INDUSTRY:
            self.scope_value = ' '.join((self.scope_value or '').split())
            if not self.scope_value:
                raise ValidationError({'scope_value': 'Enter an industry.'})
        elif self.scope == self.SCOPE_AGREEMENT:
            if self.scope_value not in agreement_types():
                raise ValidationError({'scope_value': 'Choose an agreement type.'})

    @property
    def scope_label(self):
        if self.scope == self.SCOPE_ORG_TYPE:
            label = dict(Organization.ORGANIZATION_TYPE_CHOICES).get(self.scope_value, self.scope_value)
            return f'Customers of type "{label}"'
        if self.scope == self.SCOPE_ASSET_TYPE:
            from assets.models import Asset
            label = dict(Asset.ASSET_TYPES).get(self.scope_value, self.scope_value)
            return f'Customers with {label} assets'
        if self.scope == self.SCOPE_INDUSTRY:
            return f'Customers in the "{self.scope_value}" industry'
        if self.scope == self.SCOPE_AGREEMENT:
            label = agreement_types().get(self.scope_value, self.scope_value)
            return f'Customers with an active "{label}" agreement'
        return 'Every customer'


class StandardRequirement(models.Model):
    KIND_DOCUMENT_EXISTS = 'document_exists'
    KIND_DOCUMENT_FRESH = 'document_fresh'
    KIND_DOCUMENT_OWNER = 'document_owner'
    KIND_ASSET_FIELDS = 'asset_fields'
    KIND_CONTACT_ROLE = 'contact_role'
    KIND_CREDENTIAL_REFERENCE = 'credential_reference'
    KIND_RELATIONSHIP_PRESENT = 'relationship_present'
    # Customer 360 record kinds (Phase 116.22, readiness.c360).
    KIND_C360_DOMAINS = 'c360_domains_documented'
    KIND_C360_ISP_ACCOUNTS = 'c360_isp_accounts'
    KIND_C360_RECORDS_VERIFIED = 'c360_records_verified'
    KIND_C360_RECOVERY_PLAN = 'c360_recovery_plan'
    KIND_C360_SECURITY_REVIEWED = 'c360_security_reviewed'
    KIND_C360_SUPPORT_POLICY = 'c360_support_policy'
    KIND_CHOICES = [
        (KIND_DOCUMENT_EXISTS, 'Document exists'),
        (KIND_DOCUMENT_FRESH, 'Document reviewed recently'),
        (KIND_DOCUMENT_OWNER, 'Document has an owner'),
        (KIND_ASSET_FIELDS, 'Asset fields filled in'),
        (KIND_CONTACT_ROLE, 'Contact with a role'),
        (KIND_CREDENTIAL_REFERENCE, 'Credential reference exists'),
        (KIND_RELATIONSHIP_PRESENT, 'Assets linked to docs/contacts'),
        (KIND_C360_DOMAINS, 'Customer 360: domains documented'),
        (KIND_C360_ISP_ACCOUNTS, 'Customer 360: ISP account for every WAN circuit'),
        (KIND_C360_RECORDS_VERIFIED, 'Customer 360: records verified and current'),
        (KIND_C360_RECOVERY_PLAN, 'Customer 360: recovery plan for critical systems'),
        (KIND_C360_SECURITY_REVIEWED, 'Customer 360: security profile reviewed'),
        (KIND_C360_SUPPORT_POLICY, 'Customer 360: support policy present'),
    ]
    DOCUMENT_KINDS = (KIND_DOCUMENT_EXISTS, KIND_DOCUMENT_FRESH, KIND_DOCUMENT_OWNER)
    C360_KINDS = (KIND_C360_DOMAINS, KIND_C360_ISP_ACCOUNTS, KIND_C360_RECORDS_VERIFIED,
                  KIND_C360_RECOVERY_PLAN, KIND_C360_SECURITY_REVIEWED, KIND_C360_SUPPORT_POLICY)

    standard = models.ForeignKey(
        DocumentationStandard, on_delete=models.CASCADE, related_name='requirements')
    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=40, choices=KIND_CHOICES)
    params = models.JSONField(default=dict, blank=True)
    weight = models.PositiveSmallIntegerField(default=1)
    is_critical = models.BooleanField(
        default=False,
        help_text='Critical: when unmet, the standard can open a ticket for the customer.')
    description = models.TextField(
        blank=True, help_text='Why this matters. Shown to whoever has to fix it.')
    order = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'readiness_requirements'
        ordering = ['order', 'id']

    def __str__(self):
        return self.title

    def clean(self):
        from .params import validate_params
        self.params = validate_params(self.kind, self.params or {})


class MissingDocumentationTicket(models.Model):
    """A ticket opened because critical requirements of a standard were
    unmet for a customer (Phase 116.22). One row per ticket; used so the
    scheduled run never opens a second ticket while one is still open."""
    organization = models.ForeignKey(
        'core.Organization', on_delete=models.CASCADE, related_name='readiness_missing_doc_tickets')
    standard = models.ForeignKey(
        DocumentationStandard, on_delete=models.CASCADE, related_name='missing_doc_tickets')
    ticket = models.ForeignKey(
        'psa.Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    requirement_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'readiness_missing_doc_tickets'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'standard', '-created_at'])]

    def __str__(self):
        return f'{self.standard} / {self.organization_id} / ticket {self.ticket_id}'


class StandardExceptionQuerySet(models.QuerySet):
    def active(self, now=None):
        now = now or timezone.now()
        return self.filter(models.Q(expires_at__isnull=True) | models.Q(expires_at__gt=now))


class StandardException(models.Model):
    """An accepted gap: this customer does not need (all or one requirement
    of) this standard, for a stated reason, until `expires_at`."""
    standard = models.ForeignKey(
        DocumentationStandard, on_delete=models.CASCADE, related_name='exceptions')
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='readiness_exceptions')
    requirement = models.ForeignKey(
        StandardRequirement, on_delete=models.CASCADE, null=True, blank=True,
        related_name='exceptions',
        help_text='Blank = the whole standard is excepted for this customer.')
    reason = models.TextField()
    expires_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='readiness_exceptions_created')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = StandardExceptionQuerySet.as_manager()

    class Meta:
        db_table = 'readiness_exceptions'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', 'standard'])]

    def __str__(self):
        target = self.requirement.title if self.requirement_id else 'all requirements'
        return f'{self.organization} / {self.standard}: {target}'

    def clean(self):
        if self.requirement_id and self.requirement.standard_id != self.standard_id:
            raise ValidationError({'requirement': 'That requirement belongs to another standard.'})

    @property
    def is_active(self):
        return self.expires_at is None or self.expires_at > timezone.now()
