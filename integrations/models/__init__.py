"""Integrations models - PSA connections and synced data

The models live in submodules by area (roadmap 153.71); every name importable from integrations.models before the
split is re-exported here, so `from integrations.models import X`, string references ('integrations.RMMDevice') and
migrations keep working. Parts follow the old module's order, so app label, table names, model registration order and
the migration state are unchanged.
"""
# Every name below was importable from integrations.models before the split and stays importable.
# ruff: noqa: F401
import uuid
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from core.models import Organization, BaseModel
from core.utils import OrganizationManager
from core.customer_deletion import finalized_financial_records
from vault.secret_fields import EncryptedTextField, SealedTextField, hash_token
from core.deletion import CASCADE_CHECKED
from ..portal_links import portal_url_field

from .connections import (
    OWNER_HELP, ConnectionOwnership, PSAConnection, ExternalObjectMap, PSACompany, PSAContact, PSATicket,
)
from .rmm import (
    RMMConnection, RMMDevice, RMMAlert, RMMSoftware, RMMDeviceSnapshot,
)
from .network import (
    UnifiConnection, OmadaConnection, GrandstreamConnection,
)
from .microsoft365 import (
    M365Connection, M365DocsGrant, M365AllowedLocation, LinkedCloudDocument, M365EditSession,
)
from .m365_tenant import (
    M365TenantSnapshot, M365TenantUser, M365TenantGroup, M365GroupMembership, M365TenantChange,
    M365AdminProposal, M365AdminStep,
)
from .commerce import (
    DistributorConnection, DistributorWebhookEvent, AccountingConnection, AccountingAuditLog,
    AccountingCustomerLink, AccountingItemMapping, InvoicePushAttempt, AccountingSyncJob,
    AccountingWebhookEvent, PaymentConnection, WarrantyConnection, TaxConnection,
)
from .sync_health import (
    ValidationRun, AppendOnlyError, _AppendOnlyQuerySet,
    IntegrationSyncHealth, NetworkAssetLink, Rem0teIdentity, Rem0teReplayGuard, IntegrationStripPreference,
    IntegrationRetry,
)
