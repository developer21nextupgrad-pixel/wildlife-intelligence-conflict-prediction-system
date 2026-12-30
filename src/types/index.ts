export type SpeciesType = 'Asian Elephant' | 'Bengal Tiger' | 'Indian Leopard' | 'Sloth Bear' | 'Wild Boar' | 'Gaur';

export type IncidentSeverity = 'Low' | 'Moderate' | 'High' | 'Critical';

export type IncidentStatus = 'Reported' | 'Verified' | 'Patrol Dispatched' | 'Under Control' | 'Resolved' | 'Closed';

export type IncidentType = 
  | 'Crop Depredation' 
  | 'Human Injury / Attack' 
  | 'Livestock Predation' 
  | 'Property / House Damage' 
  | 'Village Incursion' 
  | 'Infrastructure Breach';

export interface Incident {
  id: string;
  incidentCode: string;
  species: SpeciesType;
  dateTime: string;
  latitude: number;
  longitude: number;
  village: string;
  district: string;
  forestRange: string;
  incidentType: IncidentType;
  severity: IncidentSeverity;
  humanInjury: 'None' | 'Minor' | 'Severe' | 'Fatal';
  humanInjuriesCount: number;
  livestockLossCount: number;
  cropDamageEstimatedAcres: number;
  cropType?: string;
  description: string;
  imageUrl?: string;
  status: IncidentStatus;
  reportedBy: string;
  assignedOfficer?: string;
  actionTaken?: string;
  isDemo?: boolean;
  verificationStatus?: VerificationStatus;
  verifiedBy?: string | null;
  verifiedAt?: string | null;
  rejectionReason?: string | null;
  originalSource?: string;
  importBatchId?: string | null;
  submittedAt?: string | null;
  submittedBy?: string | null;
  gpsValid?: boolean;
  validationIssues?: string[] | null;
  createdAt?: string;
  updatedAt?: string;
}

export interface AnimalSighting {
  id: string;
  sightingCode: string;
  species: SpeciesType;
  timestamp: string;
  latitude: number;
  longitude: number;
  locationName: string;
  district?: string;
  forestRange: string;
  herdSize: number;
  movementDirection: 'North' | 'North-East' | 'East' | 'South-East' | 'South' | 'South-West' | 'West' | 'North-West' | 'Stationary';
  bearingDegrees: number;
  behavior: 'Foraging' | 'Moving towards village' | 'Near waterhole' | 'Aggressive / Agitated' | 'Resting';
  juvenilesPresent: boolean;
  observationDetails: string;
  observerName: string;
  observerRole: string;
  verifiedByForestGuard: boolean;
  photoUrl?: string;
  isDemo?: boolean;
  verificationStatus?: VerificationStatus;
  verifiedBy?: string | null;
  verifiedAt?: string | null;
  rejectionReason?: string | null;
  originalSource?: string;
  observationSource?: string;
  importBatchId?: string | null;
  submittedAt?: string | null;
  submittedBy?: string | null;
  gpsValid?: boolean;
  validationIssues?: string[] | null;
  createdAt?: string;
  updatedAt?: string;
}

export interface RiskZone {
  id: string;
  name: string;
  district: string;
  range: string;
  riskLevel: IncidentSeverity;
  riskScore: number; // 0 - 100
  dominantSpecies: SpeciesType;
  centerCoordinates: [number, number];
  polygonCoordinates: [number, number][];
  activeAlertCount: number;
  primaryRiskFactor: string;
  isDemo?: boolean;
}

export interface VillageRiskProfile {
  id: string;
  name: string;
  district: string;
  forestRange?: string;
  population: number;
  households: number;
  forestDistanceKm: number;
  coordinates: [number, number];
  riskLevel: IncidentSeverity;
  riskScore: number;
  activeSolarFence: boolean;
  fenceStatus: 'Operational' | 'Breached' | 'Maintenance Required';
  assignedRRT: string;
  emergencyContact: string;
  recentIncidents30d: number;
  isDemo?: boolean;
}

export type AlertSeverity = IncidentSeverity | 'Medium';

export type AlertLifecycleStatus =
  | 'New'
  | 'Acknowledged'
  | 'Assigned'
  | 'In Progress'
  | 'Resolved'
  | 'Dismissed';

export type AlertSourceType = 'manual' | 'detection_rule' | 'conflict_prediction' | 'night_watch';

export type AlertNotificationChannel = 'in_app' | 'whatsapp' | 'sms';

export interface AlertRecommendation {
  actionKey: string;
  category: string;
  title: string;
  description: string;
  priority: 'Critical' | 'High' | 'Medium' | 'Low';
  advisoryOnly: boolean;
  autoDispatched: boolean;
  evidenceBasis?: string;
}

export interface AlertAuditLog {
  id: string;
  alertId: string;
  action: string;
  fromStatus?: string | null;
  toStatus?: string | null;
  actorName: string;
  actorRole?: string | null;
  actedByUserId?: string | null;
  note?: string | null;
  metadata?: Record<string, unknown> | null;
  createdAt: string;
}

export interface AlertDeliveryRecord {
  id: string;
  alertId: string;
  officerId?: string | null;
  recipientUserId?: string | null;
  officerName: string;
  channel: string;
  providerName?: string | null;
  routingBasis: string;
  distanceKm?: number | null;
  status: string;
  attemptNumber: number;
  dedupKey?: string | null;
  errorCode?: string | null;
  detail?: string | null;
  readAt?: string | null;
  attemptedAt: string;
  providerMessageId?: string | null;
  providerStatus?: string | null;
  failureCategory?: string | null;
  escalationLevel?: number;
  retryCount?: number;
  maxRetries?: number;
  nextRetryAt?: string | null;
  sentAt?: string | null;
  deliveredAt?: string | null;
  deadLetteredAt?: string | null;
  templateName?: string | null;
  updatedAt?: string | null;
}

export interface NotificationChannelStatus {
  channel: AlertNotificationChannel;
  enabled: boolean;
  configured: boolean;
  status: 'ready' | 'disabled' | 'configuration_required';
  providerName: string;
  detail: string;
}

export interface AlertNotification {
  id: string;
  title: string;
  message: string;
  severity: AlertSeverity;
  species: SpeciesType;
  affectedVillage: string;
  district: string;
  forestRange?: string;
  coordinates: [number, number];
  alertTime: string;
  triggeredAt?: string;
  acknowledged: boolean;
  acknowledgedBy?: string;
  acknowledgedAt?: string;
  assignedOfficer?: string;
  assignedOfficerId?: string;
  assignedAt?: string;
  assignedBy?: string;
  responseStatus: 'Pending Dispatch' | 'RRT En Route' | 'On Scene' | 'Area Cleared' | 'False Alarm';
  lifecycleStatus?: AlertLifecycleStatus;
  sourceType?: AlertSourceType;
  riskZoneId?: string;
  predictionZoneRef?: string;
  riskScore?: number | null;
  isHeuristicScore?: boolean;
  forecastHorizonHours?: number | null;
  predictionTimestamp?: string;
  scoringVersion?: string;
  supportingEvidence?: Record<string, unknown> | null;
  recommendedActions?: AlertRecommendation[];
  dedupKey?: string;
  resolvedAt?: string;
  resolvedBy?: string;
  resolutionNotes?: string;
  updatedBy?: string;
  imageUrl?: string;
  riskReason?: string;
  isDemo?: boolean;
  createdAt?: string;
  updatedAt?: string;
}

export interface AlertDetailBundle {
  alert: AlertNotification;
  allowedTransitions: AlertLifecycleStatus[];
  recommendations: AlertRecommendation[];
  advisoryNotice: string;
  auditLogs: AlertAuditLog[];
  deliveries: AlertDeliveryRecord[];
  channelStatus: NotificationChannelStatus[];
}

export interface AlertGenerateResult {
  horizonHours: number;
  predictionTimestamp?: string | null;
  scoringVersion?: string | null;
  evaluatedZonesCount: number;
  eligibleZonesCount: number;
  generatedCount: number;
  skippedDuplicatesCount: number;
  predictionAvailable: boolean;
  advisoryNotice: string;
  statusMessage: string;
  generatedAlerts: AlertNotification[];
  skippedZoneRefs: string[];
}

export interface AlertSummary {
  total: number;
  activeCount: number;
  criticalCount: number;
  highCount: number;
  mediumCount: number;
  lowCount: number;
  byLifecycleStatus: Record<string, number>;
  bySourceType: Record<string, number>;
  predictionGeneratedCount: number;
  unassignedActiveCount: number;
  unreadInAppNotifications: number;
  channelStatus: NotificationChannelStatus[];
}

export interface InAppNotification {
  deliveryId: string;
  alertId: string;
  alertTitle: string;
  severity: string;
  lifecycleStatus: string;
  species: string;
  affectedVillage: string;
  district: string;
  recipientName: string;
  status: string;
  detail?: string | null;
  readAt?: string | null;
  createdAt: string;
}

export interface AlertNotifyResult {
  alertId: string;
  dispatchedCount: number;
  skippedDuplicatesCount: number;
  failedCount: number;
  unconfiguredCount: number;
  deliveries: AlertDeliveryRecord[];
  channelStatus: NotificationChannelStatus[];
}

export interface PredictionFactor {
  factor: string;
  score: number; // 0-100
  impact: 'High' | 'Medium' | 'Low';
  description: string;
}

export interface PredictionResult {
  species: SpeciesType;
  district: string;
  forecastWindow: 'Next 24 Hours' | 'Next 3 Days' | 'Next 7 Days' | 'Next 14 Days';
  generatedAt: string;
  overallRiskLevel: IncidentSeverity;
  probabilityScore: number; // percentage 0-100
  confidenceRating: number; // percentage 0-100
  contributingFactors: PredictionFactor[];
  priorityVillages: {
    villageName: string;
    riskScore: number;
    predictedPeakWindow: string;
    likelyCorridor: string;
    vulnerabilityReason: string;
  }[];
  recommendedPatrolPriorities: {
    priority: number;
    action: string;
    targetZone: string;
    suggestedUnit: string;
    operationalWindow: string;
  }[];
  isDemoEstimate: true;
}

export interface TelemetryCollar {
  id: string;
  animalId: string;
  animalName: string;
  species: SpeciesType;
  collarBattery: number;
  lastPingTime: string;
  currentLat: number;
  currentLng: number;
  speedKmH: number;
  direction: string;
  status: 'In Forest Core' | 'Approaching Boundary' | 'Geo-fence Breached' | 'Signal Degraded';
  trail: [number, number][];
}

export interface UserStaff {
  id: string;
  name: string;
  badgeNumber: string;
  role: 'Chief Conservator' | 'Divisional Forest Officer (DFO)' | 'Range Forest Officer (RFO)' | 'RRT Lead' | 'Beat Guard' | 'Wildlife Biologist';
  assignedBeat: string;
  contactNumber: string;
  email: string;
  status: 'On Duty' | 'Patrol Active' | 'Standby' | 'On Leave';
  avatarInitials: string;
}

export interface PatrolOperation {
  id: string;
  patrolCode: string;
  teamName: string;
  leadOfficer: string;
  targetArea: string;
  sector: string;
  district?: string;
  priority: 'Critical' | 'High' | 'Medium' | 'Low';
  status: 'In Progress' | 'On Station' | 'Scheduled' | 'Completed' | 'Standby';
  scheduledWindow: string;
  activePersonnel: number;
  equipment: string[];
  riskRationale: string;
  approvedBy: string;
  coordinates: [number, number];
  isDemo?: boolean;
  createdAt?: string;
  updatedAt?: string;
}

export type CameraZoneType = 'crop_field' | 'structure' | 'perimeter_boundary';

export type CameraProtocol = 'rtsp' | 'http_push' | 'file_upload';

export type CameraStatus = 'active' | 'offline' | 'maintenance';

export interface ThermalCamera {
  id: string;
  cameraCode: string;
  name: string;
  villageId?: string | null;
  zoneName: string;
  zoneType: CameraZoneType;
  latitude: number;
  longitude: number;
  protocol: CameraProtocol;
  streamMetadata: Record<string, unknown>;
  status: CameraStatus;
  lastHeartbeatAt?: string | null;
  isDevTest: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface ThermalCameraCreateInput {
  cameraCode: string;
  name: string;
  villageId?: string;
  villageName?: string;
  zoneName: string;
  zoneType: CameraZoneType;
  latitude: number;
  longitude: number;
  protocol: CameraProtocol;
  streamMetadata?: Record<string, unknown>;
  status?: CameraStatus;
  isDevTest: boolean;
}

export interface ThermalCameraCreateResult extends ThermalCamera {
  apiKey: string;
  apiKeyNotice: string;
}

export interface ThermalFrameQcMetrics {
  decode_ok?: boolean;
  width?: number;
  height?: number;
  bit_depth?: number;
  sharpness_laplacian?: number;
  mean_intensity?: number;
  std_intensity?: number;
  min_raw?: number;
  max_raw?: number;
  dynamic_range?: number;
  normalization_method?: string;
  is_blank_or_uniform?: boolean;
  clahe_applied?: boolean;
  gaussian_denoise_kernel?: string;
  processed_width?: number;
  processed_height?: number;
  [key: string]: unknown;
}

export interface ThermalFrameRecord {
  id: string;
  cameraId: string | null;
  cameraCode?: string | null;
  cameraName?: string | null;
  zoneName?: string | null;
  captureMode: 'http_push' | 'rtsp_test_pull' | 'dev_sample_upload' | string;
  sourceFilename?: string | null;
  capturedAt: string;
  frameIndex: number;
  width: number;
  height: number;
  pixelFormat: string;
  qcPassed: boolean;
  qcMetrics: ThermalFrameQcMetrics;
  rejectionReason?: string | null;
  rawObjectKey: string;
  processedObjectKey?: string | null;
  processingStatus: 'ingested' | 'preprocessed' | 'qc_failed' | string;
  isDevTest: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface DevSampleIngestResult {
  mode: 'DEVELOPMENT_TEST_MODE' | string;
  notice: string;
  cameraId: string;
  cameraCode: string;
  storageBackend: string;
  mediaType: 'image' | 'video';
  extractedCount: number;
  acceptedCount: number;
  rejectedCount: number;
  videoSummary?: {
    native_fps?: number;
    target_fps?: number;
    source_frame_count?: number;
    extracted_frame_count?: number;
  } | null;
  frames: ThermalFrameRecord[];
}

export interface RtspTestPullInput {
  cameraId?: string;
  rtspUrl: string;
  maxFrames: number;
  timeoutSeconds: number;
}

export interface RtspTestPullResult {
  reachable: boolean;
  maskedRtspUrl: string;
  framesRetrieved: number;
  acceptedCount: number;
  rejectedCount: number;
  frames: ThermalFrameRecord[];
}

export type AnimalDetectionStatus =
  | 'completed'
  | 'no_animal_detected'
  | 'needs_review'
  | 'failed';

export interface AnimalBoundingBox {
  xmin: number;
  ymin: number;
  width: number;
  height: number;
  pixelXmin: number;
  pixelYmin: number;
  pixelWidth: number;
  pixelHeight: number;
}

export interface AnimalClassificationCandidate {
  speciesLabel: string;
  commonName?: string | null;
  scientificName?: string | null;
  confidence: number;
  taxonomyId?: string | null;
  taxonomicRank?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  regionalBoostApplied?: boolean;
}

export interface ReidCandidate {
  animalIdentityId: string;
  animalCode: string;
  species: string;
  similarityScore: number;
  cropImageUrl?: string | null;
}

export interface CropQualitySummary {
  passed: boolean;
  reason?: string | null;
  width: number;
  height: number;
  blurScore: number;
  qualityScore?: number | null;
  areaRatio?: number | null;
  edgeClipped?: boolean;
  isBlurry?: boolean;
  isLowLight?: boolean;
  isLowResolution?: boolean;
  reasons?: string[];
}

export interface AnimalDetectionItem {
  index: number;
  category: 'animal' | 'human' | 'vehicle';
  detectorConfidence: number;
  bbox: AnimalBoundingBox;
  speciesLabel: string;
  commonName?: string | null;
  scientificName?: string | null;
  taxonomicLevel?: string | null;
  taxonomicRank?: string | null;
  classificationStatus?: string | null;
  classificationConfidence?: number | null;
  taxonomyRaw?: string | null;
  taxonomyId?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  originalPrediction?: string | null;
  originalPredictionConfidence?: number | null;
  uncertaintyReason?: string | null;
  regionalContext?: Record<string, unknown> | null;
  speciesConfidence: number;
  predictionSource?: string | null;
  needsReview: boolean;
  topCandidates: AnimalClassificationCandidate[];
  individualReIdStatus: string;
  reidMatchId?: string | null;
  embeddingId?: string | null;
  animalIdentityId?: string | null;
  animalCode?: string | null;
  reidDecision?: string | null;
  reidReviewStatus?: string | null;
  reidSimilarityScore?: number | null;
  reidReviewReason?: string | null;
  reidTopCandidates?: ReidCandidate[];
  cropObjectKey?: string | null;
  cropImageUrl?: string | null;
  cropQuality?: CropQualitySummary | null;
}

export interface AnimalDetectionModelMetadata {
  detectorModel: string;
  classifierModel: string;
  speciesnetVersion: string;
  geofenceEnabled: boolean;
  countryCode?: string | null;
  admin1Region?: string | null;
  minDetectionConfidence: number;
  minSpeciesConfidence: number;
  thermalImagerySupported: boolean;
  imageryNotice: string;
  reidEnabled?: boolean;
  reidModel?: string | null;
  reidLicense?: string | null;
  reidMatchThreshold?: number | null;
  reidAmbiguousThreshold?: number | null;
}

export interface LinkedAlertSummary {
  id: string;
  title: string;
  severity: string;
  affectedVillage: string;
  assignedOfficer?: string | null;
  responseStatus: string;
  riskReason?: string | null;
}

export interface AnimalDetectionRecord {
  id: string;
  sourceFilename: string;
  contentType: string;
  fileSizeBytes: number;
  width: number;
  height: number;
  imageObjectKey: string;
  imageUrl: string;
  storageBackend: string;
  processingStatus: AnimalDetectionStatus;
  detectionCount: number;
  animalCount: number;
  primarySpecies?: string | null;
  primaryCommonName?: string | null;
  primaryScientificName?: string | null;
  primaryConfidence?: number | null;
  primaryTaxonomicRank?: string | null;
  primaryClassificationStatus?: string | null;
  primaryTaxonomyId?: string | null;
  primaryHierarchy?: Record<string, string | null> | null;
  countryCode?: string | null;
  admin1Region?: string | null;
  cameraId?: string | null;
  villageId?: string | null;
  capturedAt?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  locationName?: string | null;
  idempotencyKey?: string | null;
  generatedSightingId?: string | null;
  sightingIntegrationStatus?: string | null;
  generatedAlertIds?: string[];
  generatedAlerts?: LinkedAlertSummary[];
  detectorModel: string;
  classifierModel: string;
  inferenceDurationMs: number;
  detections: AnimalDetectionItem[];
  modelMetadata: AnimalDetectionModelMetadata;
  errorMessage?: string | null;
  uploadedByUserId?: string | null;
  canDelete?: boolean;
  isDeleted?: boolean;
  deletedAt?: string | null;
  deletedBy?: string | null;
  createdAt: string;
  updatedAt: string;
}

export type DetectionSourceType = 'image' | 'video' | 'cctv';

export interface UnifiedDetectionHistoryItem {
  id: string;
  sourceType: DetectionSourceType;
  observedAt: string;
  species: string;
  confidence?: number | null;
  locationName?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  cameraName?: string | null;
  videoFilename?: string | null;
  trackId?: number | null;
  videoTimestampSeconds?: number | null;
  detectionId?: string | null;
  videoJobId?: string | null;
  videoEventId?: string | null;
  cctvCameraId?: string | null;
  cctvEventId?: string | null;
  reidMatchId?: string | null;
  reidDecision?: string | null;
  reviewStatus?: string | null;
  similarityScore?: number | null;
  cropImageUrl?: string | null;
  sourceMediaUrl?: string | null;
  thumbnailUrl?: string | null;
}

export interface AnimalIdentitySummary {
  id: string;
  animalCode: string;
  species: string;
  scientificName?: string | null;
  speciesFamily?: string | null;
  taxonomicRank?: string | null;
  taxonomyId?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  speciesPrefix: string;
  status: string;
  verificationStatus: string;
  mergedIntoIdentityId?: string | null;
  primaryCropUrl?: string | null;
  firstSeenAt: string;
  lastSeenAt: string;
  totalSightings: number;
  referenceImageCount: number;
  detectionSources: DetectionSourceType[];
  sourceCounts: Record<string, number>;
  totalDetectionEvents: number;
  lastLocation?: string | null;
  notes?: string | null;
  canDelete?: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface AnimalEmbeddingImage {
  id: string;
  sourceType: DetectionSourceType;
  detectionId?: string | null;
  videoJobId?: string | null;
  videoEventId?: string | null;
  cctvCameraId?: string | null;
  cctvEventId?: string | null;
  trackId?: number | null;
  observedAt?: string | null;
  locationName?: string | null;
  detectionItemIndex: number;
  animalIdentityId?: string | null;
  cropImageUrl: string;
  sourceImageUrl?: string | null;
  species: string;
  modelName: string;
  modelVersion: string;
  embeddingDim: number;
  cropWidth: number;
  cropHeight: number;
  blurScore: number;
  qualityPassed: boolean;
  isReference: boolean;
  createdAt: string;
}

export interface IdentityReviewLog {
  id: string;
  matchId?: string | null;
  animalIdentityId?: string | null;
  previousAnimalId?: string | null;
  action: string;
  reviewedBy: string;
  reviewedAt: string;
  reason?: string | null;
}

export interface ReidMatchRecord {
  id: string;
  sourceType: DetectionSourceType;
  detectionId?: string | null;
  videoJobId?: string | null;
  videoEventId?: string | null;
  cctvCameraId?: string | null;
  cctvEventId?: string | null;
  trackId?: number | null;
  observedAt?: string | null;
  locationName?: string | null;
  embeddingId: string;
  detectionItemIndex: number;
  species: string;
  matchedAnimalId?: string | null;
  matchedAnimalCode?: string | null;
  suggestedAnimalId?: string | null;
  suggestedAnimalCode?: string | null;
  similarityScore?: number | null;
  decision: string;
  reviewStatus: string;
  reviewReason?: string | null;
  topCandidates: ReidCandidate[];
  cropImageUrl: string;
  sourceImageUrl?: string | null;
  modelVersion: string;
  thresholdsSnapshot: Record<string, unknown>;
  canDelete?: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface AnimalIdentityDetail extends AnimalIdentitySummary {
  images: AnimalEmbeddingImage[];
  matches: ReidMatchRecord[];
  reviewLogs: IdentityReviewLog[];
  detectionHistory: UnifiedDetectionHistoryItem[];
  mergedFromCodes: string[];
}

export interface AnimalMergeResult {
  sourceAnimalId: string;
  sourceAnimalCode: string;
  targetAnimalId: string;
  targetAnimalCode: string;
  reassignedCounts: Record<string, number>;
  mergedAt: string;
}

export interface AnimalHistoryDeleteResult {
  status: 'deleted';
  animalId: string;
  animalCode: string;
  historyItemId: string;
  preservedIdentity: boolean;
  identityRemoved?: boolean;
  remainingHistoryCount: number;
  updatedReferenceImageCount: number;
  updatedTotalSightings: number;
  storageObjectsCleaned: number;
  storageObjectsPreserved: number;
  storageCleanupFailed: number;
  deletedAt: string;
  deletedBy: string;
}

export interface AnimalHistoryClearResult {
  status: 'cleared';
  animalId: string;
  animalCode: string;
  clearedCount: number;
  skippedUnauthorizedCount: number;
  preservedIdentity: boolean;
  identityRemoved?: boolean;
  remainingHistoryCount: number;
  updatedReferenceImageCount: number;
  updatedTotalSightings: number;
  storageObjectsCleaned: number;
  storageObjectsPreserved: number;
  storageCleanupFailed: number;
  deletedAt: string;
  deletedBy: string;
}

export interface ReidMatchDeleteResult {
  status: 'deleted' | 'already_deleted';
  id: string;
  sourceType: DetectionSourceType | string;
  species: string;
  deletedSourceDetection: boolean;
  recordsDeleted: number;
  reidRecordsDeleted: number;
  affectedIdentityIds: string[];
  removedIdentityIds: string[];
  preservedIdentity: boolean;
  identityRemoved: boolean;
  storageObjectsCleaned: number;
  storageObjectsPreserved: number;
  storageCleanupFailed: number;
  storagePreservedReason: string | null;
  deletedAt: string;
  deletedBy: string;
}

export interface AnimalIdentityDeleteResult {
  status: 'deleted' | 'already_deleted';
  id: string;
  animalCode: string;
  species: string;
  recordsDeleted: number;
  sourceDetectionsDeleted: number;
  reidRecordsDeleted: number;
  storageObjectsCleaned: number;
  storageObjectsPreserved: number;
  storageCleanupFailed: number;
  storagePreservedReason: string | null;
  deletedAt: string;
  deletedBy: string;
}

export interface AlertRuleRecord {
  id: string;
  name: string;
  speciesFilter?: string | null;
  riskLevel: IncidentSeverity;
  villageId?: string | null;
  zoneName?: string | null;
  minRepeatCount: number;
  timeWindowMinutes: number;
  minSpeciesConfidence: number;
  enabled: boolean;
  autoNotifyOfficer: boolean;
  autoDispatchIotBoundary: boolean;
  description?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface AlertRuleCreateInput {
  name: string;
  speciesFilter?: string;
  riskLevel: IncidentSeverity;
  villageId?: string;
  zoneName?: string;
  minRepeatCount: number;
  timeWindowMinutes: number;
  minSpeciesConfidence: number;
  enabled: boolean;
  autoNotifyOfficer: boolean;
  autoDispatchIotBoundary: boolean;
  description?: string;
}

export interface ForestOfficerRecord {
  id: string;
  name: string;
  badgeNumber: string;
  role: string;
  forestRange: string;
  district: string;
  latitude?: number | null;
  longitude?: number | null;
  whatsappOptIn: boolean;
  smsOptIn: boolean;
  contactChannel: string;
  dutyStatus: string;
  onDuty: boolean;
  notificationEnabled: boolean;
  isActive?: boolean;
  hasWhatsappPhone?: boolean;
  whatsappPhoneMasked?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface AlertDeliveryAttemptRecord {
  id: string;
  alertId: string;
  officerId?: string | null;
  officerName: string;
  channel: string;
  routingBasis: string;
  distanceKm?: number | null;
  status: string;
  attemptNumber: number;
  detail?: string | null;
  attemptedAt: string;
}

export interface IotEventRecord {
  id: string;
  alertId?: string | null;
  cameraId?: string | null;
  deviceCode: string;
  animalIdentityId?: string | null;
  species: string;
  confidence: number;
  riskLevel: string;
  eventType: string;
  isDevTest: boolean;
  payloadJson: Record<string, unknown>;
  deliveryStatus: string;
  retryCount: number;
  acknowledgedAt?: string | null;
  acknowledgedBy?: string | null;
  ackNote?: string | null;
  createdAt: string;
  updatedAt: string;
}

export type VideoDetectionJobStatus =
  | 'queued'
  | 'processing'
  | 'cancel_requested'
  | 'cancelled'
  | 'completed'
  | 'failed';

export interface VideoSpeciesSummary {
  speciesLabel: string;
  commonName?: string | null;
  scientificName?: string | null;
  taxonomicRank?: string | null;
  classificationStatus?: string | null;
  taxonomyId?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  uniqueCount: number;
  totalAppearances: number;
  avgConfidence: number;
  maxConfidence: number;
  firstSeenSeconds: number;
  lastSeenSeconds: number;
  trackIds: number[];
}

export interface VideoTrackSummary {
  trackId: number;
  category: 'animal' | 'human' | 'vehicle';
  speciesLabel: string;
  commonName?: string | null;
  scientificName?: string | null;
  taxonomicRank?: string | null;
  classificationStatus?: string | null;
  taxonomyId?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  originalPrediction?: string | null;
  uncertaintyReason?: string | null;
  detectorConfidence?: number | null;
  classificationConfidence?: number | null;
  firstSeenSeconds: number;
  lastSeenSeconds: number;
  durationSeconds: number;
  frameCount: number;
  avgConfidence: number;
  maxConfidence: number;
  needsReview: boolean;
  bestFrameIndex: number;
  bestTimestampSeconds: number;
  animalIdentityId?: string | null;
  animalCode?: string | null;
  reidMatchId?: string | null;
  embeddingId?: string | null;
  reidDecision?: string | null;
  reidReviewStatus?: string | null;
  reidSimilarityScore?: number | null;
  cropImageUrl?: string | null;
}

export interface VideoDetectionEvent {
  id: string;
  jobId: string;
  trackId: number;
  frameIndex: number;
  timestampSeconds: number;
  category: 'animal' | 'human' | 'vehicle';
  speciesLabel: string;
  commonName?: string | null;
  scientificName?: string | null;
  detectorConfidence: number;
  speciesConfidence: number;
  classificationConfidence?: number | null;
  taxonomicRank?: string | null;
  classificationStatus?: string | null;
  taxonomyId?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  originalPrediction?: string | null;
  uncertaintyReason?: string | null;
  needsReview: boolean;
  bbox: AnimalBoundingBox;
  isTrackFirstSeen: boolean;
  animalIdentityId?: string | null;
  animalCode?: string | null;
  reidMatchId?: string | null;
  embeddingId?: string | null;
  reidDecision?: string | null;
  reidSimilarityScore?: number | null;
}

export interface VideoDetectionStatus {
  id: string;
  status: VideoDetectionJobStatus;
  progressPercent: number;
  currentStage: string;
  framesProcessed: number;
  sampledFramesCount: number;
  uniqueTracksCount: number;
  uniqueAnimalsCount: number;
  totalDetectionEvents: number;
  processingDurationMs: number;
  processedVideoReady: boolean;
  processedVideoUrl?: string | null;
  errorMessage?: string | null;
  startedAt?: string | null;
  completedAt?: string | null;
  cancellationRequestedAt?: string | null;
  cancelledAt?: string | null;
  cancellationReason?: string | null;
  lastHeartbeatAt?: string | null;
  lastProgressAt?: string | null;
  workerId?: string | null;
  executionAttempt: number;
  canCancel: boolean;
  canRetry: boolean;
  updatedAt: string;
}

export interface VideoJobCancelResult {
  id: string;
  status: VideoDetectionJobStatus;
  currentStage: string;
  progressPercent: number;
  cancellationRequestedAt?: string | null;
  cancelledAt?: string | null;
  cancellationReason?: string | null;
  executionAttempt: number;
  workerTerminationPending: boolean;
  message: string;
}

export interface VideoDetectionJob {
  id: string;
  sourceFilename: string;
  contentType: string;
  fileSizeBytes: number;
  storageBackend: string;

  sourceVideoUrl: string;
  processedVideoReady: boolean;
  processedVideoUrl?: string | null;
  processedContentType?: string | null;
  processedFileSizeBytes?: number | null;
  thumbnailUrl?: string | null;

  durationSeconds: number;
  sourceFps: number;
  width: number;
  height: number;
  totalFrames: number;

  sampleFps: number;
  sampledFramesCount: number;
  framesProcessed: number;
  status: VideoDetectionJobStatus;
  progressPercent: number;
  currentStage: string;
  errorMessage?: string | null;
  startedAt?: string | null;
  completedAt?: string | null;
  cancellationRequestedAt?: string | null;
  cancelledAt?: string | null;
  cancellationReason?: string | null;
  lastHeartbeatAt?: string | null;
  lastProgressAt?: string | null;
  workerId?: string | null;
  executionAttempt: number;
  processingDurationMs: number;

  totalDetectionEvents: number;
  uniqueTracksCount: number;
  uniqueAnimalsCount: number;
  primarySpecies?: string | null;
  primaryConfidence?: number | null;
  primaryTaxonomicRank?: string | null;
  primaryClassificationStatus?: string | null;
  primaryTaxonomyId?: string | null;
  primaryHierarchy?: Record<string, string | null> | null;
  speciesSummary: VideoSpeciesSummary[];
  tracksSummary: VideoTrackSummary[];
  events: VideoDetectionEvent[];

  detectorModel: string;
  classifierModel: string;
  trackerName: string;

  countryCode?: string | null;
  admin1Region?: string | null;
  cameraId?: string | null;
  villageId?: string | null;
  capturedAt?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  locationName?: string | null;
  idempotencyKey?: string | null;

  uploadedByUserId?: string | null;
  canCancel: boolean;
  canRetry: boolean;
  canDelete: boolean;
  isDeleted: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface VideoDetectionJobListResult {
  items: VideoDetectionJob[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export interface VideoDetectionEventListResult {
  jobId: string;
  items: VideoDetectionEvent[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export type CctvConnectionStatus = 'offline' | 'connecting' | 'online' | 'reconnecting' | 'error';
export type CctvWorkerStatus = 'stopped' | 'starting' | 'running' | 'reconnecting' | 'error';

export interface CctvCameraRecord {
  id: string;
  cameraCode: string;
  name: string;
  locationName: string;
  forestRange: string;
  district: string;
  villageId?: string | null;
  latitude: number;
  longitude: number;

  streamProtocol: string;
  maskedStreamHint: string;
  hasCredentials: boolean;

  enabled: boolean;
  monitoringDesired: boolean;
  connectionStatus: CctvConnectionStatus;
  workerStatus: CctvWorkerStatus;
  workerAlive: boolean;

  confidenceThreshold: number;
  frameIntervalSeconds: number;
  inputWidth: number;
  detectionCooldownSeconds: number;
  reconnectIntervalSeconds: number;
  countryCode?: string | null;

  lastConnectedAt?: string | null;
  lastHeartbeatAt?: string | null;
  lastDetectionAt?: string | null;
  lastDetectedSpecies?: string | null;
  totalDetectionsCount: number;
  activeTracksCount: number;
  framesProcessed: number;
  framesDropped: number;
  reconnectAttempts: number;
  lastError?: string | null;

  previewUrl: string;
  streamUrl: string;
  createdAt: string;
  updatedAt: string;
}

export interface CctvCameraCreateInput {
  cameraCode: string;
  name: string;
  locationName: string;
  forestRange: string;
  district: string;
  villageId?: string | null;
  latitude: number;
  longitude: number;
  rtspUrl: string;
  streamUsername?: string;
  streamPassword?: string;
  enabled: boolean;
  confidenceThreshold: number;
  frameIntervalSeconds: number;
  inputWidth: number;
  detectionCooldownSeconds: number;
  reconnectIntervalSeconds: number;
  countryCode?: string;
}

export interface CctvCameraUpdateInput {
  name?: string;
  locationName?: string;
  forestRange?: string;
  district?: string;
  villageId?: string | null;
  latitude?: number;
  longitude?: number;
  rtspUrl?: string;
  streamUsername?: string;
  streamPassword?: string;
  clearCredentials?: boolean;
  enabled?: boolean;
  confidenceThreshold?: number;
  frameIntervalSeconds?: number;
  inputWidth?: number;
  detectionCooldownSeconds?: number;
  reconnectIntervalSeconds?: number;
  countryCode?: string;
}

export interface CctvCameraListResult {
  items: CctvCameraRecord[];
  total: number;
  activeWorkers: number;
  maxActiveCameras: number;
  workerMode: string;
}

export interface CctvDetectionEventRecord {
  id: string;
  cctvCameraId: string;
  cameraCode?: string | null;
  cameraName?: string | null;
  trackId: number;
  category: string;
  speciesLabel: string;
  commonName?: string | null;
  scientificName?: string | null;
  detectorConfidence: number;
  speciesConfidence: number;
  classificationConfidence?: number | null;
  taxonomicRank?: string | null;
  classificationStatus?: string | null;
  taxonomyId?: string | null;
  taxonomicHierarchy?: Record<string, string | null> | null;
  originalPrediction?: string | null;
  uncertaintyReason?: string | null;
  needsReview: boolean;
  bbox: Record<string, number>;
  detectedAt: string;
  latitude: number;
  longitude: number;
  locationName: string;
  forestRange: string;
  villageId?: string | null;
  snapshotUrl?: string | null;
  cropImageUrl?: string | null;
  generatedSightingId?: string | null;
  generatedAlertIds: string[];
  alertTriggered: boolean;
  animalIdentityId?: string | null;
  animalCode?: string | null;
  reidMatchId?: string | null;
  embeddingId?: string | null;
  reidDecision?: string | null;
  reidSimilarityScore?: number | null;
  createdAt: string;
}

export interface TaxonReferenceItem {
  taxonomyId: string;
  scientificName: string;
  commonName: string;
  taxonomicRank: string;
  hierarchy: Record<string, string | null>;
  speciesFamily?: string | null;
  aliases: string[];
}

export interface CctvDetectionEventListResult {
  items: CctvDetectionEventRecord[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export interface CctvConnectionTestResult {
  cameraId: string;
  reachable: boolean;
  latencyMs: number;
  width?: number | null;
  height?: number | null;
  message: string;
}

export interface CctvWorkerHealth {
  workerMode: string;
  activeWorkers: number;
  maxActiveCameras: number;
  workers: Array<{
    cameraId: string;
    cameraCode: string;
    alive: boolean;
    workerStatus: string;
    connectionStatus: string;
    framesRead: number;
    framesProcessed: number;
    framesDropped: number;
    eventsRecorded: number;
    reconnectAttempts: number;
    activeTracksCount: number;
    lastFrameAt?: string | null;
    lastConnectedAt?: string | null;
    lastDetectionAt?: string | null;
    lastDetectedSpecies?: string | null;
    lastError?: string | null;
  }>;
}

// =============================================================================
// Individual Animal Movement Intelligence & Explainable Conflict Prediction
// =============================================================================

export type ObservationConfidenceCategory = 'confirmed' | 'provisional' | 'rejected';

export interface MovementObservation {
  observationId: string;
  animalId?: string | null;
  animalCode?: string | null;
  species?: string | null;
  sourceType: 'image' | 'video' | 'cctv' | 'field' | string;
  confidenceCategory: ObservationConfidenceCategory;
  reviewStatus?: string | null;
  observedAt: string;
  latitude?: number | null;
  longitude?: number | null;
  hasValidCoordinates: boolean;
  locationName?: string | null;
  confidenceScore?: number | null;
  similarityScore?: number | null;
  reidDecision?: string | null;
  reidMatchId?: string | null;
  cameraName?: string | null;
  videoFilename?: string | null;
  trackId?: number | null;
  cropImageUrl?: string | null;
  sourceMediaUrl?: string | null;
  sourceRecordId?: string | null;
}

export interface MovementTrajectorySegment {
  fromObservationId: string;
  toObservationId: string;
  fromObservedAt: string;
  toObservedAt: string;
  fromLat: number;
  fromLng: number;
  toLat: number;
  toLng: number;
  distanceKm: number;
  elapsedHours: number;
  apparentDisplacementKmh?: number | null;
  label: string;
  flags: string[];
}

export interface MovementHmmSummary {
  evaluated: boolean;
  advisoryOnly: boolean;
  affectsIdentityVerification: boolean;
  minTransitionsRequired: number;
  validTransitionsAvailable: number;
  dominantState?: string | null;
  states: Array<{
    fromObservationId: string;
    toObservationId: string;
    state: string;
    distanceKm: number;
    elapsedHours: number;
  }>;
  note: string;
}

export interface IndividualAnimalMovement {
  animalId: string;
  animalCode: string;
  species: string;
  scientificName?: string | null;
  verificationStatus: string;
  status: string;
  profileImageUrl?: string | null;
  firstSeenAt?: string | null;
  lastSeenAt?: string | null;
  confirmedObservationsCount: number;
  confirmedMappedCount: number;
  provisionalObservationsCount: number;
  provisionalMappedCount: number;
  rejectedOrUncertainExcludedCount: number;
  invalidCoordinatesExcludedCount: number;
  deduplicatedEventsCount: number;
  sourceCounts: Record<string, number>;
  sources: string[];
  routeLabel: string;
  insufficientObservations: boolean;
  totalInferredDisplacementKm: number;
  lastConfirmedObservation?: MovementObservation | null;
  lastProvisionalObservation?: MovementObservation | null;
  confirmedPoints: MovementObservation[];
  provisionalPoints: MovementObservation[];
  trajectorySegments: MovementTrajectorySegment[];
  flaggedAnomalies: Array<Record<string, unknown>>;
  movementStateEstimate: MovementHmmSummary;
  spatialExtent?: {
    minLat: number;
    maxLat: number;
    minLng: number;
    maxLng: number;
    centerLat: number;
    centerLng: number;
  } | null;
  timeline: {
    items: MovementObservation[];
    total: number;
    page: number;
    pageSize: number;
    totalPages: number;
  };
}

export interface MovementObservationsPage {
  items: MovementObservation[];
  total: number;
  confirmedTotal: number;
  provisionalTotal: number;
  deduplicatedCount: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export type ForecastHorizonHours = 24 | 48 | 72;
export type ConflictRiskCategory = 'Low' | 'Medium' | 'High' | 'Critical';

export interface ConflictContributingFactor {
  factorKey: string;
  label: string;
  weight: number;
  contributionPoints: number;
  rawValue: string;
  explanation: string;
}

export interface ConflictSupportingEvidence {
  historicalIncidentsCount: number;
  severeIncidentsCount: number;
  confirmedSightingsCount: number;
  provisionalSightingsCount: number;
  nearbyVillagesCount: number;
  nearestVillageName?: string | null;
  nearestVillageDistanceKm?: number | null;
  kdeIntensity?: number | null;
  recentIncidentCodes: string[];
  recentAnimalCodes: string[];
}

export interface PredictedConflictRiskZone {
  zoneId: string;
  zoneName: string;
  zoneSource: 'registered_risk_zone' | 'spatial_grid_estimate';
  areaPrecisionNote: string;
  district?: string | null;
  forestRange?: string | null;
  dominantSpecies?: string | null;
  speciesBreakdown: Record<string, number>;
  horizonHours: ForecastHorizonHours;
  riskScore: number;
  riskCategory: ConflictRiskCategory;
  isHeuristicScore: boolean;
  calibratedProbability?: number | null;
  provisionalOnlyCapped: boolean;
  centerLat: number;
  centerLng: number;
  polygonCoordinates: [number, number][];
  contributingFactors: ConflictContributingFactor[];
  supportingEvidence: ConflictSupportingEvidence;
  dataFreshness?: string | null;
  predictionTimestamp: string;
  scoringVersion: string;
}

export interface ForecastOverlayPoint {
  id: string;
  layer: 'historical_incident' | 'confirmed_sighting' | 'provisional_sighting';
  species: string;
  latitude: number;
  longitude: number;
  timestamp: string;
  label: string;
  severityOrStatus?: string | null;
  locationName?: string | null;
}

export interface ConflictForecast {
  horizonHours: ForecastHorizonHours;
  predictionTimestamp: string;
  scoringVersion: string;
  isHeuristicScore: boolean;
  calibratedProbabilityAvailable: boolean;
  calibrationNote: string;
  weatherDataAvailable: boolean;
  weatherNote: string;
  dataFreshness?: string | null;
  emptyStateReason?: string | null;
  summary: {
    totalZones: number;
    criticalZones: number;
    highZones: number;
    mediumZones: number;
    lowZones: number;
    totalIncidentsEvaluated: number;
    totalConfirmedSightingsEvaluated: number;
    totalProvisionalSightingsEvaluated: number;
    deduplicatedSignalsCount: number;
  };
  riskZones: PredictedConflictRiskZone[];
  overlays: ForecastOverlayPoint[];
  dataReadiness?: ForecastDataReadinessInfo | null;
}

export interface PredictedRiskZoneDetail {
  zone: PredictedConflictRiskZone;
  nearbyIncidents: Array<Record<string, unknown>>;
  nearbyConfirmedSightings: Array<Record<string, unknown>>;
  nearbyProvisionalSightings: Array<Record<string, unknown>>;
  nearbyVillages: Array<Record<string, unknown>>;
  horizonComparison: Array<{
    horizonHours: ForecastHorizonHours;
    riskScore: number;
    riskCategory: ConflictRiskCategory;
  }>;
  weatherDataAvailable: boolean;
  weatherNote: string;
}

export interface PatrolRecommendationAuditEntry {
  id: string;
  status: 'acknowledged' | 'dismissed';
  reason?: string | null;
  notes?: string | null;
  actedBy: string;
  actedAt: string;
}

export interface PatrolRecommendation {
  recommendationKey: string;
  zoneId: string;
  zoneName: string;
  district?: string | null;
  forestRange?: string | null;
  horizonHours: ForecastHorizonHours;
  priority: ConflictRiskCategory;
  riskScore: number;
  riskCategory: ConflictRiskCategory;
  dominantSpecies?: string | null;
  centerLat: number;
  centerLng: number;
  recommendedWindow: string;
  rationale: string;
  supportingEvidence: ConflictSupportingEvidence;
  advisoryNotice: string;
  status: 'pending' | 'acknowledged' | 'dismissed';
  actedBy?: string | null;
  actedAt?: string | null;
  actionReason?: string | null;
  actionNotes?: string | null;
  actionHistory: PatrolRecommendationAuditEntry[];
}

export interface PatrolRecommendationsPage {
  horizonHours: ForecastHorizonHours;
  predictionTimestamp: string;
  scoringVersion: string;
  advisoryNotice: string;
  items: PatrolRecommendation[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
}

export interface PatrolRecommendationActionResult {
  id: string;
  recommendationKey: string;
  zoneId: string;
  zoneName: string;
  horizonHours: ForecastHorizonHours;
  status: 'acknowledged' | 'dismissed';
  reason?: string | null;
  notes?: string | null;
  actedBy: string;
  actedAt: string;
  patrolTableModified: boolean;
  incidentTableModified: boolean;
}

// =============================================================================
// Phase 4: Data Readiness, Bulk Ingestion & Verification Workflow
// =============================================================================

export type VerificationStatus = 'PENDING' | 'VERIFIED' | 'REJECTED';

export type ReadinessStatus =
  | 'INSUFFICIENT DATA'
  | 'DATA COLLECTION IN PROGRESS'
  | 'DATA VALIDATION REQUIRED'
  | 'READY FOR ANALYSIS';

export type ImportDatasetType = 'incidents' | 'sightings';
export type ImportFileFormat = 'csv' | 'xlsx' | 'manual_bulk';
export type ImportBatchStatus = 'preview' | 'committed' | 'rolled_back' | 'failed';
export type ImportRowStatus =
  | 'valid'
  | 'warning'
  | 'invalid'
  | 'duplicate'
  | 'imported'
  | 'rolled_back';

export type ForecastDataMode = 'production' | 'demo';

export interface DataQualityFactor {
  key: string;
  label: string;
  score: number;
  weight: number;
  weightedPoints: number;
  detail: string;
}

export interface ReadinessRequirementCheck {
  key: string;
  label: string;
  met: boolean;
  currentValue: string;
  requiredValue: string;
  explanation: string;
}

export interface DataSourceCoverageItem {
  sourceName: string;
  recordType: 'incidents' | 'sightings';
  totalRecords: number;
  verifiedRecords: number;
  pendingRecords: number;
  rejectedRecords: number;
  latestTimestamp?: string | null;
}

export interface SyntheticIsolationSummary {
  demoIncidentsCount: number;
  demoSightingsCount: number;
  demoAlertsCount: number;
  demoMixedInProduction: boolean;
  isolationPolicy: string;
}

export interface DataReadinessSummary {
  readinessStatus: ReadinessStatus;
  isReadyForProductionAnalysis: boolean;
  statusExplanation: string;
  blockingReasons: string[];
  dataQualityScore: number;
  dataQualityMethodology: string;
  qualityFactors: DataQualityFactor[];
  requirements: ReadinessRequirementCheck[];
  totalIncidents: number;
  verifiedIncidents: number;
  pendingIncidents: number;
  rejectedIncidents: number;
  totalSightings: number;
  verifiedSightings: number;
  pendingSightings: number;
  rejectedSightings: number;
  validGpsObservations: number;
  invalidGpsObservations: number;
  gpsAnomalyFlaggedCount: number;
  divisionsCovered: string[];
  speciesCovered: string[];
  sourceCoverage: DataSourceCoverageItem[];
  latestDataUpdate?: string | null;
  evaluatedAt: string;
  syntheticIsolation: SyntheticIsolationSummary;
}

export interface ForecastDataReadinessInfo {
  dataMode: ForecastDataMode;
  isSyntheticDemo: boolean;
  readinessStatus: ReadinessStatus;
  isReadyForProductionAnalysis: boolean;
  dataQualityScore: number;
  verifiedIncidentsCount: number;
  verifiedSightingsCount: number;
  pendingUnverifiedCount: number;
  demoRecordsExcludedCount: number;
  highCriticalAlertsSuppressed: boolean;
  warningBanner?: string | null;
  blockingReasons: string[];
}

export interface ImportRowPreview {
  id: string;
  rowNumber: number;
  rowStatus: ImportRowStatus;
  gpsValid: boolean;
  gpsFlags: string[];
  errors: string[];
  warnings: string[];
  rawPayload: Record<string, unknown>;
  normalizedPayload?: Record<string, unknown> | null;
  duplicateOfRecordId?: string | null;
  createdRecordId?: string | null;
}

export interface ImportBatchSummary {
  id: string;
  batchCode: string;
  datasetType: ImportDatasetType;
  originalSource: string;
  originalFilename: string;
  fileFormat: ImportFileFormat;
  fileSizeBytes: number;
  fileSha256: string;
  status: ImportBatchStatus;
  totalRows: number;
  validRows: number;
  warningRows: number;
  invalidRows: number;
  duplicateRows: number;
  importedRows: number;
  invalidGpsRows: number;
  validationSummary: Record<string, unknown>;
  submittedBy: string;
  committedAt?: string | null;
  committedBy?: string | null;
  rolledBackAt?: string | null;
  rolledBackBy?: string | null;
  rollbackReason?: string | null;
  notes?: string | null;
  isDemo: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface ImportPreviewResult {
  batch: ImportBatchSummary;
  duplicateBatchDetected: boolean;
  duplicateBatchCode?: string | null;
  canCommit: boolean;
  commitNotice: string;
  rows: ImportRowPreview[];
  rowsTruncated: boolean;
}

export interface ImportCommitResult {
  batch: ImportBatchSummary;
  importedCount: number;
  skippedInvalidCount: number;
  skippedDuplicateCount: number;
  verificationStatusAssigned: 'PENDING';
  createdRecordIds: string[];
  message: string;
}

export interface ImportRollbackResult {
  batch: ImportBatchSummary;
  removedPendingCount: number;
  retainedVerifiedCount: number;
  message: string;
}

export interface VerificationQueueItem {
  recordType: 'incident' | 'sighting';
  recordId: string;
  recordCode: string;
  species: string;
  eventTimestamp: string;
  locationLabel: string;
  district: string;
  forestRange: string;
  latitude: number;
  longitude: number;
  gpsValid: boolean;
  verificationStatus: VerificationStatus;
  originalSource: string;
  importBatchId?: string | null;
  submittedBy?: string | null;
  submittedAt?: string | null;
  verifiedBy?: string | null;
  verifiedAt?: string | null;
  rejectionReason?: string | null;
  validationIssues: string[];
  rawRecord?: Record<string, unknown> | null;
  summaryText: string;
  isDemo: boolean;
}

export interface VerificationDecisionResult {
  recordType: 'incident' | 'sighting';
  recordId: string;
  recordCode: string;
  previousStatus: VerificationStatus;
  newStatus: VerificationStatus;
  verifiedBy: string;
  verifiedAt: string;
  rejectionReason?: string | null;
  auditLogId: string;
}

export interface VerificationAuditLogItem {
  id: string;
  recordType: string;
  recordId: string;
  recordCode?: string | null;
  action: string;
  previousStatus?: string | null;
  newStatus?: string | null;
  actorName: string;
  actorRole?: string | null;
  reason?: string | null;
  metadata?: Record<string, unknown> | null;
  createdAt: string;
}

// ---------------------------------------------------------------------------
// Night Watch & Smart Emergency Alert System (Part 1 + Part 2)
// ---------------------------------------------------------------------------

export interface NightWatchStatus {
  active: boolean;
  mode: 'automatic' | 'force_on' | 'force_off';
  reason: string;
  evaluatedAt: string;
  localTime: string;
  timezone: string;
  activeScheduleId?: string | null;
  activeScheduleName?: string | null;
  windowStartTime?: string | null;
  windowEndTime?: string | null;
  whatsappReady: boolean;
  whatsappStatus: 'ready' | 'disabled' | 'configuration_required';
  whatsappDetail: string;
  unacknowledgedAlerts: number;
  escalatedAlerts: number;
  failedDeliveries: number;
}

export interface NightWatchSchedule {
  id: string;
  name: string;
  forestRange?: string | null;
  division?: string | null;
  startTime: string;
  endTime: string;
  timezone: string;
  daysOfWeek: number[];
  isEnabled: boolean;
  overrideMode: 'automatic' | 'force_on' | 'force_off';
  overrideReason?: string | null;
  overrideUntil?: string | null;
  updatedBy?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface NightWatchZoneConfig {
  id: string;
  riskZoneId: string;
  zoneName?: string | null;
  forestRange?: string | null;
  district?: string | null;
  isMonitored: boolean;
  sensitivityLevel: 'low' | 'medium' | 'high' | 'critical';
  restrictedHoursOnly: boolean;
  dangerSpeciesList: string[];
  minConfidence: number;
  cooldownMinutes: number;
  priorityMultiplier: number;
  notes?: string | null;
  updatedBy?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface NightWatchEventSummary {
  id: string;
  sourceType: string;
  species: string;
  confidence: number;
  eventTimestamp: string;
  ingestedAt: string;
  latitude?: number | null;
  longitude?: number | null;
  forestRange?: string | null;
  riskZoneId?: string | null;
  zoneName?: string | null;
  processingStatus: string;
  decisionReason: string;
  riskScore: number;
  severity?: string | null;
  alertId?: string | null;
  isHeuristicScore: boolean;
  scoringVersion: string;
  scoringBreakdown?: Record<string, unknown> | null;
  evidenceRef?: string | null;
  evidenceJson?: Record<string, unknown> | null;
}

export interface NightWatchDashboard {
  status: NightWatchStatus;
  activeSchedulesCount: number;
  monitoredZonesCount: number;
  activeNightAlertsCount: number;
  criticalNightAlertsCount: number;
  unacknowledgedNightAlertsCount: number;
  escalatedNightAlertsCount: number;
  failedDeliveriesCount: number;
  sentWhatsappCount: number;
  last24hEventsCount: number;
  whatsappProvider: NotificationChannelStatus;
  recentAlerts: AlertNotification[];
  recentEvents: NightWatchEventSummary[];
}

export interface NightWatchEscalationPolicy {
  id: string;
  name: string;
  forestRange?: string | null;
  riskZoneId?: string | null;
  minSeverity: 'Low' | 'Medium' | 'High' | 'Critical';
  ackTimeoutMinutes: number;
  maxEscalationLevels: number;
  primaryOfficerId?: string | null;
  backupOfficerId?: string | null;
  supervisorOfficerId?: string | null;
  channels: string[];
  criticalImmediateSupervisor: boolean;
  isEnabled: boolean;
  notes?: string | null;
  updatedBy?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface NightWatchEscalationEvent {
  id: string;
  alertId: string;
  policyId?: string | null;
  fromLevel: number;
  toLevel: number;
  fromOfficerId?: string | null;
  fromOfficerName?: string | null;
  toOfficerId?: string | null;
  toOfficerName?: string | null;
  triggerType: 'timeout' | 'manual' | 'critical_immediate' | 'fallback_skip_inactive';
  reason: string;
  triggeredBy?: string | null;
  deliveryAttemptId?: string | null;
  idempotencyKey?: string | null;
  createdAt: string;
}

export interface NightWatchNotificationStatus {
  whatsapp: NotificationChannelStatus;
  inApp: NotificationChannelStatus;
  sms: NotificationChannelStatus;
  autoDispatchEnabled: boolean;
  sweeperEnabled: boolean;
  sweeperIntervalSeconds: number;
  pendingRetries: number;
  failedDeliveries: number;
  sentWhatsappCount: number;
  deliveredWhatsappCount: number;
  readWhatsappCount: number;
  webhookVerificationConfigured: boolean;
  webhookSignatureEnforced: boolean;
  templateName: string;
  apiVersion: string;
}

export interface NightWatchRetrySweepResult {
  processedCount: number;
  sentCount: number;
  rescheduledCount: number;
  deadLetteredCount: number;
  cancelledCount: number;
  skippedCount: number;
}

export interface NightWatchEscalationSweepResult {
  evaluatedAlerts: number;
  escalatedCount: number;
  skippedCount: number;
  events: NightWatchEscalationEvent[];
}

export * from './officeSecurity';





