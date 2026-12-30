"""Core models - Organization and Tags

The models live in submodules by area (roadmap 153.71), in the order the old module defined them; every name
importable from core.models before the split is re-exported here, so `from core.models import X`, string references
('core.Organization') and migrations keep working. App label, table names, model registration order and the
migration state are unchanged.
"""
# Every name below was importable from core.models before the split and stays importable.
# ruff: noqa: F401
import re
import uuid
from django.db import models
from vault.secret_fields import EncryptedTextField, EncryptedJSONField, SealedTextField
from core.backgrounds import (
    DEFAULT_COLOR as DEFAULT_BACKGROUND_COLOR,
    DEFAULT_STARTING_PRESET as DEFAULT_BACKGROUND_STARTING_PRESET,
    PRESET_CHOICES as BACKGROUND_PRESET_CHOICES,
)
from django.utils.text import slugify
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey

from .organization import (
    Organization, BetaTesterRequest, ConsultRequest, SupportRating,
)
from .base import (
    _HEX_COLOUR, badge_colours_for, badge_style_for, Tag, BaseModel, Relation, Favorite, SecureNote,
)
from .settings import (
    SystemSetting,
)
from .scheduling import (
    ScheduledTask,
)
from .cluster import (
    SchedulerLease, SharedCacheEntry, ClusterHost, UpgradeCoordination,
)
from .security import (
    SnykScan, FirewallSettings, FirewallIPRule, FirewallCountryRule, FirewallLog, SecureNoteAccessLog,
    SecurityCheckException,
)
from .webhooks import (
    Webhook, WebhookOutbox, WebhookDelivery, DeliveryOutbox,
)
from .package_scans import (
    SystemPackageScan, PythonPackageScan, SystemWarningNotification,
)
from .user_state import (
    RecentClient, RecentDevice, PageFavorite, RecentPage, SavedView, DashboardRoleDefault,
    DashboardRoleMapping, ReadinessResult, OffhostBackupConfig, OffhostBackupRun, TrainingStepProgress,
    OfflineDevice, CustomMenuLink,
)
