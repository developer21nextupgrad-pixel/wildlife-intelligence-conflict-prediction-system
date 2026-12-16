import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  classifyApiError,
  computeRateLimitBackoffSeconds,
} from '../utils/requestCoordinator';
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  ExternalLink,
  Eye,
  Film,
  Fingerprint,
  Gauge,
  Info,
  Layers,
  Loader2,
  MapPin,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  StopCircle,
  Target,
  Trash2,
  Upload,
  Video,
  X,
} from 'lucide-react';
import {
  ThermalCamera,
  VideoDetectionEvent,
  VideoDetectionJob,
  VillageRiskProfile,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { AuthenticatedUserProfile, getStoredAuthToken } from '../utils/authStorage';
import {
  buildDeterministicUploadKey,
  formatReidDecisionBadge,
  validateLocationContextInputs,
} from '../utils/animalIntelligence';
import {
  canCancelVideoJob,
  canRetryVideoJob,
  formatProcessingStageLabel,
  formatVideoDuration,
  formatVideoFileSize,
  formatVideoTimestamp,
  getVideoStatusBadge,
  isActiveVideoJobStatus,
  shouldPollVideoJob,
  validateVideoUploadFile,
} from '../utils/videoDetectionHelpers';
import {
  formatSeparatedConfidences,
  formatTaxonomicBreadcrumb,
  formatTaxonomicRankLabel,
  formatUncertaintyReason,
  getClassificationStatusMeta,
} from '../utils/taxonomyHelpers';
import { AuthImage } from './AuthImage';
import { AuthVideo, AuthVideoHandle } from './AuthVideo';
import {
  formatVideoDeleteSuccessMessage,
  getVideoJobDeleteDisabledReason,
  isVideoJobDeletable,
} from '../utils/mediaDeletionHelpers';

interface VideoDetectionTabProps {
  currentUser?: AuthenticatedUserProfile | null;
  villages?: VillageRiskProfile[];
  cameras?: ThermalCamera[];
  onOpenAnimalProfile?: (animalId: string) => void;
  onDataChanged?: () => void;
}

const SAMPLE_FPS_OPTIONS = [
  { value: 1, label: '1 FPS — Fast (low CPU)' },
  { value: 2, label: '2 FPS — Balanced' },
  { value: 3, label: '3 FPS — High Detail' },
  { value: 5, label: '5 FPS — Max Detail' },
];

const COUNTRY_OPTIONS = [
  { code: 'IND', label: 'IND — India (Reserve)' },
  { code: '', label: 'Global (No Geofence)' },
  { code: 'NPL', label: 'NPL — Nepal' },
  { code: 'KEN', label: 'KEN — Kenya' },
  { code: 'TZA', label: 'TZA — Tanzania' },
  { code: 'ZAF', label: 'ZAF — South Africa' },
  { code: 'IDN', label: 'IDN — Indonesia' },
  { code: 'USA', label: 'USA — United States' },
];

const TRACK_COLORS = [
  'bg-emerald-950/80 text-emerald-300 border-emerald-700/70',
  'bg-amber-950/80 text-amber-300 border-amber-700/70',
  'bg-sky-950/80 text-sky-300 border-sky-700/70',
  'bg-violet-950/80 text-violet-300 border-violet-700/70',
  'bg-rose-950/80 text-rose-300 border-rose-700/70',
];

function formatCreatedAt(value?: string | null): string {
  if (!value) return 'Unknown time';
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return value;
  return dt.toLocaleString('en-IN', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

export const VideoDetectionTab: React.FC<VideoDetectionTabProps> = ({
  currentUser = null,
  villages = [],
  cameras = [],
  onOpenAnimalProfile,
  onDataChanged,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const videoPlayerRef = useRef<AuthVideoHandle | null>(null);

  // Upload & configuration state
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [localPreviewUrl, setLocalPreviewUrl] = useState<string | null>(null);
  const [uploadAttemptSalt, setUploadAttemptSalt] = useState<string>('');
  const [sampleFps, setSampleFps] = useState<number>(2);
  const [countryCode, setCountryCode] = useState<string>('IND');
  const [cameraId, setCameraId] = useState<string>('');
  const [villageId, setVillageId] = useState<string>('');
  const [locationName, setLocationName] = useState<string>('');
  const [latitudeInput, setLatitudeInput] = useState<string>('');
  const [longitudeInput, setLongitudeInput] = useState<string>('');
  const [showAdvancedContext, setShowAdvancedContext] = useState<boolean>(false);
  const [isDraggingOver, setIsDraggingOver] = useState<boolean>(false);

  const [uploadPhase, setUploadPhase] = useState<'idle' | 'uploading' | 'queued' | 'error'>('idle');
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);

  // Active inspected video job
  const [activeJob, setActiveJob] = useState<VideoDetectionJob | null>(null);
  const [videoVariant, setVideoVariant] = useState<'processed' | 'source'>('processed');
  const [currentPlaySeconds, setCurrentPlaySeconds] = useState<number>(0);
  const [isRetrying, setIsRetrying] = useState<boolean>(false);

  // Timestamp-wise events table state (paginated & filterable)
  const [events, setEvents] = useState<VideoDetectionEvent[]>([]);
  const [eventsTotal, setEventsTotal] = useState<number>(0);
  const [eventsPage, setEventsPage] = useState<number>(1);
  const [eventsTotalPages, setEventsTotalPages] = useState<number>(1);
  const [eventsLoading, setEventsLoading] = useState<boolean>(false);
  const [eventSpeciesFilter, setEventSpeciesFilter] = useState<string>('All');
  const [eventTrackFilter, setEventTrackFilter] = useState<string>('All');

  // Recent video jobs history
  const [jobs, setJobs] = useState<VideoDetectionJob[]>([]);
  const [jobsTotal, setJobsTotal] = useState<number>(0);
  const [jobsPage, setJobsPage] = useState<number>(1);
  const [jobsTotalPages, setJobsTotalPages] = useState<number>(1);
  const [jobsLoading, setJobsLoading] = useState<boolean>(true);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [historySearch, setHistorySearch] = useState<string>('');
  const [debouncedHistorySearch, setDebouncedHistorySearch] = useState<string>('');
  const [historyStatusFilter, setHistoryStatusFilter] = useState<string>('All');

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedHistorySearch(historySearch);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [historySearch]);

  // Cancel, retry, download, and delete confirmation modal state
  const [deleteTarget, setDeleteTarget] = useState<VideoDetectionJob | null>(null);
  const [isDeleting, setIsDeleting] = useState<boolean>(false);
  const [cancelTarget, setCancelTarget] = useState<VideoDetectionJob | null>(null);
  const [cancellingJobIds, setCancellingJobIds] = useState<Record<string, boolean>>({});
  const [isDownloadingAnnotated, setIsDownloadingAnnotated] = useState<boolean>(false);

  const canUpload =
    !currentUser || ['admin', 'operator', 'analyst'].includes((currentUser.role || '').toLowerCase());

  // Clean up local object URL on unmount
  useEffect(() => {
    return () => {
      if (localPreviewUrl) {
        URL.revokeObjectURL(localPreviewUrl);
      }
    };
  }, [localPreviewUrl]);

  const fetchJobs = useCallback(
    async (selectFirstIfEmpty = false, targetPage?: number, forceRefresh = false) => {
      const pageToLoad = targetPage ?? jobsPage;
      setJobsLoading(true);
      setJobsError(null);
      try {
        const load = () =>
          apiBridge.getVideoDetectionJobs({
            page: pageToLoad,
            pageSize: 8,
            status: historyStatusFilter,
            search: debouncedHistorySearch,
          });
        const res = forceRefresh ? await apiBridge.withManualRefresh(load) : await load();
        setJobs(res.items);
        setJobsTotal(res.total);
        setJobsTotalPages(Math.max(1, res.totalPages));
        if (selectFirstIfEmpty && res.items.length > 0) {
          setActiveJob((prev) => prev ?? res.items[0]);
        }
      } catch (err) {
        setJobsError(classifyApiError(err).userMessage);
      } finally {
        setJobsLoading(false);
      }
    },
    [jobsPage, historyStatusFilter, debouncedHistorySearch]
  );

  useEffect(() => {
    void fetchJobs(true);
  }, [fetchJobs]);

  const fetchJobDetail = useCallback(async (jobId: string) => {
    try {
      const full = await apiBridge.getVideoDetectionJob(jobId, false);
      setActiveJob(full);
      setVideoVariant(full.processedVideoReady ? 'processed' : 'source');
    } catch {
      // Keep existing job state if transient refresh fails
    }
  }, []);

  const fetchEventsForJob = useCallback(
    async (jobId: string, page = 1) => {
      setEventsLoading(true);
      try {
        const trackIdNum = eventTrackFilter !== 'All' ? Number(eventTrackFilter) : null;
        const res = await apiBridge.getVideoDetectionEvents(jobId, {
          page,
          pageSize: 20,
          species: eventSpeciesFilter,
          trackId: Number.isFinite(trackIdNum) ? trackIdNum : null,
        });
        setEvents(res.items);
        setEventsTotal(res.total);
        setEventsTotalPages(Math.max(1, res.totalPages));
      } catch {
        setEvents([]);
        setEventsTotal(0);
        setEventsTotalPages(1);
      } finally {
        setEventsLoading(false);
      }
    },
    [eventSpeciesFilter, eventTrackFilter]
  );

  // Load events whenever active job completes or filters/page change
  useEffect(() => {
    if (!activeJob || activeJob.status !== 'completed') {
      setEvents([]);
      setEventsTotal(0);
      setEventsTotalPages(1);
      return;
    }
    fetchEventsForJob(activeJob.id, eventsPage);
  }, [activeJob?.id, activeJob?.status, eventsPage, fetchEventsForJob]);

  // Poll active job status while queued, processing, or cancel_requested (stops immediately on completed/failed/cancelled)
  useEffect(() => {
    if (!activeJob || !shouldPollVideoJob(activeJob.status)) {
      return;
    }
    const jobId = activeJob.id;
    let cancelled = false;
    let timerId: number | null = null;
    let rateLimitHits = 0;

    const scheduleNext = (delayMs: number) => {
      if (cancelled) return;
      timerId = window.setTimeout(pollStatus, delayMs);
    };

    const pollStatus = async () => {
      if (cancelled) return;
      if (typeof document !== 'undefined' && document.hidden) {
        scheduleNext(5000);
        return;
      }
      try {
        const st = await apiBridge.getVideoDetectionStatus(jobId);
        if (cancelled) return;
        rateLimitHits = 0;

        const applyStatusUpdate = (jobItem: VideoDetectionJob): VideoDetectionJob => ({
          ...jobItem,
          status: st.status,
          progressPercent: st.progressPercent,
          currentStage: st.currentStage,
          framesProcessed: st.framesProcessed,
          sampledFramesCount: st.sampledFramesCount,
          uniqueTracksCount: st.uniqueTracksCount,
          uniqueAnimalsCount: st.uniqueAnimalsCount,
          totalDetectionEvents: st.totalDetectionEvents,
          processingDurationMs: st.processingDurationMs,
          processedVideoReady: st.processedVideoReady,
          processedVideoUrl: st.processedVideoUrl ?? jobItem.processedVideoUrl,
          errorMessage: st.errorMessage,
          startedAt: st.startedAt ?? jobItem.startedAt,
          completedAt: st.completedAt ?? jobItem.completedAt,
          cancellationRequestedAt:
            st.cancellationRequestedAt ?? jobItem.cancellationRequestedAt,
          cancelledAt: st.cancelledAt ?? jobItem.cancelledAt,
          cancellationReason: st.cancellationReason ?? jobItem.cancellationReason,
          lastHeartbeatAt: st.lastHeartbeatAt ?? jobItem.lastHeartbeatAt,
          lastProgressAt: st.lastProgressAt ?? jobItem.lastProgressAt,
          executionAttempt: st.executionAttempt ?? jobItem.executionAttempt,
          canCancel: st.canCancel,
          canRetry: st.canRetry,
          updatedAt: st.updatedAt,
        });

        setActiveJob((prev) => (prev && prev.id === st.id ? applyStatusUpdate(prev) : prev));
        setJobs((prev) => prev.map((item) => (item.id === st.id ? applyStatusUpdate(item) : item)));

        if (st.status === 'completed' || st.status === 'failed' || st.status === 'cancelled') {
          await fetchJobDetail(st.id);
          await fetchJobs(false);
          if (st.status === 'completed') {
            setUploadNotice(
              `Video analysis complete — tracked ${st.uniqueAnimalsCount} unique animal${
                st.uniqueAnimalsCount === 1 ? '' : 's'
              } across ${st.totalDetectionEvents} timestamped detections.`
            );
          } else if (st.status === 'cancelled') {
            setUploadNotice('Video processing was cancelled and stopped cleanly.');
          }
          return;
        }
        // Poll slightly faster while waiting for active cancellation to confirm
        scheduleNext(st.status === 'cancel_requested' ? 1500 : 3000);
      } catch (err) {
        if (cancelled) return;
        const classified = classifyApiError(err);
        if (classified.kind === 'rate_limit') {
          rateLimitHits += 1;
          setJobsError(classified.userMessage);
          if (rateLimitHits <= 2) {
            const waitSec = computeRateLimitBackoffSeconds(
              rateLimitHits,
              classified.retryAfterSeconds
            );
            scheduleNext(waitSec * 1000);
          }
          return;
        }
        scheduleNext(6000);
      }
    };

    scheduleNext(activeJob.status === 'cancel_requested' ? 1200 : 2500);

    return () => {
      cancelled = true;
      if (timerId) window.clearTimeout(timerId);
    };
  }, [activeJob?.id, activeJob?.status, fetchJobDetail, fetchJobs]);

  const handleSelectFile = (file: File | null) => {
    setUploadError(null);
    setUploadNotice(null);
    if (!file) {
      setSelectedFile(null);
      setLocalPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return null;
      });
      return;
    }

    const validation = validateVideoUploadFile(file);
    if (!validation.valid) {
      setUploadError(validation.error || 'Invalid video file.');
      return;
    }

    setLocalPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return URL.createObjectURL(file);
    });
    setSelectedFile(file);
    setUploadAttemptSalt(`${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
    setUploadPhase('idle');
    setUploadProgress(0);
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDraggingOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file) {
      handleSelectFile(file);
    }
  };

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setUploadError('Select an MP4, MOV, or AVI video before starting analysis.');
      return;
    }
    const gpsValidation = validateLocationContextInputs({
      latitude: latitudeInput,
      longitude: longitudeInput,
    });
    if (!gpsValidation.valid) {
      setUploadError(gpsValidation.error || 'Invalid GPS coordinates.');
      return;
    }

    setUploadError(null);
    setUploadNotice(null);
    setUploadPhase('uploading');
    setUploadProgress(0);

    const idempotencyKey = buildDeterministicUploadKey(
      selectedFile,
      `video-${sampleFps}-${uploadAttemptSalt || 'default'}`
    );

    try {
      const createdJob = await apiBridge.uploadVideoForDetection({
        file: selectedFile,
        sampleFps,
        countryCode,
        cameraId: cameraId || undefined,
        villageId: villageId || undefined,
        latitude: gpsValidation.latitude,
        longitude: gpsValidation.longitude,
        locationName: locationName.trim() || undefined,
        idempotencyKey,
        onProgress: (pct) => {
          setUploadProgress(pct);
          if (pct >= 100) {
            setUploadPhase('queued');
          }
        },
      });

      setUploadPhase('idle');
      setActiveJob(createdJob);
      setVideoVariant(createdJob.processedVideoReady ? 'processed' : 'source');
      setEventSpeciesFilter('All');
      setEventTrackFilter('All');
      setEventsPage(1);

      setLocalPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return null;
      });
      setSelectedFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }

      setUploadNotice(
        `Uploaded "${createdJob.sourceFilename}" (${createdJob.width}×${createdJob.height}, ${formatVideoDuration(
          createdJob.durationSeconds
        )}). Background frame sampling & ByteTrack processing started.`
      );
      setJobsPage(1);
      await fetchJobs(false, 1);
    } catch (err) {
      setUploadPhase('error');
      setUploadError(
        err instanceof Error ? err.message : 'Video upload failed. Verify backend connection.'
      );
    }
  };

  const handleConfirmCancelJob = async () => {
    if (!cancelTarget) return;
    const targetId = cancelTarget.id;
    const targetName = cancelTarget.sourceFilename;
    if (cancellingJobIds[targetId]) return;

    setCancellingJobIds((prev) => ({ ...prev, [targetId]: true }));
    setUploadError(null);
    setUploadNotice(null);
    try {
      const res = await apiBridge.cancelVideoDetectionJob(
        targetId,
        'Cancelled by operator from Video Detection console'
      );
      const applyCancelResult = (item: VideoDetectionJob): VideoDetectionJob => ({
        ...item,
        status: res.status,
        currentStage: res.currentStage,
        progressPercent: res.progressPercent,
        cancellationRequestedAt: res.cancellationRequestedAt ?? item.cancellationRequestedAt,
        cancelledAt: res.cancelledAt ?? item.cancelledAt,
        cancellationReason: res.cancellationReason ?? item.cancellationReason,
        canCancel: false,
        canRetry: res.status === 'cancelled',
      });
      setActiveJob((prev) => (prev && prev.id === targetId ? applyCancelResult(prev) : prev));
      setJobs((prev) => prev.map((item) => (item.id === targetId ? applyCancelResult(item) : item)));
      setCancelTarget(null);
      setUploadNotice(
        res.status === 'cancelled'
          ? `Cancelled processing for "${targetName}".`
          : `Cancellation requested for "${targetName}". Waiting for worker to stop...`
      );
      if (res.status === 'cancelled') {
        await fetchJobDetail(targetId);
      }
      await fetchJobs(false);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : `Failed to cancel processing for "${targetName}".`
      );
      setCancelTarget(null);
    } finally {
      setCancellingJobIds((prev) => {
        const next = { ...prev };
        delete next[targetId];
        return next;
      });
    }
  };

  const handleRetryJob = async (job: VideoDetectionJob) => {
    if (isRetrying) return;
    setIsRetrying(true);
    setUploadError(null);
    setUploadNotice(null);
    try {
      const retried = await apiBridge.retryVideoDetectionJob(job.id);
      setActiveJob(retried);
      setUploadNotice(
        `Re-queued "${retried.sourceFilename}" (attempt #${retried.executionAttempt}) for background analysis.`
      );
      await fetchJobs(false);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : 'Failed to retry video job.');
    } finally {
      setIsRetrying(false);
    }
  };

  const handleDownloadAnnotatedVideo = async (job: VideoDetectionJob) => {
    if (!job.processedVideoReady || !job.processedVideoUrl || isDownloadingAnnotated) return;
    setIsDownloadingAnnotated(true);
    setUploadError(null);
    try {
      const token = getStoredAuthToken();
      const headers: Record<string, string> = {};
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      const res = await fetch(job.processedVideoUrl, { headers });
      if (!res.ok) {
        throw new Error(`Download failed (HTTP ${res.status}).`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `annotated_${job.sourceFilename.replace(/\.[^.]+$/, '')}.mp4`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : 'Failed to download annotated video.'
      );
    } finally {
      setIsDownloadingAnnotated(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    if (!isVideoJobDeletable(deleteTarget)) {
      setUploadError(
        getVideoJobDeleteDisabledReason(deleteTarget) ||
          'This video cannot be deleted while it is processing.'
      );
      setDeleteTarget(null);
      return;
    }
    setIsDeleting(true);
    setUploadError(null);
    setUploadNotice(null);
    try {
      const res = await apiBridge.deleteVideoDetectionJob(deleteTarget.id, {
        permanent: true,
        reason: 'Permanently deleted from Video Analysis History by authorized user',
      });
      const removedId = deleteTarget.id;
      const removedName = deleteTarget.sourceFilename;
      setDeleteTarget(null);
      if (activeJob?.id === removedId) {
        setActiveJob(null);
      }
      setUploadNotice(formatVideoDeleteSuccessMessage(removedName, res));
      await fetchJobs(true);
      onDataChanged?.();
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : 'Failed to delete video job.');
      setDeleteTarget(null);
    } finally {
      setIsDeleting(false);
    }
  };

  const handleSelectHistoryJob = async (job: VideoDetectionJob) => {
    setActiveJob(job);
    setEventSpeciesFilter('All');
    setEventTrackFilter('All');
    setEventsPage(1);
    setVideoVariant(job.processedVideoReady ? 'processed' : 'source');
    await fetchJobDetail(job.id);
  };

  const handleSeekToSeconds = (seconds: number) => {
    videoPlayerRef.current?.seekTo(seconds, true);
    setCurrentPlaySeconds(seconds);
  };

  const availableSpeciesOptions = useMemo(() => {
    if (!activeJob) return [];
    return activeJob.speciesSummary.map((s) => s.speciesLabel);
  }, [activeJob]);

  const availableTrackOptions = useMemo(() => {
    if (!activeJob) return [];
    return activeJob.tracksSummary.map((t) => ({
      trackId: t.trackId,
      speciesLabel: t.speciesLabel,
    }));
  }, [activeJob]);

  const activeVideoSrc = useMemo(() => {
    if (!activeJob) return null;
    if (videoVariant === 'processed' && activeJob.processedVideoReady && activeJob.processedVideoUrl) {
      return activeJob.processedVideoUrl;
    }
    return activeJob.sourceVideoUrl;
  }, [activeJob, videoVariant]);

  const isUploading = uploadPhase === 'uploading' || uploadPhase === 'queued';
  const isJobRunning = Boolean(activeJob && isActiveVideoJobStatus(activeJob.status));
  const isActiveCancelling = Boolean(
    activeJob &&
      (activeJob.status === 'cancel_requested' || Boolean(cancellingJobIds[activeJob.id]))
  );

  return (
    <div className="space-y-6">
      {/* Architecture & Scope Banner */}
      <div className="bg-slate-900/70 border border-slate-800 rounded-2xl p-4 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs">
        <div className="flex items-start gap-3">
          <Info className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
          <div className="space-y-1 text-slate-300">
            <div>
              <span className="font-bold text-white">Phase 1 Uploaded Video Pipeline:</span>{' '}
              <span className="font-mono text-emerald-300">
                Configurable Frame Sampling + MegaDetector v5 + SpeciesNet + ByteTrack Tracking
              </span>
            </div>
            <p className="text-slate-400 leading-relaxed">
              Upload recorded wildlife clips (MP4, MOV, AVI) for non-blocking background detection. ByteTrack assigns stable tracking IDs across sampled frames to prevent duplicate animal counting and renders an annotated web-playable MP4 preview.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0 self-start md:self-center">
          <span className="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700 font-mono text-[11px] text-slate-300">
            CPU-Safe Batch Queue
          </span>
        </div>
      </div>

      {/* Notices & Errors */}
      {uploadError && (
        <div
          role="alert"
          className="flex items-start justify-between gap-3 bg-red-950/70 border border-red-700/70 text-red-200 px-4 py-3 rounded-xl text-xs"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
            <span>{uploadError}</span>
          </div>
          <button
            type="button"
            onClick={() => setUploadError(null)}
            aria-label="Dismiss error"
            className="text-red-300 hover:text-white"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {uploadNotice && (
        <div className="flex items-start justify-between gap-3 bg-emerald-950/60 border border-emerald-700/60 text-emerald-200 px-4 py-3 rounded-xl text-xs">
          <div className="flex items-start gap-2.5">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
            <span>{uploadNotice}</span>
          </div>
          <button
            type="button"
            onClick={() => setUploadNotice(null)}
            aria-label="Dismiss notice"
            className="text-emerald-300 hover:text-white"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Primary Two-Column Workspace: Upload Form + Video Inspector */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        {/* Left: Video Upload & Sampling Controls */}
        <form
          onSubmit={handleUploadSubmit}
          className="xl:col-span-5 bg-slate-900/80 border border-slate-800 rounded-2xl p-5 space-y-4 self-start"
        >
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-black text-white flex items-center gap-2">
                <Film className="w-4 h-4 text-emerald-400" />
                <span>Upload Wildlife Video</span>
              </h2>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Supports MP4, MOV, and AVI up to 100 MB (max 5 minutes per clip)
              </p>
            </div>
          </div>

          {/* Drag & Drop Upload Zone */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDraggingOver(true);
            }}
            onDragLeave={() => setIsDraggingOver(false)}
            onDrop={handleDrop}
            onClick={() => canUpload && !isUploading && fileInputRef.current?.click()}
            className={`relative border-2 border-dashed rounded-xl p-5 text-center transition cursor-pointer ${
              isDraggingOver
                ? 'border-emerald-400 bg-emerald-950/30'
                : 'border-slate-700 hover:border-emerald-500/70 bg-slate-950/60'
            } ${!canUpload || isUploading ? 'opacity-60 cursor-not-allowed' : ''}`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="video/mp4,video/quicktime,video/x-msvideo,.mp4,.mov,.avi"
              disabled={!canUpload || isUploading}
              onChange={(e) => handleSelectFile(e.target.files?.[0] ?? null)}
              className="hidden"
              aria-label="Select wildlife video file"
            />
            <div className="flex flex-col items-center gap-2">
              <div className="w-11 h-11 rounded-xl bg-emerald-950/70 border border-emerald-700/60 flex items-center justify-center text-emerald-400">
                <Upload className="w-5 h-5" />
              </div>
              {selectedFile ? (
                <div className="space-y-1">
                  <p className="text-xs font-bold text-white break-all">{selectedFile.name}</p>
                  <p className="text-[11px] font-mono text-emerald-300">
                    {formatVideoFileSize(selectedFile.size)} • Ready to upload
                  </p>
                </div>
              ) : (
                <div className="space-y-1">
                  <p className="text-xs font-bold text-slate-200">
                    Drop a wildlife video here, or click to browse
                  </p>
                  <p className="text-[11px] text-slate-400">
                    MP4 (H.264), MOV, AVI • Camera trap or patrol footage
                  </p>
                </div>
              )}
            </div>
          </div>

          {/* Local Raw Video Preview Before Upload */}
          {localPreviewUrl && selectedFile && (
            <div className="space-y-2 bg-slate-950/80 border border-slate-800 rounded-xl p-3">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-semibold text-slate-300 flex items-center gap-1.5">
                  <Video className="w-3.5 h-3.5 text-emerald-400" />
                  Local Clip Preview
                </span>
                <button
                  type="button"
                  onClick={() => handleSelectFile(null)}
                  className="text-slate-400 hover:text-red-300 transition font-semibold"
                >
                  Clear
                </button>
              </div>
              <video
                src={localPreviewUrl}
                controls
                playsInline
                className="w-full max-h-52 rounded-lg bg-black"
              />
            </div>
          )}

          {/* Sampling Rate & Country Geofence */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="text-[11px] font-bold text-slate-300 flex items-center gap-1.5">
                <Gauge className="w-3.5 h-3.5 text-emerald-400" />
                Frame Sampling Rate
              </span>
              <select
                value={sampleFps}
                onChange={(e) => setSampleFps(Number(e.target.value))}
                disabled={isUploading}
                className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
              >
                {SAMPLE_FPS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] font-bold text-slate-300 flex items-center gap-1.5">
                <MapPin className="w-3.5 h-3.5 text-emerald-400" />
                SpeciesNet Geofence
              </span>
              <select
                value={countryCode}
                onChange={(e) => setCountryCode(e.target.value)}
                disabled={isUploading}
                className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
              >
                {COUNTRY_OPTIONS.map((opt) => (
                  <option key={opt.code} value={opt.code}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {/* Optional Location & Camera Context */}
          <div className="border border-slate-800 rounded-xl bg-slate-950/50">
            <button
              type="button"
              onClick={() => setShowAdvancedContext((prev) => !prev)}
              className="w-full flex items-center justify-between px-3.5 py-2.5 text-xs font-semibold text-slate-300 hover:text-white transition"
            >
              <span className="flex items-center gap-2">
                <SlidersHorizontal className="w-3.5 h-3.5 text-slate-400" />
                Optional Camera, Village & GPS Metadata
              </span>
              <span className="text-[11px] font-mono text-slate-500">
                {showAdvancedContext ? 'Hide' : 'Expand'}
              </span>
            </button>

            {showAdvancedContext && (
              <div className="px-3.5 pb-3.5 pt-1 space-y-3 border-t border-slate-800/80">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="block space-y-1">
                    <span className="text-[11px] text-slate-400 font-semibold">Camera</span>
                    <select
                      value={cameraId}
                      onChange={(e) => setCameraId(e.target.value)}
                      disabled={isUploading}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                    >
                      <option value="">Unassigned</option>
                      {cameras.map((cam) => (
                        <option key={cam.id} value={cam.id}>
                          {cam.name} ({cam.cameraCode})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[11px] text-slate-400 font-semibold">Nearby Village</span>
                    <select
                      value={villageId}
                      onChange={(e) => setVillageId(e.target.value)}
                      disabled={isUploading}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                    >
                      <option value="">Unassigned</option>
                      {villages.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.name} ({v.district})
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="block space-y-1">
                  <span className="text-[11px] text-slate-400 font-semibold">Location Label</span>
                  <input
                    type="text"
                    value={locationName}
                    onChange={(e) => setLocationName(e.target.value)}
                    placeholder="e.g. Bandipur Corridor Gate 3"
                    disabled={isUploading}
                    className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-600"
                  />
                </label>
                <div className="grid grid-cols-2 gap-3">
                  <label className="block space-y-1">
                    <span className="text-[11px] text-slate-400 font-semibold">Latitude</span>
                    <input
                      type="text"
                      value={latitudeInput}
                      onChange={(e) => setLatitudeInput(e.target.value)}
                      placeholder="11.6643"
                      disabled={isUploading}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-600"
                    />
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[11px] text-slate-400 font-semibold">Longitude</span>
                    <input
                      type="text"
                      value={longitudeInput}
                      onChange={(e) => setLongitudeInput(e.target.value)}
                      placeholder="76.6291"
                      disabled={isUploading}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-600"
                    />
                  </label>
                </div>
              </div>
            )}
          </div>

          {/* Upload Progress Bar */}
          {isUploading && (
            <div className="space-y-1.5 bg-slate-950/90 border border-emerald-800/60 rounded-xl p-3">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-semibold text-emerald-300 flex items-center gap-1.5">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  {uploadPhase === 'uploading'
                    ? 'Uploading video stream...'
                    : 'Validating metadata & queueing background job...'}
                </span>
                <span className="font-mono text-slate-300">{uploadProgress}%</span>
              </div>
              <div className="w-full h-2 rounded-full bg-slate-800 overflow-hidden">
                <div
                  className="h-full bg-emerald-500 transition-all duration-200"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
            </div>
          )}

          {/* Submit Button */}
          <button
            type="submit"
            disabled={!canUpload || !selectedFile || isUploading}
            className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-white text-xs font-bold transition shadow-lg shadow-emerald-950/40"
          >
            {isUploading ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Uploading Video...</span>
              </>
            ) : (
              <>
                <Sparkles className="w-4 h-4" />
                <span>Analyze Video with MegaDetector + ByteTrack</span>
              </>
            )}
          </button>

          {!canUpload && (
            <p className="text-[11px] text-amber-300 bg-amber-950/50 border border-amber-800/60 rounded-lg px-3 py-2">
              Your account role has read-only access. Sign in as an Operator, Analyst, or Admin to upload videos.
            </p>
          )}
        </form>

        {/* Right: Active Job Progress, Processed Video Preview & Metadata */}
        <div className="xl:col-span-7 bg-slate-900/80 border border-slate-800 rounded-2xl p-5 space-y-4">
          {!activeJob ? (
            <div className="flex flex-col items-center justify-center text-center py-16 px-4 space-y-3">
              <div className="w-14 h-14 rounded-2xl bg-slate-950 border border-slate-800 flex items-center justify-center text-emerald-400">
                <Film className="w-7 h-7" />
              </div>
              <div className="space-y-1 max-w-md">
                <h3 className="text-sm font-bold text-white">No Video Selected Yet</h3>
                <p className="text-xs text-slate-400 leading-relaxed">
                  Upload a wildlife video clip on the left or pick a completed analysis below to inspect the annotated video, species-wise deduplicated counts, ByteTrack IDs, and timestamped events.
                </p>
              </div>
            </div>
          ) : (
            <>
              {/* Active Job Header */}
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-800 pb-3.5">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-black text-white truncate max-w-md">
                      {activeJob.sourceFilename}
                    </h2>
                    <span
                      className={`px-2 py-0.5 rounded-md border text-[11px] font-bold ${
                        getVideoStatusBadge(activeJob.status).classes
                      }`}
                    >
                      {getVideoStatusBadge(activeJob.status).label}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-400 mt-0.5 font-mono">
                    {activeJob.width}×{activeJob.height} • {formatVideoDuration(activeJob.durationSeconds)} •{' '}
                    {activeJob.sourceFps.toFixed(1)} FPS source → {activeJob.sampleFps} FPS sampled ({activeJob.sampledFramesCount} frames)
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  {activeJob.processedVideoReady && (
                    <>
                      <div className="inline-flex rounded-xl bg-slate-950 border border-slate-800 p-0.5 text-[11px] font-bold">
                        <button
                          type="button"
                          onClick={() => setVideoVariant('processed')}
                          className={`px-2.5 py-1 rounded-lg transition ${
                            videoVariant === 'processed'
                              ? 'bg-emerald-600 text-white'
                              : 'text-slate-400 hover:text-white'
                          }`}
                        >
                          Annotated
                        </button>
                        <button
                          type="button"
                          onClick={() => setVideoVariant('source')}
                          className={`px-2.5 py-1 rounded-lg transition ${
                            videoVariant === 'source'
                              ? 'bg-slate-700 text-white'
                              : 'text-slate-400 hover:text-white'
                          }`}
                        >
                          Original
                        </button>
                      </div>

                      <button
                        type="button"
                        onClick={() => void handleDownloadAnnotatedVideo(activeJob)}
                        disabled={isDownloadingAnnotated}
                        data-testid="download-annotated-video-button"
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-700 hover:bg-emerald-600 disabled:opacity-60 text-white text-xs font-bold transition"
                      >
                        {isDownloadingAnnotated ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Download className="w-3.5 h-3.5" />
                        )}
                        <span>Download MP4</span>
                      </button>
                    </>
                  )}

                  {canCancelVideoJob(activeJob) && !isActiveCancelling && (
                    <button
                      type="button"
                      onClick={() => setCancelTarget(activeJob)}
                      data-testid="cancel-active-video-button"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-red-600/90 hover:bg-red-500 text-white text-xs font-bold transition"
                    >
                      <StopCircle className="w-3.5 h-3.5" />
                      <span>Cancel Processing</span>
                    </button>
                  )}

                  {isActiveCancelling && (
                    <button
                      type="button"
                      disabled
                      data-testid="cancelling-active-video-button"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-orange-950/90 border border-orange-700/70 text-orange-200 text-xs font-bold cursor-not-allowed"
                    >
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Cancelling...</span>
                    </button>
                  )}

                  {canRetryVideoJob(activeJob) && canUpload && (
                    <button
                      type="button"
                      onClick={() => void handleRetryJob(activeJob)}
                      disabled={isRetrying}
                      data-testid="retry-active-video-button"
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-amber-600 hover:bg-amber-500 disabled:opacity-60 text-white text-xs font-bold transition"
                    >
                      <RotateCcw className={`w-3.5 h-3.5 ${isRetrying ? 'animate-spin' : ''}`} />
                      <span>Retry Processing</span>
                    </button>
                  )}
                </div>
              </div>

              {/* Background Job Live Progress Banner */}
              {isJobRunning && (
                <div
                  className={`rounded-xl p-4 space-y-2.5 border ${
                    activeJob.status === 'cancel_requested'
                      ? 'bg-orange-950/40 border-orange-700/60'
                      : 'bg-sky-950/40 border-sky-700/60'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span
                      className={`font-bold flex items-center gap-2 ${
                        activeJob.status === 'cancel_requested'
                          ? 'text-orange-200'
                          : 'text-sky-200'
                      }`}
                    >
                      <Loader2
                        className={`w-4 h-4 animate-spin ${
                          activeJob.status === 'cancel_requested'
                            ? 'text-orange-400'
                            : 'text-sky-400'
                        }`}
                      />
                      {formatProcessingStageLabel(activeJob.currentStage)}
                    </span>
                    <span
                      className={`font-mono font-bold ${
                        activeJob.status === 'cancel_requested'
                          ? 'text-orange-300'
                          : 'text-sky-300'
                      }`}
                    >
                      {activeJob.progressPercent}% ({activeJob.framesProcessed}/
                      {activeJob.sampledFramesCount} frames)
                    </span>
                  </div>
                  <div className="w-full h-2.5 rounded-full bg-slate-900 overflow-hidden">
                    <div
                      className={`h-full transition-all duration-300 ${
                        activeJob.status === 'cancel_requested'
                          ? 'bg-orange-500'
                          : 'bg-sky-500'
                      }`}
                      style={{ width: `${Math.max(4, activeJob.progressPercent)}%` }}
                    />
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                    <span>
                      {activeJob.status === 'cancel_requested'
                        ? 'Stopping active worker & FFmpeg subprocesses and cleaning temporary files...'
                        : 'Processing runs in a bounded background worker with live heartbeats and timeout protection.'}
                    </span>
                    <span className="font-mono text-slate-400">
                      Attempt #{activeJob.executionAttempt || 1} • Updated{' '}
                      {formatCreatedAt(
                        activeJob.lastHeartbeatAt ||
                          activeJob.lastProgressAt ||
                          activeJob.updatedAt
                      )}
                    </span>
                  </div>
                </div>
              )}

              {/* Cancelled Status Banner */}
              {activeJob.status === 'cancelled' && (
                <div className="bg-slate-950/70 border border-slate-700 rounded-xl p-4 space-y-1.5 text-xs">
                  <div className="font-bold text-slate-200 flex items-center gap-2">
                    <Ban className="w-4 h-4 text-slate-400" />
                    <span>Video Processing Cancelled</span>
                  </div>
                  <p className="text-slate-300 text-[11px]">
                    {activeJob.cancellationReason || 'Cancelled by user.'}{' '}
                    {activeJob.cancelledAt
                      ? `Stopped at ${formatCreatedAt(activeJob.cancelledAt)}.`
                      : ''}
                  </p>
                  <p className="text-slate-400 text-[11px]">
                    Temporary render artifacts were cleaned up. Original video remains available if you want to retry processing.
                  </p>
                </div>
              )}

              {/* Failure Diagnostic Banner */}
              {activeJob.status === 'failed' && (
                <div className="bg-red-950/50 border border-red-700/60 rounded-xl p-4 space-y-1.5 text-xs">
                  <div className="font-bold text-red-300 flex items-center gap-2">
                    <AlertTriangle className="w-4 h-4 text-red-400" />
                    <span>Video Processing Failed</span>
                  </div>
                  <p className="text-red-200/90 font-mono text-[11px]">
                    {activeJob.errorMessage || 'An unexpected error occurred during video analysis.'}
                  </p>
                </div>
              )}

              {/* Authenticated Video Player */}
              <div className="space-y-2">
                <AuthVideo
                  ref={videoPlayerRef}
                  src={activeVideoSrc}
                  posterUrl={activeJob.thumbnailUrl}
                  downloadFilename={
                    videoVariant === 'processed' && activeJob.processedVideoReady
                      ? `annotated_${activeJob.sourceFilename.replace(/\.[^.]+$/, '')}.mp4`
                      : activeJob.sourceFilename
                  }
                  onTimeUpdateSeconds={setCurrentPlaySeconds}
                  className="max-h-[420px]"
                />
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400 px-1">
                  <span className="font-mono">
                    Playhead: <strong className="text-slate-200">{formatVideoTimestamp(currentPlaySeconds)}</strong> /{' '}
                    {formatVideoDuration(activeJob.durationSeconds)}
                  </span>
                  <span className="font-mono">
                    {videoVariant === 'processed' && activeJob.processedVideoReady
                      ? 'Showing annotated output with bounding boxes & ByteTrack IDs'
                      : 'Showing original uploaded footage'}
                  </span>
                </div>
              </div>

              {/* Metadata & Performance KPI Grid */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Unique Animals
                  </div>
                  <div className="text-xl font-black text-emerald-400 mt-0.5">
                    {activeJob.uniqueAnimalsCount}
                  </div>
                  <div className="text-[10px] text-slate-500 font-mono">
                    ByteTrack deduplicated
                  </div>
                </div>

                <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Timestamp Events
                  </div>
                  <div className="text-xl font-black text-white mt-0.5">
                    {activeJob.totalDetectionEvents}
                  </div>
                  <div className="text-[10px] text-slate-500 font-mono">
                    Across {activeJob.sampledFramesCount} sampled frames
                  </div>
                </div>

                <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Primary Taxon
                  </div>
                  <div className="text-sm font-black text-white mt-1 truncate">
                    {activeJob.primarySpecies || 'None detected'}
                  </div>
                  <div className="text-[10px] text-emerald-300 font-mono tabular-nums">
                    {activeJob.primaryConfidence != null
                      ? `${Math.round(activeJob.primaryConfidence * 100)}% peak conf`
                      : '—'}
                    {activeJob.primaryTaxonomicRank
                      ? ` · ${formatTaxonomicRankLabel(activeJob.primaryTaxonomicRank)}`
                      : ''}
                  </div>
                  {activeJob.primaryHierarchy && (
                    <div className="text-[10px] font-mono text-slate-500 truncate mt-0.5">
                      {formatTaxonomicBreadcrumb(
                        activeJob.primaryHierarchy,
                        activeJob.primaryTaxonomicRank
                      )}
                    </div>
                  )}
                </div>

                <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                    Processing Time
                  </div>
                  <div className="text-xl font-black text-sky-300 mt-0.5">
                    {activeJob.processingDurationMs > 0
                      ? `${(activeJob.processingDurationMs / 1000).toFixed(1)}s`
                      : '—'}
                  </div>
                  <div className="text-[10px] text-slate-500 font-mono truncate">
                    {activeJob.storageBackend.toUpperCase()} storage
                  </div>
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {/* Species Summary & Unique Tracked Animals (Visible when active job completed) */}
      {activeJob && activeJob.status === 'completed' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* Species-Wise Deduplicated Summary */}
          <div className="lg:col-span-6 bg-slate-900/80 border border-slate-800 rounded-2xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-black text-white flex items-center gap-2">
                <Layers className="w-4 h-4 text-emerald-400" />
                <span>Species-Wise Summary</span>
              </h3>
              <span className="text-[11px] font-mono text-slate-400">
                {activeJob.speciesSummary.length} species detected
              </span>
            </div>

            {activeJob.speciesSummary.length === 0 ? (
              <div className="text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-xl p-4">
                No wildlife animals were detected in the sampled frames of this video.
              </div>
            ) : (
              <div className="space-y-2.5">
                {activeJob.speciesSummary.map((sp) => {
                  const statusMeta = sp.classificationStatus
                    ? getClassificationStatusMeta(sp.classificationStatus)
                    : null;
                  const crumb = formatTaxonomicBreadcrumb(sp.taxonomicHierarchy, sp.taxonomicRank);
                  return (
                    <div
                      key={sp.speciesLabel}
                      className="bg-slate-950/75 border border-slate-800 rounded-xl p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                          <span className="text-sm font-bold text-white">{sp.speciesLabel}</span>
                          {sp.scientificName && (
                            <span className="text-[11px] italic text-slate-400">
                              ({sp.scientificName})
                            </span>
                          )}
                          {(sp.taxonomicRank || statusMeta) && (
                            <span className="text-[10px] font-mono text-slate-400">
                              · {formatTaxonomicRankLabel(sp.taxonomicRank)}
                              {statusMeta && (
                                <span className={`ml-1.5 ${statusMeta.textClass}`}>
                                  · {statusMeta.label}
                                </span>
                              )}
                            </span>
                          )}
                        </div>
                        {crumb && (
                          <div className="text-[10px] font-mono text-slate-500 truncate">
                            {crumb}
                          </div>
                        )}
                        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400 font-mono tabular-nums">
                          <span>
                            Avg conf: <strong className="text-emerald-300">{Math.round(sp.avgConfidence * 100)}%</strong>
                          </span>
                          <span>
                            Peak: <strong className="text-white">{Math.round(sp.maxConfidence * 100)}%</strong>
                          </span>
                          <span>
                            Window: {formatVideoTimestamp(sp.firstSeenSeconds)} – {formatVideoTimestamp(sp.lastSeenSeconds)}
                          </span>
                        </div>
                      </div>

                      <div className="flex items-center gap-3 shrink-0">
                        <div className="text-right tabular-nums">
                          <div className="text-lg font-black text-emerald-400 leading-none">
                            {sp.uniqueCount}
                          </div>
                          <div className="text-[10px] text-slate-400 font-mono mt-0.5">
                            unique ({sp.totalAppearances} frames)
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            setEventSpeciesFilter(sp.speciesLabel);
                            setEventTrackFilter('All');
                            setEventsPage(1);
                            handleSeekToSeconds(sp.firstSeenSeconds);
                          }}
                          className="px-2.5 py-1.5 rounded-lg bg-slate-900 hover:bg-emerald-950 border border-slate-700 hover:border-emerald-600 text-[11px] font-semibold text-slate-200 transition inline-flex items-center gap-1 shrink-0"
                          title="Seek to first sighting and filter events"
                        >
                          <Play className="w-3 h-3 text-emerald-400" />
                          <span>Inspect</span>
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Unique ByteTrack Animal Tracks */}
          <div className="lg:col-span-6 bg-slate-900/80 border border-slate-800 rounded-2xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-black text-white flex items-center gap-2">
                <Target className="w-4 h-4 text-sky-400" />
                <span>Tracked Animals (ByteTrack &amp; Permanent IDs)</span>
              </h3>
              <span className="text-[11px] font-mono text-slate-400">
                {activeJob.tracksSummary.length} stable tracks
              </span>
            </div>

            {activeJob.tracksSummary.length === 0 ? (
              <div className="text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-xl p-4">
                No tracked targets recorded for this video.
              </div>
            ) : (
              <div className="space-y-2.5 max-h-[340px] overflow-y-auto pr-1">
                {activeJob.tracksSummary.map((track) => {
                  const colorClass = TRACK_COLORS[(track.trackId - 1) % TRACK_COLORS.length];
                  const reidBadge = track.reidDecision
                    ? formatReidDecisionBadge({
                        decision: track.reidDecision,
                        reviewStatus: track.reidReviewStatus,
                        animalCode: track.animalCode,
                        similarityScore: track.reidSimilarityScore,
                      })
                    : null;
                  const statusMeta = getClassificationStatusMeta(
                    track.classificationStatus || (track.needsReview ? 'needs_review' : 'species_confirmed')
                  );
                  const uncertaintyNote = formatUncertaintyReason(
                    track.uncertaintyReason,
                    track.originalPrediction,
                    null
                  );
                  const trackConf = formatSeparatedConfidences(
                    track.detectorConfidence,
                    track.classificationConfidence,
                    track.avgConfidence
                  );
                  return (
                    <div
                      key={track.trackId}
                      className="bg-slate-950/75 border border-slate-800 rounded-xl p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
                    >
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`px-2 py-0.5 rounded-md border text-[11px] font-mono font-bold ${colorClass}`}
                            title="Temporary ByteTrack video track ID"
                          >
                            Track #{track.trackId}
                          </span>
                          {track.animalCode && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-sky-700/80 bg-sky-950/70 text-[11px] font-mono font-black text-sky-200">
                              <Fingerprint className="w-3 h-3 text-sky-400" />
                              {track.animalCode}
                            </span>
                          )}
                          <span className="text-xs font-bold text-white">{track.speciesLabel}</span>
                          {track.scientificName && (
                            <span className="text-[11px] italic text-slate-400">{track.scientificName}</span>
                          )}
                        </div>
                        <div className="text-[10px] font-mono text-slate-400">
                          {formatTaxonomicRankLabel(track.taxonomicRank)} ·{' '}
                          <span className={statusMeta.textClass}>{statusMeta.label}</span>
                          {reidBadge ? ` · ${reidBadge.label}` : ''}
                          {reidBadge?.similarityText ? ` (${reidBadge.similarityText})` : ''}
                        </div>
                        {uncertaintyNote && (
                          <div className="text-[10px] text-amber-300/90 leading-snug">
                            {uncertaintyNote}
                          </div>
                        )}
                        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400 font-mono tabular-nums">
                          <span>
                            Visible: {formatVideoTimestamp(track.firstSeenSeconds)} → {formatVideoTimestamp(track.lastSeenSeconds)}
                          </span>
                          <span>{track.frameCount} frames</span>
                          <span>
                            Species {trackConf.speciesText}
                            {track.detectorConfidence != null ? ` · Det ${trackConf.detectorText}` : ''}
                          </span>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 shrink-0 self-start sm:self-center">
                        {track.animalIdentityId && onOpenAnimalProfile && (
                          <button
                            type="button"
                            onClick={() => onOpenAnimalProfile(track.animalIdentityId!)}
                            className="px-2.5 py-1.5 rounded-lg bg-sky-950/70 hover:bg-sky-900 border border-sky-700/70 text-[11px] font-semibold text-sky-200 transition inline-flex items-center gap-1"
                          >
                            <ExternalLink className="w-3 h-3" />
                            <span>Open Profile</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setEventTrackFilter(String(track.trackId));
                            setEventSpeciesFilter('All');
                            setEventsPage(1);
                            handleSeekToSeconds(track.bestTimestampSeconds);
                          }}
                          className="px-2.5 py-1.5 rounded-lg bg-slate-900 hover:bg-sky-950 border border-slate-700 hover:border-sky-600 text-[11px] font-semibold text-slate-200 transition inline-flex items-center gap-1.5"
                        >
                          <Play className="w-3 h-3 text-sky-400" />
                          <span>Best @ {formatVideoTimestamp(track.bestTimestampSeconds)}</span>
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Timestamp-Wise Detection Events Table */}
      {activeJob && activeJob.status === 'completed' && (
        <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-5 space-y-4">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-black text-white flex items-center gap-2">
                <Clock className="w-4 h-4 text-emerald-400" />
                <span>Timestamp-Wise Detection Timeline</span>
              </h3>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Click any timestamp to jump the annotated video player directly to that frame.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter timeline by species"
                value={eventSpeciesFilter}
                onChange={(e) => {
                  setEventSpeciesFilter(e.target.value);
                  setEventsPage(1);
                }}
                className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-200"
              >
                <option value="All">All Species</option>
                {availableSpeciesOptions.map((sp) => (
                  <option key={sp} value={sp}>
                    {sp}
                  </option>
                ))}
              </select>

              <select
                aria-label="Filter timeline by track ID"
                value={eventTrackFilter}
                onChange={(e) => {
                  setEventTrackFilter(e.target.value);
                  setEventsPage(1);
                }}
                className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-200"
              >
                <option value="All">All Tracks</option>
                {availableTrackOptions.map((tr) => (
                  <option key={tr.trackId} value={String(tr.trackId)}>
                    Track #{tr.trackId} — {tr.speciesLabel}
                  </option>
                ))}
              </select>

              {(eventSpeciesFilter !== 'All' || eventTrackFilter !== 'All') && (
                <button
                  type="button"
                  onClick={() => {
                    setEventSpeciesFilter('All');
                    setEventTrackFilter('All');
                    setEventsPage(1);
                  }}
                  className="px-2.5 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 font-semibold"
                >
                  Reset Filters
                </button>
              )}
            </div>
          </div>

          <div className="overflow-x-auto border border-slate-800 rounded-xl">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/90 text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="px-3.5 py-2.5">Timestamp</th>
                  <th className="px-3.5 py-2.5">Track ID</th>
                  <th className="px-3.5 py-2.5">Animal ID</th>
                  <th className="px-3.5 py-2.5">Species</th>
                  <th className="px-3.5 py-2.5">Species Conf</th>
                  <th className="px-3.5 py-2.5">Detector Conf</th>
                  <th className="px-3.5 py-2.5">Frame</th>
                  <th className="px-3.5 py-2.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {eventsLoading ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-slate-400">
                      <Loader2 className="w-4 h-4 animate-spin inline mr-2" />
                      Loading timestamped detections...
                    </td>
                  </tr>
                ) : events.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-slate-400">
                      No detection events match the current filter.
                    </td>
                  </tr>
                ) : (
                  events.map((ev) => {
                    const colorClass = TRACK_COLORS[(ev.trackId - 1) % TRACK_COLORS.length];
                    const evConf = formatSeparatedConfidences(
                      ev.detectorConfidence,
                      ev.classificationConfidence,
                      ev.speciesConfidence
                    );
                    const evStatus = ev.classificationStatus
                      ? getClassificationStatusMeta(ev.classificationStatus)
                      : null;
                    return (
                      <tr
                        key={ev.id}
                        className="hover:bg-slate-800/40 transition"
                      >
                        <td className="px-3.5 py-2.5 font-mono font-bold text-emerald-300 whitespace-nowrap tabular-nums">
                          <button
                            type="button"
                            onClick={() => handleSeekToSeconds(ev.timestampSeconds)}
                            className="inline-flex items-center gap-1.5 hover:underline"
                          >
                            <Play className="w-3 h-3" />
                            <span>{formatVideoTimestamp(ev.timestampSeconds)}</span>
                          </button>
                        </td>
                        <td className="px-3.5 py-2.5 whitespace-nowrap">
                          <span
                            className={`px-2 py-0.5 rounded border text-[11px] font-mono font-bold ${colorClass}`}
                          >
                            #{ev.trackId}
                          </span>
                          {ev.isTrackFirstSeen && (
                            <span className="ml-1.5 text-[10px] font-mono text-emerald-400">
                              NEW
                            </span>
                          )}
                        </td>
                        <td className="px-3.5 py-2.5 whitespace-nowrap">
                          {ev.animalCode ? (
                            ev.animalIdentityId && onOpenAnimalProfile ? (
                              <button
                                type="button"
                                onClick={() => onOpenAnimalProfile(ev.animalIdentityId!)}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-sky-700/70 bg-sky-950/70 hover:bg-sky-900 text-[11px] font-mono font-bold text-sky-200 transition"
                              >
                                <Fingerprint className="w-3 h-3 text-sky-400" />
                                <span>{ev.animalCode}</span>
                              </button>
                            ) : (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-sky-700/70 bg-sky-950/70 text-[11px] font-mono font-bold text-sky-200">
                                {ev.animalCode}
                              </span>
                            )
                          ) : (
                            <span className="text-[10px] font-mono text-slate-500">
                              {ev.reidDecision === 'needs_review' ? 'Pending Review' : '—'}
                            </span>
                          )}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <div className="font-semibold text-white">{ev.speciesLabel}</div>
                          <div className="text-[10px] text-slate-400">
                            {ev.scientificName && <span className="italic">{ev.scientificName}</span>}
                            {ev.scientificName && (ev.taxonomicRank || evStatus) ? ' · ' : ''}
                            {ev.taxonomicRank && (
                              <span className="font-mono">{formatTaxonomicRankLabel(ev.taxonomicRank)}</span>
                            )}
                            {evStatus && (
                              <span className={`font-mono ml-1 ${evStatus.textClass}`}>
                                · {evStatus.label}
                              </span>
                            )}
                          </div>
                        </td>
                        <td
                          className={`px-3.5 py-2.5 font-mono whitespace-nowrap tabular-nums ${
                            evConf.hasClassifierScore ? 'text-slate-200' : 'text-amber-300'
                          }`}
                        >
                          {evConf.speciesText}
                        </td>
                        <td className="px-3.5 py-2.5 font-mono text-slate-400 whitespace-nowrap tabular-nums">
                          {evConf.detectorText}
                        </td>
                        <td className="px-3.5 py-2.5 font-mono text-slate-400 whitespace-nowrap tabular-nums">
                          #{ev.frameIndex}
                        </td>
                        <td className="px-3.5 py-2.5 text-right whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => handleSeekToSeconds(ev.timestampSeconds)}
                            className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-emerald-900/70 text-[11px] font-semibold text-slate-200 transition"
                          >
                            Seek
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {eventsTotalPages > 1 && (
            <div className="flex items-center justify-between text-xs text-slate-400 pt-1">
              <span>
                Showing page {eventsPage} of {eventsTotalPages} ({eventsTotal} events)
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={eventsPage <= 1}
                  onClick={() => setEventsPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 disabled:opacity-40 text-slate-200"
                >
                  <ChevronLeft className="w-3.5 h-3.5" />
                  Prev
                </button>
                <button
                  type="button"
                  disabled={eventsPage >= eventsTotalPages}
                  onClick={() => setEventsPage((p) => Math.min(eventsTotalPages, p + 1))}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 disabled:opacity-40 text-slate-200"
                >
                  Next
                  <ChevronRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Recent Video Detection Jobs History */}
      <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-5 space-y-4">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-black text-white flex items-center gap-2">
              <Video className="w-4 h-4 text-emerald-400" />
              <span>Video Analysis History ({jobsTotal})</span>
            </h3>
            <p className="text-[11px] text-slate-400 mt-0.5">
              Select any previous video job to replay its annotated output or review species counts.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={historySearch}
                onChange={(e) => {
                  setHistorySearch(e.target.value);
                  setJobsPage(1);
                }}
                placeholder="Search filename, species..."
                className="bg-slate-950 border border-slate-700 rounded-xl pl-8 pr-3 py-1.5 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 w-48"
              />
            </div>

            <select
              aria-label="Filter video history by status"
              value={historyStatusFilter}
              onChange={(e) => {
                setHistoryStatusFilter(e.target.value);
                setJobsPage(1);
              }}
              className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-200"
            >
              <option value="All">All Statuses</option>
              <option value="completed">Completed</option>
              <option value="processing">Processing</option>
              <option value="queued">Queued</option>
              <option value="cancel_requested">Cancelling</option>
              <option value="cancelled">Cancelled</option>
              <option value="failed">Failed</option>
            </select>

            <button
              type="button"
              onClick={() => void fetchJobs(false, undefined, true)}
              disabled={jobsLoading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-950 hover:bg-slate-800 border border-slate-700 text-xs font-semibold text-slate-200 transition"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${jobsLoading ? 'animate-spin' : ''}`} />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        {jobsError && (
          <div className="text-xs text-red-300 bg-red-950/60 border border-red-800/70 rounded-xl px-3.5 py-2.5">
            {jobsError}
          </div>
        )}

        {jobsLoading && jobs.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400">
            <Loader2 className="w-4 h-4 animate-spin inline mr-2" />
            Loading video jobs...
          </div>
        ) : jobs.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400 bg-slate-950/50 border border-slate-800 rounded-xl">
            No uploaded video detection jobs found yet.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {jobs.map((job) => {
              const badge = getVideoStatusBadge(job.status);
              const isSelected = activeJob?.id === job.id;
              return (
                <div
                  key={job.id}
                  className={`rounded-xl border p-3.5 transition flex items-start gap-3 ${
                    isSelected
                      ? 'bg-emerald-950/30 border-emerald-600/80'
                      : 'bg-slate-950/70 border-slate-800 hover:border-slate-700'
                  }`}
                >
                  {/* Thumbnail */}
                  <button
                    type="button"
                    onClick={() => handleSelectHistoryJob(job)}
                    className="w-24 h-16 rounded-lg overflow-hidden bg-slate-900 border border-slate-800 shrink-0 relative group"
                    aria-label={`Inspect ${job.sourceFilename}`}
                  >
                    {job.thumbnailUrl ? (
                      <AuthImage
                        src={job.thumbnailUrl}
                        alt={job.sourceFilename}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-slate-600">
                        <Film className="w-5 h-5" />
                      </div>
                    )}
                    <span className="absolute bottom-1 right-1 px-1 py-0.5 rounded bg-black/80 text-[9px] font-mono text-white">
                      {formatVideoDuration(job.durationSeconds)}
                    </span>
                  </button>

                  {/* Details */}
                  <div className="flex-1 min-w-0 space-y-1">
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => handleSelectHistoryJob(job)}
                        className="text-xs font-bold text-white hover:text-emerald-300 truncate text-left"
                      >
                        {job.sourceFilename}
                      </button>
                      <span
                        className={`px-1.5 py-0.5 rounded border text-[10px] font-bold shrink-0 ${badge.classes}`}
                      >
                        {badge.label}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400 font-mono">
                      {isActiveVideoJobStatus(job.status) ? (
                        <span className="text-sky-300 truncate">
                          {job.progressPercent}% • {formatProcessingStageLabel(job.currentStage)}
                        </span>
                      ) : (
                        <>
                          <span>
                            {job.uniqueAnimalsCount} unique • {job.totalDetectionEvents} events
                          </span>
                          {job.primarySpecies && (
                            <span className="text-emerald-300 truncate max-w-[160px]">
                              {job.primarySpecies}
                            </span>
                          )}
                        </>
                      )}
                    </div>

                    {isActiveVideoJobStatus(job.status) && (
                      <div className="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden">
                        <div
                          className={`h-full transition-all duration-300 ${
                            job.status === 'cancel_requested' ? 'bg-orange-500' : 'bg-sky-500'
                          }`}
                          style={{ width: `${Math.max(4, job.progressPercent)}%` }}
                        />
                      </div>
                    )}

                    <div className="flex items-center justify-between gap-2 pt-1">
                      <span className="text-[10px] text-slate-500 font-mono">
                        {formatCreatedAt(job.createdAt)}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => handleSelectHistoryJob(job)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-[10px] font-semibold text-slate-200"
                        >
                          <Eye className="w-3 h-3" />
                          <span>Inspect</span>
                        </button>
                        {canCancelVideoJob(job) && !cancellingJobIds[job.id] && (
                          <button
                            type="button"
                            onClick={() => setCancelTarget(job)}
                            data-testid={`cancel-video-job-${job.id}`}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-red-950/80 hover:bg-red-900 border border-red-700/70 text-[10px] font-semibold text-red-200"
                          >
                            <StopCircle className="w-3 h-3" />
                            <span>Cancel</span>
                          </button>
                        )}
                        {(job.status === 'cancel_requested' || cancellingJobIds[job.id]) && (
                          <button
                            type="button"
                            disabled
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-orange-950/80 border border-orange-700/70 text-[10px] font-semibold text-orange-200 cursor-not-allowed"
                          >
                            <Loader2 className="w-3 h-3 animate-spin" />
                            <span>Cancelling</span>
                          </button>
                        )}
                        {canRetryVideoJob(job) && canUpload && (
                          <button
                            type="button"
                            disabled={isRetrying}
                            onClick={() => void handleRetryJob(job)}
                            data-testid={`retry-video-job-${job.id}`}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-amber-950/80 hover:bg-amber-900 disabled:opacity-50 border border-amber-700/70 text-[10px] font-semibold text-amber-200"
                          >
                            <RotateCcw className="w-3 h-3" />
                            <span>Retry</span>
                          </button>
                        )}
                        {job.canDelete && (() => {
                          const deletable = isVideoJobDeletable(job);
                          const disabledReason = getVideoJobDeleteDisabledReason(job);
                          return (
                            <button
                              type="button"
                              disabled={!deletable}
                              onClick={() => deletable && setDeleteTarget(job)}
                              title={disabledReason || `Permanently delete ${job.sourceFilename}`}
                              aria-label={`Delete ${job.sourceFilename}`}
                              data-testid={`delete-video-job-${job.id}`}
                              className="p-1 rounded-lg bg-slate-900 hover:bg-red-950 border border-slate-700 hover:border-red-700 text-slate-400 hover:text-red-300 disabled:opacity-40 disabled:cursor-not-allowed transition"
                            >
                              <Trash2 className="w-3 h-3" />
                            </button>
                          );
                        })()}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {jobsTotalPages > 1 && (
          <div className="flex items-center justify-between text-xs text-slate-400 pt-1">
            <span>
              Page {jobsPage} of {jobsTotalPages}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={jobsPage <= 1}
                onClick={() => setJobsPage((p) => Math.max(1, p - 1))}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 disabled:opacity-40 text-slate-200"
              >
                <ChevronLeft className="w-3.5 h-3.5" />
                Prev
              </button>
              <button
                type="button"
                disabled={jobsPage >= jobsTotalPages}
                onClick={() => setJobsPage((p) => Math.min(jobsTotalPages, p + 1))}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 disabled:opacity-40 text-slate-200"
              >
                Next
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Cancel Processing Confirmation Modal */}
      {cancelTarget && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="cancel-video-modal-title"
          data-testid="cancel-video-modal"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-start gap-3">
              <div className="w-9 h-9 rounded-xl bg-orange-950 border border-orange-800 flex items-center justify-center text-orange-400 shrink-0">
                <StopCircle className="w-4 h-4" />
              </div>
              <div className="space-y-1">
                <h3 id="cancel-video-modal-title" className="text-sm font-black text-white">
                  Cancel Video Processing?
                </h3>
                <p className="text-xs text-slate-400 leading-relaxed">
                  Stop active processing for{' '}
                  <strong className="text-slate-200">{cancelTarget.sourceFilename}</strong> (currently{' '}
                  {cancelTarget.progressPercent}% — {formatProcessingStageLabel(cancelTarget.currentStage)})?
                </p>
              </div>
            </div>
            <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3 text-xs text-slate-300 leading-relaxed">
              The background worker and any active FFmpeg rendering subprocess for this job will be terminated cleanly. Partial temporary outputs will be deleted, while your original upload remains available for retry.
            </div>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={Boolean(cancellingJobIds[cancelTarget.id])}
                onClick={() => setCancelTarget(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Keep Processing
              </button>
              <button
                type="button"
                disabled={Boolean(cancellingJobIds[cancelTarget.id])}
                onClick={() => void handleConfirmCancelJob()}
                data-testid="confirm-cancel-video-button"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-60 text-xs font-bold text-white"
              >
                {cancellingJobIds[cancelTarget.id] && (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                )}
                <span>Confirm Cancel</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {deleteTarget && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-video-modal-title"
          data-testid="delete-video-modal"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-start gap-3">
              <div className="w-9 h-9 rounded-xl bg-red-950 border border-red-800 flex items-center justify-center text-red-400 shrink-0">
                <Trash2 className="w-4 h-4" />
              </div>
              <div className="space-y-1">
                <h3 id="delete-video-modal-title" className="text-sm font-black text-white">
                  Permanently Delete Video Detection?
                </h3>
                <p className="text-xs text-slate-400 leading-relaxed">
                  This permanently deletes <strong className="text-slate-200">{deleteTarget.sourceFilename}</strong>, its associated video detection events, and unused original, processed, thumbnail, and crop files from storage.
                </p>
              </div>
            </div>
            <div className="bg-emerald-950/30 border border-emerald-800/50 rounded-xl p-3 text-xs text-emerald-200/90 leading-relaxed">
              Unified animal identities, linked sightings, alerts, compliance audit logs, and any shared media assets referenced elsewhere will be preserved.
            </div>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={isDeleting}
                onClick={() => setDeleteTarget(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={handleConfirmDelete}
                data-testid="confirm-delete-video-button"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 text-xs font-bold text-white"
              >
                {isDeleting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Delete Permanently</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
