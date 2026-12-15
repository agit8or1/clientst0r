"""Threat & Exposure Assessment models (Phase 118). See
docs/threat_exposure/ARCHITECTURE.md for the data model."""
from .config import (ControlDefinition, CriticalOverrideRule, IndustryTemplate, ScoringConfig,  # noqa: F401
                     ThreatExposureSettings)
from .controls import ControlAssessment, Observation, ValueConfirmation  # noqa: F401
from .customer import (Assessment, BusinessProcess, BusinessProfile, CriticalityRating,  # noqa: F401
                       DataClassificationRecord)
from .exposure import ExternalService  # noqa: F401
from .findings import Finding, RiskException  # noqa: F401
from .history import (AssessmentSnapshot, CustomerThreatSettings, ScoreAdjustment, ScoreResult)  # noqa: F401
from .recalc import CategoryApplicabilityDecision, ImpactReassessment, RecalculationRequest  # noqa: F401
from .network import NetworkScopeDetail, WebCategoryPolicy  # noqa: F401  (118.6)
from .remote import ApprovedRemoteTool, RemoteAccessMethod, RemoteToolDetection  # noqa: F401  (118.9)
from .coverage import (EmailSecurityProfile, EndpointFreshnessPolicy, EndpointProtectionState,  # noqa: F401
                       SecureScoreRecord)
from .resilience import BackupSystemRecord, IncidentRecord, IncidentTimelineEvent  # noqa: F401
from .wizard import (AIDraft, Questionnaire, ReusableAnswerSet, WizardComment,  # noqa: F401  (118.15 / 118.26)
                     WizardSectionState)
from .reports import ThreatReport  # noqa: F401  (118.23)
from .planning import RemediationPlan, ScoreEngineData  # noqa: F401  (118.20 / 118.21)
from .adapters import AdapterRun, ObservationConflict  # noqa: F401  (118.24)
from .intel import Advisory, AdvisoryMatch  # noqa: F401,E402  (118.25)
# Phase 119 (119.2): one import line per models module.
from .feeds import IntelFetchRun, IntelSource, NewsItem  # noqa: F401,E402  (119.6 / 119.8)
from .intel import AdvisoryAffected, AdvisoryRevision, Threat, ThreatTriage  # noqa: F401,E402  (119.9 / 119.14)
from .catalog import (Manufacturer, ManufacturerAlias, PatchSupersedence, Product,  # noqa: F401,E402  (119.3)
                      ProductAlias, ProductEdition, ProductIdentifier, UnmatchedProduct)
from .sources import AdapterSetting, CapabilityDeclaration, IntelHostAllowance  # noqa: F401,E402  (119.4)
from .inventory import (AssetIdentity, AssetIdentityLink, InventoryObservation,  # noqa: F401,E402  (119.5)
                        OwnershipReview)
from .connectors import (ConnectorDefinition, ImportRowError, ImportRun, IngestionRequest,  # noqa: F401,E402
                         MappingTemplate, ScannerFinding)
from .campaigns import CampaignTarget, RemediationCampaign  # noqa: F401,E402  (119.18)
from .alerting import IntelAlertChannel, IntelAlertEvent, IntelAlertRule  # noqa: F401,E402  (119.17)
from .watch import BriefingSubscription, ThreatBriefing, Watchlist, WatchlistEntry  # noqa: F401,E402  (119.19)
from .gaps import DocumentationGap, VerificationTask  # noqa: F401,E402  (119.16)
from .alerting import IntelAlertSuppression  # noqa: F401,E402  (119.17 suppression rules)
from .ti_runtime import IntelDataStamp, IntelJobLease  # noqa: F401,E402  (119.29 cache and concurrency)
