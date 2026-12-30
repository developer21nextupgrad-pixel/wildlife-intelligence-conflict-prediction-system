from app.core.database import Base
from app.models.alert import Alert, AlertAuditLog
from app.models.animal_detection import AnimalDetection
from app.models.animal_intelligence import (
    AlertDeliveryAttempt,
    AlertRule,
    AnimalCodeSequence,
    AnimalEmbedding,
    AnimalIdentity,
    ForestOfficer,
    IdentityReviewLog,
    IotEventRecord,
    ReidMatch,
)
from app.models.camera import Camera
from app.models.cctv import CctvCamera, CctvDetectionEvent
from app.models.conflict_prediction import PatrolRecommendationAction
from app.models.data_readiness import (
    DataImportBatch,
    DataImportRow,
    DataVerificationAuditLog,
)
from app.models.hotspot import HotspotAnalysisRun, HotspotZone
from app.models.incident import Incident
from app.models.night_watch import (
    NightWatchEscalationEvent,
    NightWatchEscalationPolicy,
    NightWatchEventRecord,
    NightWatchSchedule,
    NightWatchScheduleAuditLog,
    NightWatchZoneConfig,
    WhatsAppWebhookEvent,
)
from app.models.office_security import (
    ObjectMonitoringConfiguration,
    OfficeSecurityCamera,
    OfficeSecuritySchedule,
    OfficeSecuritySetting,
    SecurityAlert,
    SecurityEvent,
    SecurityEvidence,
    SecurityZone,
)
from app.models.patrol import Patrol
from app.models.risk_zone import RiskZone
from app.models.sighting import Sighting
from app.models.telemetry import TelemetryRecord
from app.models.thermal_frame import ThermalFrame
from app.models.user import PasswordResetToken, UserAccount
from app.models.video_detection import VideoDetectionEvent, VideoDetectionJob
from app.models.village import Village

__all__ = [
    "Base",
    "Incident",
    "Sighting",
    "Village",
    "RiskZone",
    "Alert",
    "AlertAuditLog",
    "Patrol",
    "PatrolRecommendationAction",
    "HotspotAnalysisRun",
    "HotspotZone",
    "DataImportBatch",
    "DataImportRow",
    "DataVerificationAuditLog",
    "TelemetryRecord",
    "Camera",
    "CctvCamera",
    "CctvDetectionEvent",
    "ThermalFrame",
    "AnimalDetection",
    "VideoDetectionJob",
    "VideoDetectionEvent",
    "AnimalCodeSequence",
    "AnimalIdentity",
    "AnimalEmbedding",
    "ReidMatch",
    "IdentityReviewLog",
    "AlertRule",
    "ForestOfficer",
    "AlertDeliveryAttempt",
    "IotEventRecord",
    "UserAccount",
    "PasswordResetToken",
    "NightWatchSchedule",
    "NightWatchScheduleAuditLog",
    "NightWatchZoneConfig",
    "NightWatchEventRecord",
    "NightWatchEscalationPolicy",
    "NightWatchEscalationEvent",
    "WhatsAppWebhookEvent",
    "OfficeSecurityCamera",
    "OfficeSecuritySchedule",
    "SecurityZone",
    "ObjectMonitoringConfiguration",
    "SecurityEvent",
    "SecurityAlert",
    "SecurityEvidence",
    "OfficeSecuritySetting",
]


