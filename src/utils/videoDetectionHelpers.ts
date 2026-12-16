import {
  VideoDetectionEvent,
  VideoDetectionJob,
  VideoDetectionJobStatus,
  VideoDetectionStatus,
  VideoSpeciesSummary,
  VideoTrackSummary,
} from '../types';

export const ALLOWED_VIDEO_EXTENSIONS = ['.mp4', '.mov', '.avi'] as const;
export const ALLOWED_VIDEO_MIME_TYPES = [
  'video/mp4',
  'video/quicktime',
  'video/x-msvideo',
  'video/avi',
  'video/msvideo',
] as const;

export const MAX_VIDEO_UPLOAD_BYTES = 100 * 1024 * 1024; // 100 MB default cap matching backend

export interface ApiVideoSpeciesSummaryDto {
  species_label: string;
  common_name?: string | null;
  scientific_name?: string | null;
  taxonomic_rank?: string | null;
  classification_status?: string | null;
  taxonomy_id?: string | null;
  taxonomic_hierarchy?: Record<string, string | null> | null;
  unique_count: number;
  total_appearances: number;
  avg_confidence: number;
  max_confidence: number;
  first_seen_seconds: number;
  last_seen_seconds: number;
  track_ids?: number[];
}

export interface ApiVideoTrackSummaryDto {
  track_id: number;
  category?: 'animal' | 'human' | 'vehicle';
  species_label: string;
  common_name?: string | null;
  scientific_name?: string | null;
  taxonomic_rank?: string | null;
  classification_status?: string | null;
  taxonomy_id?: string | null;
  taxonomic_hierarchy?: Record<string, string | null> | null;
  original_prediction?: string | null;
  uncertainty_reason?: string | null;
  detector_confidence?: number | null;
  classification_confidence?: number | null;
  first_seen_seconds: number;
  last_seen_seconds: number;
  duration_seconds: number;
  frame_count: number;
  avg_confidence: number;
  max_confidence: number;
  needs_review?: boolean;
  best_frame_index: number;
  best_timestamp_seconds: number;
  animal_identity_id?: string | null;
  animal_code?: string | null;
  reid_match_id?: string | null;
  embedding_id?: string | null;
  reid_decision?: string | null;
  reid_review_status?: string | null;
  reid_similarity_score?: number | null;
  crop_image_url?: string | null;
}

export interface ApiVideoDetectionEventDto {
  id: string;
  job_id: string;
  track_id: number;
  frame_index: number;
  timestamp_seconds: number;
  category?: 'animal' | 'human' | 'vehicle';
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
  bbox: {
    xmin: number;
    ymin: number;
    width: number;
    height: number;
    pixel_xmin?: number;
    pixel_ymin?: number;
    pixel_width?: number;
    pixel_height?: number;
  };
  is_track_first_seen?: boolean;
  animal_identity_id?: string | null;
  animal_code?: string | null;
  reid_match_id?: string | null;
  embedding_id?: string | null;
  reid_decision?: string | null;
  reid_similarity_score?: number | null;
}

export interface ApiVideoDetectionStatusDto {
  id: string;
  status: VideoDetectionJobStatus;
  progress_percent: number;
  current_stage: string;
  frames_processed: number;
  sampled_frames_count: number;
  unique_tracks_count: number;
  unique_animals_count: number;
  total_detection_events: number;
  processing_duration_ms: number;
  processed_video_ready?: boolean;
  processed_video_url?: string | null;
  error_message?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  cancellation_requested_at?: string | null;
  cancelled_at?: string | null;
  cancellation_reason?: string | null;
  last_heartbeat_at?: string | null;
  last_progress_at?: string | null;
  worker_id?: string | null;
  execution_attempt?: number;
  can_cancel?: boolean;
  can_retry?: boolean;
  updated_at: string;
}

export interface ApiVideoJobCancelDto {
  id: string;
  status: VideoDetectionJobStatus;
  current_stage: string;
  progress_percent: number;
  cancellation_requested_at?: string | null;
  cancelled_at?: string | null;
  cancellation_reason?: string | null;
  execution_attempt?: number;
  worker_termination_pending?: boolean;
  message: string;
}

export interface ApiVideoDetectionJobDto {
  id: string;
  source_filename: string;
  content_type: string;
  file_size_bytes: number;
  storage_backend: string;

  source_video_url: string;
  processed_video_ready?: boolean;
  processed_video_url?: string | null;
  processed_content_type?: string | null;
  processed_file_size_bytes?: number | null;
  thumbnail_url?: string | null;

  duration_seconds: number;
  source_fps: number;
  width: number;
  height: number;
  total_frames: number;

  sample_fps: number;
  sampled_frames_count: number;
  frames_processed: number;
  status: VideoDetectionJobStatus;
  progress_percent: number;
  current_stage: string;
  error_message?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  cancellation_requested_at?: string | null;
  cancelled_at?: string | null;
  cancellation_reason?: string | null;
  last_heartbeat_at?: string | null;
  last_progress_at?: string | null;
  worker_id?: string | null;
  execution_attempt?: number;
  processing_duration_ms: number;

  total_detection_events: number;
  unique_tracks_count: number;
  unique_animals_count: number;
  primary_species?: string | null;
  primary_confidence?: number | null;
  primary_taxonomic_rank?: string | null;
  primary_classification_status?: string | null;
  primary_taxonomy_id?: string | null;
  primary_hierarchy?: Record<string, string | null> | null;
  species_summary?: ApiVideoSpeciesSummaryDto[];
  tracks_summary?: ApiVideoTrackSummaryDto[];
  events?: ApiVideoDetectionEventDto[];

  detector_model: string;
  classifier_model: string;
  tracker_name: string;

  country_code?: string | null;
  admin1_region?: string | null;
  camera_id?: string | null;
  village_id?: string | null;
  captured_at?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  location_name?: string | null;
  idempotency_key?: string | null;

  uploaded_by_user_id?: string | null;
  can_cancel?: boolean;
  can_retry?: boolean;
  can_delete?: boolean;
  is_deleted?: boolean;
  created_at: string;
  updated_at: string;
}

export function validateVideoUploadFile(
  file: Pick<File, 'name' | 'size' | 'type'>,
  maxBytes: number = MAX_VIDEO_UPLOAD_BYTES
): { valid: boolean; error?: string } {
  if (!file || !file.name) {
    return { valid: false, error: 'Please select a video file to analyze.' };
  }
  const lowerName = file.name.trim().toLowerCase();
  const hasAllowedExt = ALLOWED_VIDEO_EXTENSIONS.some((ext) => lowerName.endsWith(ext));
  if (!hasAllowedExt) {
    return {
      valid: false,
      error: 'Unsupported video format. Please upload an MP4, MOV, or AVI file.',
    };
  }
  const mime = (file.type || '').trim().toLowerCase();
  if (
    mime &&
    mime !== 'application/octet-stream' &&
    !ALLOWED_VIDEO_MIME_TYPES.includes(mime as (typeof ALLOWED_VIDEO_MIME_TYPES)[number])
  ) {
    return {
      valid: false,
      error: `Unsupported video MIME type "${file.type}". Please upload an MP4, MOV, or AVI file.`,
    };
  }
  if (file.size <= 0) {
    return { valid: false, error: 'The selected video file is empty.' };
  }
  if (file.size > maxBytes) {
    const maxMb = Math.round(maxBytes / (1024 * 1024));
    return {
      valid: false,
      error: `Video file exceeds the ${maxMb} MB upload limit. Please trim or compress the clip.`,
    };
  }
  return { valid: true };
}

export function formatVideoDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
  const totalSec = Math.floor(seconds);
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

export function formatVideoTimestamp(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00.0';
  const mins = Math.floor(seconds / 60);
  const rem = seconds - mins * 60;
  const wholeSecs = Math.floor(rem);
  const tenths = Math.floor((rem - wholeSecs) * 10);
  return `${String(mins).padStart(2, '0')}:${String(wholeSecs).padStart(2, '0')}.${tenths}`;
}

export function formatVideoFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function isActiveVideoJobStatus(status: VideoDetectionJobStatus): boolean {
  return status === 'queued' || status === 'processing' || status === 'cancel_requested';
}

export function isTerminalVideoJobStatus(status: VideoDetectionJobStatus): boolean {
  return status === 'completed' || status === 'failed' || status === 'cancelled';
}

export function shouldPollVideoJob(status: VideoDetectionJobStatus | null | undefined): boolean {
  if (!status) return false;
  return isActiveVideoJobStatus(status);
}

export function canCancelVideoJob(
  job: Pick<VideoDetectionJob, 'status' | 'canCancel'> | null | undefined
): boolean {
  if (!job) return false;
  return Boolean(job.canCancel && (job.status === 'queued' || job.status === 'processing'));
}

export function canRetryVideoJob(
  job: Pick<VideoDetectionJob, 'status' | 'canRetry'> | null | undefined
): boolean {
  if (!job) return false;
  return Boolean(job.canRetry && (job.status === 'failed' || job.status === 'cancelled'));
}

export function formatProcessingStageLabel(stage: string): string {
  switch ((stage || '').trim().toLowerCase()) {
    case 'queued':
      return 'Queued for background worker';
    case 'uploading':
    case 'loading_video':
    case 'downloading_source':
      return 'Loading uploaded video';
    case 'sampling_frames':
      return 'Sampling frames at target FPS';
    case 'detecting_animals':
    case 'extracting_and_detecting':
    case 'running_detection_and_tracking':
      return 'Detecting wildlife (MegaDetector + SpeciesNet + ByteTrack)';
    case 'tracking_animals':
    case 'aggregating_tracks':
      return 'Tracking unique animals across frames';
    case 'matching_animal_identities':
      return 'Matching individual wildlife identities (MegaDescriptor)';
    case 'rendering_annotated_video':
    case 'rendering_video':
      return 'Rendering annotated video & encoding web-playable MP4';
    case 'uploading_output':
    case 'uploading_processed_video':
    case 'uploading_artifacts':
      return 'Uploading validated annotated video & thumbnail';
    case 'cancel_requested':
      return 'Stopping active processing & cleaning up';
    case 'cancelled':
      return 'Processing cancelled';
    case 'completed':
      return 'Analysis complete';
    case 'failed':
      return 'Processing failed';
    default:
      return stage || 'Processing';
  }
}

export function getVideoStatusBadge(status: VideoDetectionJobStatus): {
  label: string;
  classes: string;
} {
  switch (status) {
    case 'completed':
      return {
        label: 'Completed',
        classes: 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70',
      };
    case 'processing':
      return {
        label: 'Processing',
        classes: 'bg-sky-950/80 text-sky-300 border-sky-700/70',
      };
    case 'queued':
      return {
        label: 'Queued',
        classes: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
      };
    case 'cancel_requested':
      return {
        label: 'Cancelling...',
        classes: 'bg-orange-950/80 text-orange-300 border-orange-700/70',
      };
    case 'cancelled':
      return {
        label: 'Cancelled',
        classes: 'bg-slate-800/90 text-slate-300 border-slate-600/80',
      };
    case 'failed':
    default:
      return {
        label: 'Failed',
        classes: 'bg-red-950/80 text-red-300 border-red-700/70',
      };
  }
}

export function resolveVideoApiMediaUrl(
  rawUrl: string | null | undefined,
  apiBaseUrl: string
): string | null {
  if (!rawUrl) return null;
  if (/^https?:\/\//i.test(rawUrl)) return rawUrl;
  const trimmedBase = apiBaseUrl.replace(/\/+$/, '');
  if (rawUrl.startsWith('/api/v1/')) {
    const suffix = rawUrl.slice('/api/v1'.length);
    return `${trimmedBase}${suffix}`;
  }
  if (rawUrl.startsWith('/')) {
    return `${trimmedBase}${rawUrl}`;
  }
  return `${trimmedBase}/${rawUrl}`;
}

export function mapVideoSpeciesSummaryFromApi(dto: ApiVideoSpeciesSummaryDto): VideoSpeciesSummary {
  return {
    speciesLabel: dto.species_label,
    commonName: dto.common_name ?? null,
    scientificName: dto.scientific_name ?? null,
    taxonomicRank: dto.taxonomic_rank ?? null,
    classificationStatus: dto.classification_status ?? null,
    taxonomyId: dto.taxonomy_id ?? null,
    taxonomicHierarchy: dto.taxonomic_hierarchy ?? null,
    uniqueCount: Number(dto.unique_count ?? 0),
    totalAppearances: Number(dto.total_appearances ?? 0),
    avgConfidence: Number(dto.avg_confidence ?? 0),
    maxConfidence: Number(dto.max_confidence ?? 0),
    firstSeenSeconds: Number(dto.first_seen_seconds ?? 0),
    lastSeenSeconds: Number(dto.last_seen_seconds ?? 0),
    trackIds: Array.isArray(dto.track_ids) ? dto.track_ids.map(Number) : [],
  };
}

export function mapVideoTrackSummaryFromApi(
  dto: ApiVideoTrackSummaryDto,
  apiBaseUrl?: string
): VideoTrackSummary {
  return {
    trackId: Number(dto.track_id),
    category: dto.category ?? 'animal',
    speciesLabel: dto.species_label,
    commonName: dto.common_name ?? null,
    scientificName: dto.scientific_name ?? null,
    taxonomicRank: dto.taxonomic_rank ?? null,
    classificationStatus: dto.classification_status ?? null,
    taxonomyId: dto.taxonomy_id ?? null,
    taxonomicHierarchy: dto.taxonomic_hierarchy ?? null,
    originalPrediction: dto.original_prediction ?? null,
    uncertaintyReason: dto.uncertainty_reason ?? null,
    detectorConfidence:
      dto.detector_confidence !== undefined && dto.detector_confidence !== null
        ? Number(dto.detector_confidence)
        : null,
    classificationConfidence:
      dto.classification_confidence !== undefined ? dto.classification_confidence : undefined,
    firstSeenSeconds: Number(dto.first_seen_seconds ?? 0),
    lastSeenSeconds: Number(dto.last_seen_seconds ?? 0),
    durationSeconds: Number(dto.duration_seconds ?? 0),
    frameCount: Number(dto.frame_count ?? 1),
    avgConfidence: Number(dto.avg_confidence ?? 0),
    maxConfidence: Number(dto.max_confidence ?? 0),
    needsReview: Boolean(dto.needs_review),
    bestFrameIndex: Number(dto.best_frame_index ?? 0),
    bestTimestampSeconds: Number(dto.best_timestamp_seconds ?? 0),
    animalIdentityId: dto.animal_identity_id ?? null,
    animalCode: dto.animal_code ?? null,
    reidMatchId: dto.reid_match_id ?? null,
    embeddingId: dto.embedding_id ?? null,
    reidDecision: dto.reid_decision ?? null,
    reidReviewStatus: dto.reid_review_status ?? null,
    reidSimilarityScore:
      dto.reid_similarity_score !== undefined && dto.reid_similarity_score !== null
        ? Number(dto.reid_similarity_score)
        : null,
    cropImageUrl: apiBaseUrl
      ? resolveVideoApiMediaUrl(dto.crop_image_url, apiBaseUrl)
      : dto.crop_image_url ?? null,
  };
}

export function mapVideoEventFromApi(dto: ApiVideoDetectionEventDto): VideoDetectionEvent {
  return {
    id: dto.id,
    jobId: dto.job_id,
    trackId: Number(dto.track_id),
    frameIndex: Number(dto.frame_index),
    timestampSeconds: Number(dto.timestamp_seconds),
    category: dto.category ?? 'animal',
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
    bbox: {
      xmin: Number(dto.bbox?.xmin ?? 0),
      ymin: Number(dto.bbox?.ymin ?? 0),
      width: Number(dto.bbox?.width ?? 0),
      height: Number(dto.bbox?.height ?? 0),
      pixelXmin: Number(dto.bbox?.pixel_xmin ?? 0),
      pixelYmin: Number(dto.bbox?.pixel_ymin ?? 0),
      pixelWidth: Number(dto.bbox?.pixel_width ?? 0),
      pixelHeight: Number(dto.bbox?.pixel_height ?? 0),
    },
    isTrackFirstSeen: Boolean(dto.is_track_first_seen),
    animalIdentityId: dto.animal_identity_id ?? null,
    animalCode: dto.animal_code ?? null,
    reidMatchId: dto.reid_match_id ?? null,
    embeddingId: dto.embedding_id ?? null,
    reidDecision: dto.reid_decision ?? null,
    reidSimilarityScore:
      dto.reid_similarity_score !== undefined && dto.reid_similarity_score !== null
        ? Number(dto.reid_similarity_score)
        : null,
  };
}

export function mapVideoStatusFromApi(
  dto: ApiVideoDetectionStatusDto,
  apiBaseUrl: string
): VideoDetectionStatus {
  const status = dto.status;
  return {
    id: dto.id,
    status,
    progressPercent: Math.max(0, Math.min(100, Number(dto.progress_percent ?? 0))),
    currentStage: dto.current_stage,
    framesProcessed: Number(dto.frames_processed ?? 0),
    sampledFramesCount: Number(dto.sampled_frames_count ?? 0),
    uniqueTracksCount: Number(dto.unique_tracks_count ?? 0),
    uniqueAnimalsCount: Number(dto.unique_animals_count ?? 0),
    totalDetectionEvents: Number(dto.total_detection_events ?? 0),
    processingDurationMs: Number(dto.processing_duration_ms ?? 0),
    processedVideoReady: Boolean(dto.processed_video_ready),
    processedVideoUrl: resolveVideoApiMediaUrl(dto.processed_video_url, apiBaseUrl),
    errorMessage: dto.error_message ?? null,
    startedAt: dto.started_at ?? null,
    completedAt: dto.completed_at ?? null,
    cancellationRequestedAt: dto.cancellation_requested_at ?? null,
    cancelledAt: dto.cancelled_at ?? null,
    cancellationReason: dto.cancellation_reason ?? null,
    lastHeartbeatAt: dto.last_heartbeat_at ?? null,
    lastProgressAt: dto.last_progress_at ?? null,
    workerId: dto.worker_id ?? null,
    executionAttempt: Number(dto.execution_attempt ?? 1),
    canCancel:
      dto.can_cancel !== undefined
        ? Boolean(dto.can_cancel)
        : status === 'queued' || status === 'processing',
    canRetry:
      dto.can_retry !== undefined
        ? Boolean(dto.can_retry)
        : status === 'failed' || status === 'cancelled',
    updatedAt: dto.updated_at,
  };
}

export function mapVideoJobFromApi(
  dto: ApiVideoDetectionJobDto,
  apiBaseUrl: string
): VideoDetectionJob {
  const status = dto.status;
  return {
    id: dto.id,
    sourceFilename: dto.source_filename,
    contentType: dto.content_type,
    fileSizeBytes: Number(dto.file_size_bytes ?? 0),
    storageBackend: dto.storage_backend,

    sourceVideoUrl:
      resolveVideoApiMediaUrl(dto.source_video_url, apiBaseUrl) ||
      `${apiBaseUrl.replace(/\/+$/, '')}/detections/videos/${dto.id}/video?variant=source`,
    processedVideoReady: Boolean(dto.processed_video_ready),
    processedVideoUrl: resolveVideoApiMediaUrl(dto.processed_video_url, apiBaseUrl),
    processedContentType: dto.processed_content_type ?? null,
    processedFileSizeBytes:
      dto.processed_file_size_bytes !== undefined && dto.processed_file_size_bytes !== null
        ? Number(dto.processed_file_size_bytes)
        : null,
    thumbnailUrl: resolveVideoApiMediaUrl(dto.thumbnail_url, apiBaseUrl),

    durationSeconds: Number(dto.duration_seconds ?? 0),
    sourceFps: Number(dto.source_fps ?? 0),
    width: Number(dto.width ?? 0),
    height: Number(dto.height ?? 0),
    totalFrames: Number(dto.total_frames ?? 0),

    sampleFps: Number(dto.sample_fps ?? 2),
    sampledFramesCount: Number(dto.sampled_frames_count ?? 0),
    framesProcessed: Number(dto.frames_processed ?? 0),
    status,
    progressPercent: Math.max(0, Math.min(100, Number(dto.progress_percent ?? 0))),
    currentStage: dto.current_stage,
    errorMessage: dto.error_message ?? null,
    startedAt: dto.started_at ?? null,
    completedAt: dto.completed_at ?? null,
    cancellationRequestedAt: dto.cancellation_requested_at ?? null,
    cancelledAt: dto.cancelled_at ?? null,
    cancellationReason: dto.cancellation_reason ?? null,
    lastHeartbeatAt: dto.last_heartbeat_at ?? null,
    lastProgressAt: dto.last_progress_at ?? null,
    workerId: dto.worker_id ?? null,
    executionAttempt: Number(dto.execution_attempt ?? 1),
    processingDurationMs: Number(dto.processing_duration_ms ?? 0),

    totalDetectionEvents: Number(dto.total_detection_events ?? 0),
    uniqueTracksCount: Number(dto.unique_tracks_count ?? 0),
    uniqueAnimalsCount: Number(dto.unique_animals_count ?? 0),
    primarySpecies: dto.primary_species ?? null,
    primaryConfidence:
      dto.primary_confidence !== undefined && dto.primary_confidence !== null
        ? Number(dto.primary_confidence)
        : null,
    primaryTaxonomicRank: dto.primary_taxonomic_rank ?? null,
    primaryClassificationStatus: dto.primary_classification_status ?? null,
    primaryTaxonomyId: dto.primary_taxonomy_id ?? null,
    primaryHierarchy: dto.primary_hierarchy ?? null,
    speciesSummary: Array.isArray(dto.species_summary)
      ? dto.species_summary.map(mapVideoSpeciesSummaryFromApi)
      : [],
    tracksSummary: Array.isArray(dto.tracks_summary)
      ? dto.tracks_summary.map((t) => mapVideoTrackSummaryFromApi(t, apiBaseUrl))
      : [],
    events: Array.isArray(dto.events) ? dto.events.map(mapVideoEventFromApi) : [],

    detectorModel: dto.detector_model,
    classifierModel: dto.classifier_model,
    trackerName: dto.tracker_name,

    countryCode: dto.country_code ?? null,
    admin1Region: dto.admin1_region ?? null,
    cameraId: dto.camera_id ?? null,
    villageId: dto.village_id ?? null,
    capturedAt: dto.captured_at ?? null,
    latitude: dto.latitude ?? null,
    longitude: dto.longitude ?? null,
    locationName: dto.location_name ?? null,
    idempotencyKey: dto.idempotency_key ?? null,

    uploadedByUserId: dto.uploaded_by_user_id ?? null,
    canCancel:
      dto.can_cancel !== undefined
        ? Boolean(dto.can_cancel)
        : status === 'queued' || status === 'processing',
    canRetry:
      dto.can_retry !== undefined
        ? Boolean(dto.can_retry)
        : status === 'failed' || status === 'cancelled',
    canDelete: Boolean(dto.can_delete),
    isDeleted: Boolean(dto.is_deleted),
    createdAt: dto.created_at,
    updatedAt: dto.updated_at,
  };
}
