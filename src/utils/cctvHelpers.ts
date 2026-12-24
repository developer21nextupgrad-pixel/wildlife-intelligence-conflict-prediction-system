import {
  CctvCameraRecord,
  CctvConnectionStatus,
  CctvDetectionEventRecord,
} from '../types';
import { resolveVideoApiMediaUrl } from './videoDetectionHelpers';

export interface ApiCctvCameraDto {
  id: string;
  camera_code: string;
  name: string;
  location_name: string;
  forest_range: string;
  district: string;
  village_id?: string | null;
  latitude: number;
  longitude: number;
  stream_protocol: string;
  masked_stream_hint: string;
  has_credentials: boolean;
  enabled: boolean;
  monitoring_desired: boolean;
  connection_status: CctvConnectionStatus;
  worker_status: CctvCameraRecord['workerStatus'];
  worker_alive: boolean;
  confidence_threshold: number;
  frame_interval_seconds: number;
  input_width: number;
  detection_cooldown_seconds: number;
  reconnect_interval_seconds: number;
  country_code?: string | null;
  last_connected_at?: string | null;
  last_heartbeat_at?: string | null;
  last_detection_at?: string | null;
  last_detected_species?: string | null;
  total_detections_count: number;
  active_tracks_count: number;
  frames_processed: number;
  frames_dropped: number;
  reconnect_attempts: number;
  last_error?: string | null;
  preview_url: string;
  stream_url: string;
  created_at: string;
  updated_at: string;
}

export interface ApiCctvDetectionEventDto {
  id: string;
  cctv_camera_id: string;
  camera_code?: string | null;
  camera_name?: string | null;
  track_id: number;
  category: string;
  species_label: string;
  common_name?: string | null;
  scientific_name?: string | null;
  detector_confidence: number;
  species_confidence: number;
  classification_confidence?: number | null;
  taxonomic_rank?: string | null;
  classification_status?: string | null;
  taxonomy_id?: string | null;
  taxonomic_hierarchy?: Record<string, string | null> | null;
  original_prediction?: string | null;
  uncertainty_reason?: string | null;
  needs_review?: boolean;
  bbox?: Record<string, number>;
  detected_at: string;
  latitude: number;
  longitude: number;
  location_name: string;
  forest_range: string;
  village_id?: string | null;
  snapshot_url?: string | null;
  crop_image_url?: string | null;
  generated_sighting_id?: string | null;
  generated_alert_ids?: string[];
  alert_triggered?: boolean;
  animal_identity_id?: string | null;
  animal_code?: string | null;
  reid_match_id?: string | null;
  embedding_id?: string | null;
  reid_decision?: string | null;
  reid_similarity_score?: number | null;
  created_at: string;
}

export interface CctvCameraFormValues {
  cameraCode: string;
  name: string;
  locationName: string;
  forestRange: string;
  district: string;
  villageId: string;
  latitude: string;
  longitude: string;
  rtspUrl: string;
  streamUsername: string;
  streamPassword: string;
  enabled: boolean;
  confidenceThreshold: string;
  frameIntervalSeconds: string;
  inputWidth: string;
  detectionCooldownSeconds: string;
  reconnectIntervalSeconds: string;
  countryCode: string;
}

export function validateCctvCameraForm(
  values: CctvCameraFormValues,
  options: { isEdit: boolean }
): { valid: boolean; error?: string } {
  const code = values.cameraCode.trim();
  if (!options.isEdit) {
    if (code.length < 2 || code.length > 64 || !/^[A-Za-z0-9_\-.]+$/.test(code)) {
      return {
        valid: false,
        error: 'Camera ID must be 2–64 characters using only letters, numbers, hyphens, dots, or underscores.',
      };
    }
  }
  if (values.name.trim().length < 2) {
    return { valid: false, error: 'Camera name must be at least 2 characters.' };
  }
  if (values.locationName.trim().length < 2) {
    return { valid: false, error: 'Camera location is required.' };
  }
  if (values.forestRange.trim().length < 2) {
    return { valid: false, error: 'Forest range is required.' };
  }

  const lat = Number(values.latitude.trim());
  const lng = Number(values.longitude.trim());
  if (!Number.isFinite(lat) || lat < -90 || lat > 90) {
    return { valid: false, error: 'Latitude must be a valid number between -90 and 90.' };
  }
  if (!Number.isFinite(lng) || lng < -180 || lng > 180) {
    return { valid: false, error: 'Longitude must be a valid number between -180 and 180.' };
  }

  const rtsp = values.rtspUrl.trim();
  if (!options.isEdit || rtsp.length > 0) {
    if (!/^rtsps?:\/\/[^\s]+$/i.test(rtsp)) {
      return {
        valid: false,
        error: 'Stream URL must start with rtsp:// or rtsps:// and contain no spaces.',
      };
    }
  }

  const conf = Number(values.confidenceThreshold);
  if (!Number.isFinite(conf) || conf < 0.05 || conf > 0.99) {
    return { valid: false, error: 'Confidence threshold must be between 0.05 and 0.99.' };
  }
  const interval = Number(values.frameIntervalSeconds);
  if (!Number.isFinite(interval) || interval < 0.25 || interval > 30) {
    return { valid: false, error: 'Frame processing interval must be between 0.25 and 30 seconds.' };
  }
  const width = Number(values.inputWidth);
  if (!Number.isFinite(width) || width < 240 || width > 1920) {
    return { valid: false, error: 'Input resolution width must be between 240 and 1920 px.' };
  }
  const cooldown = Number(values.detectionCooldownSeconds);
  if (!Number.isFinite(cooldown) || cooldown < 5 || cooldown > 3600) {
    return { valid: false, error: 'Detection cooldown must be between 5 and 3600 seconds.' };
  }
  const reconnect = Number(values.reconnectIntervalSeconds);
  if (!Number.isFinite(reconnect) || reconnect < 2 || reconnect > 120) {
    return { valid: false, error: 'Reconnection interval must be between 2 and 120 seconds.' };
  }

  return { valid: true };
}

export function getCctvConnectionBadge(status: CctvConnectionStatus | string): {
  label: string;
  classes: string;
  dotClass: string;
} {
  switch ((status || '').toLowerCase()) {
    case 'online':
      return {
        label: 'Online',
        classes: 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70',
        dotClass: 'bg-emerald-400 animate-pulse',
      };
    case 'connecting':
      return {
        label: 'Connecting',
        classes: 'bg-sky-950/80 text-sky-300 border-sky-700/70',
        dotClass: 'bg-sky-400 animate-pulse',
      };
    case 'reconnecting':
      return {
        label: 'Reconnecting',
        classes: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
        dotClass: 'bg-amber-400 animate-pulse',
      };
    case 'error':
      return {
        label: 'Stream Error',
        classes: 'bg-red-950/80 text-red-300 border-red-700/70',
        dotClass: 'bg-red-400',
      };
    case 'offline':
    default:
      return {
        label: 'Offline',
        classes: 'bg-slate-900 text-slate-400 border-slate-700',
        dotClass: 'bg-slate-500',
      };
  }
}

export function mapCctvCameraFromApi(
  dto: ApiCctvCameraDto,
  apiBaseUrl: string
): CctvCameraRecord {
  const base = apiBaseUrl.replace(/\/+$/, '');
  return {
    id: dto.id,
    cameraCode: dto.camera_code,
    name: dto.name,
    locationName: dto.location_name,
    forestRange: dto.forest_range,
    district: dto.district,
    villageId: dto.village_id ?? null,
    latitude: Number(dto.latitude),
    longitude: Number(dto.longitude),
    streamProtocol: dto.stream_protocol,
    maskedStreamHint: dto.masked_stream_hint,
    hasCredentials: Boolean(dto.has_credentials),
    enabled: Boolean(dto.enabled),
    monitoringDesired: Boolean(dto.monitoring_desired),
    connectionStatus: dto.connection_status,
    workerStatus: dto.worker_status,
    workerAlive: Boolean(dto.worker_alive),
    confidenceThreshold: Number(dto.confidence_threshold),
    frameIntervalSeconds: Number(dto.frame_interval_seconds),
    inputWidth: Number(dto.input_width),
    detectionCooldownSeconds: Number(dto.detection_cooldown_seconds),
    reconnectIntervalSeconds: Number(dto.reconnect_interval_seconds),
    countryCode: dto.country_code ?? null,
    lastConnectedAt: dto.last_connected_at ?? null,
    lastHeartbeatAt: dto.last_heartbeat_at ?? null,
    lastDetectionAt: dto.last_detection_at ?? null,
    lastDetectedSpecies: dto.last_detected_species ?? null,
    totalDetectionsCount: Number(dto.total_detections_count ?? 0),
    activeTracksCount: Number(dto.active_tracks_count ?? 0),
    framesProcessed: Number(dto.frames_processed ?? 0),
    framesDropped: Number(dto.frames_dropped ?? 0),
    reconnectAttempts: Number(dto.reconnect_attempts ?? 0),
    lastError: dto.last_error ?? null,
    previewUrl:
      resolveVideoApiMediaUrl(dto.preview_url, base) ||
      `${base}/cctv/cameras/${dto.id}/preview.jpg`,
    streamUrl:
      resolveVideoApiMediaUrl(dto.stream_url, base) ||
      `${base}/cctv/cameras/${dto.id}/stream`,
    createdAt: dto.created_at,
    updatedAt: dto.updated_at,
  };
}

export function mapCctvEventFromApi(
  dto: ApiCctvDetectionEventDto,
  apiBaseUrl: string
): CctvDetectionEventRecord {
  return {
    id: dto.id,
    cctvCameraId: dto.cctv_camera_id,
    cameraCode: dto.camera_code ?? null,
    cameraName: dto.camera_name ?? null,
    trackId: Number(dto.track_id),
    category: dto.category || 'animal',
    speciesLabel: dto.species_label,
    commonName: dto.common_name ?? null,
    scientificName: dto.scientific_name ?? null,
    detectorConfidence: Number(dto.detector_confidence),
    speciesConfidence: Number(dto.species_confidence),
    classificationConfidence:
      dto.classification_confidence !== undefined ? dto.classification_confidence : undefined,
    taxonomicRank: dto.taxonomic_rank ?? null,
    classificationStatus: dto.classification_status ?? null,
    taxonomyId: dto.taxonomy_id ?? null,
    taxonomicHierarchy: dto.taxonomic_hierarchy ?? null,
    originalPrediction: dto.original_prediction ?? null,
    uncertaintyReason: dto.uncertainty_reason ?? null,
    needsReview: Boolean(dto.needs_review),
    bbox: dto.bbox || {},
    detectedAt: dto.detected_at,
    latitude: Number(dto.latitude),
    longitude: Number(dto.longitude),
    locationName: dto.location_name,
    forestRange: dto.forest_range,
    villageId: dto.village_id ?? null,
    snapshotUrl: resolveVideoApiMediaUrl(dto.snapshot_url, apiBaseUrl),
    cropImageUrl: resolveVideoApiMediaUrl(dto.crop_image_url, apiBaseUrl),
    generatedSightingId: dto.generated_sighting_id ?? null,
    generatedAlertIds: Array.isArray(dto.generated_alert_ids) ? dto.generated_alert_ids : [],
    alertTriggered: Boolean(dto.alert_triggered),
    animalIdentityId: dto.animal_identity_id ?? null,
    animalCode: dto.animal_code ?? null,
    reidMatchId: dto.reid_match_id ?? null,
    embeddingId: dto.embedding_id ?? null,
    reidDecision: dto.reid_decision ?? null,
    reidSimilarityScore:
      dto.reid_similarity_score !== undefined && dto.reid_similarity_score !== null
        ? Number(dto.reid_similarity_score)
        : null,
    createdAt: dto.created_at,
  };
}
