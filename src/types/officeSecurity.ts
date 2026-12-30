export type OfficeSecuritySubTab =
  | 'overview'
  | 'live-cameras'
  | 'cameras'
  | 'zones'
  | 'schedule'
  | 'object-monitoring'
  | 'events'
  | 'evidence'
  | 'settings';

export type OfficeSecuritySeverity = 'Low' | 'Medium' | 'High' | 'Critical';

export type OfficeSecurityEventType =
  | 'unauthorized_person_detected'
  | 'restricted_zone_entry'
  | 'loitering_detected'
  | 'possible_laptop_removal'
  | 'camera_disconnected'
  | 'camera_restored'
  | 'suspicious_activity';

export type OfficeSecurityEventStatus = 'open' | 'acknowledged' | 'resolved' | 'false_positive';
export type OfficeSecurityReviewAction = 'acknowledge' | 'resolve' | 'false_positive' | 'reopen';
export type OfficeSecurityZoneType =
  | 'entrance'
  | 'workstation'
  | 'server_room'
  | 'storage'
  | 'exit'
  | 'restricted'
  | 'other';
export type OfficeSecurityOverrideMode = 'auto' | 'armed' | 'disarmed' | 'maintenance';
export type OfficeSecurityAlertChannel = 'in_app' | 'email' | 'whatsapp';

export interface OfficeSecurityCapability {
  status: string;
  availableInCodebase: boolean;
  model: string;
  notes: string;
}

export interface OfficeSecurityModeStatus {
  effectiveMode: string;
  monitoringActive: boolean;
  isRestrictedHours: boolean;
  isOfficeOpen: boolean;
  isHoliday: boolean;
  isWorkingDay: boolean;
  overrideSource?: string | null;
  timezoneName: string;
  localTimestampIso: string;
  reason: string;
}

export interface OfficeSecurityModuleStatus {
  module: string;
  disclaimer: string;
  scheduleConfigured: boolean;
  mode: OfficeSecurityModeStatus;
  capabilities: Record<string, OfficeSecurityCapability>;
}

export interface OfficeSecurityEventSummary {
  id: string;
  cameraId?: string | null;
  zoneId?: string | null;
  objectConfigId?: string | null;
  eventType: OfficeSecurityEventType;
  severity: OfficeSecuritySeverity;
  confidence?: number | null;
  eventTimestamp: string;
  trackId?: number | null;
  entryTime?: string | null;
  durationSeconds?: number | null;
  summary: string;
  metadata?: Record<string, any>;
  snapshotObjectKey?: string | null;
  videoClipObjectKey?: string | null;
  status: OfficeSecurityEventStatus;
  assignedReviewerUserId?: string | null;
  assignedReviewerName?: string | null;
  reviewNotes?: string | null;
  acknowledgedAt?: string | null;
  resolvedAt?: string | null;
  updatedByName?: string | null;
  createdAt?: string;
  updatedAt?: string;
}

export interface OfficeSecurityAlertItem {
  id: string;
  eventId: string;
  channel: OfficeSecurityAlertChannel;
  recipientMasked: string;
  deliveryStatus: string;
  retryCount: number;
  maxRetries: number;
  nextRetryAt?: string | null;
  sentAt?: string | null;
  providerMessageId?: string | null;
  errorCode?: string | null;
  errorDetail?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface OfficeSecurityEvidenceItem {
  id: string;
  eventId?: string | null;
  cameraId?: string | null;
  evidenceType: 'snapshot' | 'baseline' | 'video_clip';
  contentType: string;
  sizeBytes: number;
  durationSeconds?: number | null;
  sha256Checksum?: string | null;
  retentionExpiresAt?: string | null;
  capturedAt: string;
  downloadCount: number;
  lastDownloadedBy?: string | null;
  lastDownloadedAt?: string | null;
}

export interface OfficeSecurityEventDetail extends OfficeSecurityEventSummary {
  alerts: OfficeSecurityAlertItem[];
  evidence: OfficeSecurityEvidenceItem[];
}

export interface OfficeSecurityCameraActivity {
  cameraId: string;
  cameraCode: string;
  name: string;
  officeLocation: string;
  connectionStatus: string;
  eventCount: number;
  lastDetectionAt?: string | null;
}

export interface OfficeSecurityScheduleSummary {
  id?: string | null;
  name: string;
  openingTime: string;
  closingTime: string;
  restrictedStartTime: string;
  restrictedEndTime: string;
  timezoneName: string;
  manualOverrideMode: string;
  enabled: boolean;
  configured: boolean;
}

export interface OfficeSecurityDashboard {
  totalCameras: number;
  onlineCameras: number;
  offlineCameras: number;
  activeWorkers: number;
  activeIncidents: number;
  todayEvents: number;
  highRiskEvents: number;
  alertDeliverySummary: Record<string, number>;
  cameraActivity: OfficeSecurityCameraActivity[];
  recentEvents: OfficeSecurityEventSummary[];
  mode: OfficeSecurityModeStatus;
  scheduleSummary?: OfficeSecurityScheduleSummary | null;
  capabilities: Record<string, OfficeSecurityCapability>;
}

export interface OfficeSecurityCamera {
  id: string;
  cameraCode: string;
  name: string;
  officeLocation: string;
  building?: string | null;
  floorLabel?: string | null;
  areaLabel?: string | null;
  linkedCctvCameraId?: string | null;
  duplicateStreamWarning: boolean;
  workerRunning: boolean;
  streamProtocol: string;
  maskedStreamHint: string;
  hasCredentials: boolean;
  hasPreview: boolean;
  enabled: boolean;
  monitoringDesired: boolean;
  connectionStatus: string;
  workerStatus: string;
  confidenceThreshold: number;
  frameIntervalSeconds: number;
  inputWidth: number;
  detectionCooldownSeconds: number;
  reconnectIntervalSeconds: number;
  lastConnectedAt?: string | null;
  lastHeartbeatAt?: string | null;
  lastDetectionAt?: string | null;
  lastError?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface OfficeSecurityCameraInput {
  cameraCode: string;
  name: string;
  officeLocation: string;
  building?: string | null;
  floorLabel?: string | null;
  areaLabel?: string | null;
  streamUrl?: string;
  username?: string | null;
  password?: string | null;
  clearCredentials?: boolean;
  enabled?: boolean;
  confidenceThreshold?: number;
  frameIntervalSeconds?: number;
  inputWidth?: number;
  detectionCooldownSeconds?: number;
  reconnectIntervalSeconds?: number;
}

export interface AvailableCctvCamera {
  id: string;
  cameraCode: string;
  name: string;
  zoneName?: string | null;
  maskedStreamHint: string;
  streamProtocol: string;
  connectionStatus: string;
  nightWatchWorkerRunning: boolean;
  alreadyLinkedOfficeCameraId?: string | null;
  duplicateStreamWarning: boolean;
}

export interface OfficeSecurityConnectionTestResult {
  reachable: boolean;
  latencyMs: number;
  width?: number | null;
  height?: number | null;
  message: string;
}

export interface OfficeSecurityMonitoringActionResult {
  cameraId: string;
  action: 'start' | 'stop';
  workerRunning: boolean;
  duplicateStreamWarning: boolean;
  connectionStatus: string;
  workerStatus: string;
  message: string;
}

export interface OfficeSecurityWorkerHealthItem {
  camera_id: string;
  camera_code: string;
  alive: boolean;
  worker_status: string;
  connection_status: string;
  frames_read: number;
  frames_processed: number;
  frames_dropped: number;
  events_recorded: number;
  reconnect_attempts: number;
  active_person_tracks: number;
  last_frame_at?: string | null;
  last_detection_at?: string | null;
  last_error?: string | null;
}

export interface OfficeSecurityWorkerHealth {
  activeWorkers: number;
  maxActiveCameras: number;
  workers: OfficeSecurityWorkerHealthItem[];
}

export interface OfficeSecurityTempException {
  start_iso: string;
  end_iso: string;
  mode: 'armed' | 'disarmed' | 'maintenance';
  label: string;
}

export interface OfficeSecuritySchedule {
  id: string;
  name: string;
  officeLocation?: string | null;
  openingTime: string;
  closingTime: string;
  restrictedStartTime: string;
  restrictedEndTime: string;
  timezoneName: string;
  workingDays: number[];
  holidays: string[];
  temporaryExceptions: OfficeSecurityTempException[];
  manualOverrideMode: OfficeSecurityOverrideMode;
  manualOverrideUntil?: string | null;
  enabled: boolean;
  isDefault: boolean;
  notes?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface OfficeSecurityScheduleInput {
  name: string;
  officeLocation?: string | null;
  openingTime: string;
  closingTime: string;
  restrictedStartTime: string;
  restrictedEndTime: string;
  timezoneName: string;
  workingDays: number[];
  holidays: string[];
  temporaryExceptions: OfficeSecurityTempException[];
  enabled: boolean;
  isDefault: boolean;
  notes?: string | null;
}

export interface OfficeSecurityZone {
  id: string;
  cameraId: string;
  name: string;
  zoneType: OfficeSecurityZoneType;
  polygon: Array<[number, number]>;
  severity: OfficeSecuritySeverity;
  loiteringThresholdSeconds: number;
  detectEntry: boolean;
  detectExit: boolean;
  restrictedHoursOnly: boolean;
  alertRules: Record<string, any>;
  enabled: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface OfficeSecurityZoneInput {
  cameraId: string;
  name: string;
  zoneType: OfficeSecurityZoneType;
  polygon: Array<[number, number]>;
  severity: OfficeSecuritySeverity;
  loiteringThresholdSeconds: number;
  detectEntry: boolean;
  detectExit: boolean;
  restrictedHoursOnly: boolean;
  enabled: boolean;
}

export interface ObjectDetectorCatalogItem {
  backend: string;
  classVerified: boolean;
  available: boolean;
  description: string;
}

export interface OfficeSecurityObjectConfig {
  id: string;
  cameraId: string;
  zoneId: string;
  label: string;
  objectType: string;
  expectedCount: number;
  detectorBackend: string;
  baselineSnapshotKey?: string | null;
  baselineCapturedAt?: string | null;
  baselinePresentThreshold: number;
  minBrightness: number;
  minBlurScore: number;
  confirmationFrames: number;
  confirmationSeconds: number;
  currentStatus: string;
  lastObservedCount?: number | null;
  lastEvaluatedAt?: string | null;
  lastTransitionReason?: string | null;
  enabled: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface OfficeSecurityObjectConfigInput {
  cameraId: string;
  zoneId: string;
  label: string;
  objectType: string;
  expectedCount: number;
  detectorBackend: string;
  baselinePresentThreshold: number;
  minBrightness: number;
  minBlurScore: number;
  confirmationFrames: number;
  confirmationSeconds: number;
  enabled: boolean;
}

export interface CaptureBaselineResult {
  configId: string;
  captured: boolean;
  baselineSnapshotKey?: string | null;
  baselineCapturedAt?: string | null;
  extractor: string;
  classVerified: boolean;
  brightness?: number | null;
  blurScore?: number | null;
  message: string;
}

export interface OfficeNotificationChannelStatus {
  channel: string;
  enabled: boolean;
  configured: boolean;
  status: string;
  detail: string;
}

export interface OfficeSecuritySettings {
  retentionDays: number;
  enabledChannels: OfficeSecurityAlertChannel[];
  emailRecipients: string[];
  defaultPersonConfidence: number;
  defaultLoiteringSeconds: number;
  defaultCooldownSeconds: number;
  objectDetectorBackend: string;
  updatedAt?: string | null;
}

export interface EvidenceRetentionCleanupResult {
  deletedRecords: number;
  deletedBlobs: number;
  storageErrors: number;
}

export interface AlertRetrySweepResult {
  processed: number;
  sent: number;
  failed: number;
  skipped: number;
}
