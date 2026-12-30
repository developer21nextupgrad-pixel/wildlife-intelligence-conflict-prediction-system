import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CctvCameraCreateInput,
  CctvCameraRecord,
  CctvCameraUpdateInput,
  CctvConnectionTestResult,
  CctvDetectionEventRecord,
  VillageRiskProfile,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import {
  classifyApiError,
  computeRateLimitBackoffSeconds,
} from '../utils/requestCoordinator';
import {
  AuthenticatedUserProfile,
  canManageAdmin,
  hasMinimumRole,
} from '../utils/authStorage';
import { getCctvConnectionBadge } from '../utils/cctvHelpers';
import {
  formatSeparatedConfidences,
  formatTaxonomicBreadcrumb,
  formatTaxonomicRankLabel,
  formatUncertaintyReason,
  getClassificationStatusMeta,
} from '../utils/taxonomyHelpers';
import { AuthCctvPreview } from './AuthCctvPreview';
import { AuthImage } from './AuthImage';
import { CctvCameraModal } from './CctvCameraModal';
import {
  Activity,
  AlertTriangle,
  BellRing,
  Camera,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Edit3,
  ExternalLink,
  Fingerprint,
  Loader2,
  MapPin,
  Play,
  Plus,
  Power,
  Radio,
  RefreshCw,
  Search,
  ShieldCheck,
  Square,
  Trash2,
  Wifi,
  X,
} from 'lucide-react';

interface LiveCctvTabProps {
  currentUser?: AuthenticatedUserProfile | null;
  villages: VillageRiskProfile[];
  onDataIntegrated?: () => Promise<void> | void;
  onOpenAnimalProfile?: (animalId: string) => void;
}

function formatDateTime(value?: string | null): string {
  if (!value) return 'Never';
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return value;
  return dt.toLocaleString('en-IN', {
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

export const LiveCctvTab: React.FC<LiveCctvTabProps> = ({
  currentUser = null,
  villages,
  onDataIntegrated,
  onOpenAnimalProfile,
}) => {
  const isAdmin = canManageAdmin(currentUser);
  const canOperate = hasMinimumRole(currentUser, 'operator');

  const [cameras, setCameras] = useState<CctvCameraRecord[]>([]);
  const [activeWorkers, setActiveWorkers] = useState<number>(0);
  const [maxActiveCameras, setMaxActiveCameras] = useState<number>(4);
  const [workerMode, setWorkerMode] = useState<string>('embedded');
  const [isLoadingCameras, setIsLoadingCameras] = useState<boolean>(true);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Per-camera busy & test-connection states
  const [busyCameraIds, setBusyCameraIds] = useState<Record<string, boolean>>({});
  const [testResults, setTestResults] = useState<Record<string, CctvConnectionTestResult>>({});

  // Add/Edit & Delete modals
  const [isModalOpen, setIsModalOpen] = useState<boolean>(false);
  const [editingCamera, setEditingCamera] = useState<CctvCameraRecord | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<CctvCameraRecord | null>(null);
  const [isDeleting, setIsDeleting] = useState<boolean>(false);

  // Recent Live Detection Events Timeline
  const [events, setEvents] = useState<CctvDetectionEventRecord[]>([]);
  const [eventsTotal, setEventsTotal] = useState<number>(0);
  const [eventsPage, setEventsPage] = useState<number>(1);
  const [eventsTotalPages, setEventsTotalPages] = useState<number>(1);
  const [filterCameraId, setFilterCameraId] = useState<string>('');
  const [filterSpecies, setFilterSpecies] = useState<string>('');
  const [isLoadingEvents, setIsLoadingEvents] = useState<boolean>(true);
  const [selectedEvent, setSelectedEvent] = useState<CctvDetectionEventRecord | null>(null);

  const prevEventsTotalRef = useRef<number>(0);

  const fetchCameras = useCallback(async (silent = false) => {
    if (!silent) setIsLoadingCameras(true);
    try {
      const res = await apiBridge.getCctvCameras();
      setCameras(res.items);
      setActiveWorkers(res.activeWorkers);
      setMaxActiveCameras(res.maxActiveCameras);
      setWorkerMode(res.workerMode);
      setCameraError(null);
      return { ok: true as const };
    } catch (err) {
      const classified = classifyApiError(err);
      setCameraError(classified.userMessage);
      return {
        ok: false as const,
        rateLimited: classified.kind === 'rate_limit',
        retryAfterSeconds: classified.retryAfterSeconds,
      };
    } finally {
      if (!silent) setIsLoadingCameras(false);
    }
  }, []);

  const onDataIntegratedRef = useRef(onDataIntegrated);
  useEffect(() => {
    onDataIntegratedRef.current = onDataIntegrated;
  }, [onDataIntegrated]);

  const fetchEvents = useCallback(
    async (pageOverride?: number, silent = false) => {
      if (!silent) setIsLoadingEvents(true);
      try {
        const res = await apiBridge.getCctvEvents({
          cameraId: filterCameraId || undefined,
          species: filterSpecies || undefined,
          page: pageOverride ?? eventsPage,
          pageSize: 12,
        });
        setEvents(res.items);
        setEventsTotal(res.total);
        setEventsTotalPages(Math.max(1, res.totalPages));
        if (prevEventsTotalRef.current > 0 && res.total > prevEventsTotalRef.current) {
          onDataIntegratedRef.current?.();
        }
        prevEventsTotalRef.current = res.total;
        return { ok: true as const };
      } catch (err) {
        const classified = classifyApiError(err);
        if (classified.kind === 'rate_limit') {
          setCameraError(classified.userMessage);
          return {
            ok: false as const,
            rateLimited: true,
            retryAfterSeconds: classified.retryAfterSeconds,
          };
        }
        return { ok: false as const, rateLimited: false, retryAfterSeconds: null };
      } finally {
        if (!silent) setIsLoadingEvents(false);
      }
    },
    [filterCameraId, filterSpecies, eventsPage]
  );

  useEffect(() => {
    void fetchCameras(false);
  }, [fetchCameras]);

  useEffect(() => {
    void fetchEvents(undefined, false);
  }, [fetchEvents]);

  // Background status & timeline sync every 10 seconds while any camera is monitoring (429-aware)
  const anyMonitoring = useMemo(
    () => cameras.some((c) => c.monitoringDesired || c.workerAlive),
    [cameras]
  );

  useEffect(() => {
    if (!anyMonitoring) return;
    let cancelled = false;
    let timerId: number | null = null;
    let rateLimitHits = 0;

    const scheduleNext = (delayMs: number) => {
      if (cancelled) return;
      timerId = window.setTimeout(runPoll, delayMs);
    };

    const runPoll = async () => {
      if (cancelled) return;
      if (typeof document !== 'undefined' && document.hidden) {
        scheduleNext(15_000);
        return;
      }
      const [camRes, evtRes] = await Promise.all([
        fetchCameras(true),
        fetchEvents(undefined, true),
      ]);
      if (cancelled) return;
      if (
        (camRes && !camRes.ok && camRes.rateLimited) ||
        (evtRes && !evtRes.ok && evtRes.rateLimited)
      ) {
        rateLimitHits += 1;
        if (rateLimitHits <= 2) {
          const retrySec =
            (camRes && !camRes.ok ? camRes.retryAfterSeconds : null) ??
            (evtRes && !evtRes.ok ? evtRes.retryAfterSeconds : null);
          const waitSec = computeRateLimitBackoffSeconds(rateLimitHits, retrySec);
          scheduleNext(waitSec * 1000);
        }
        return;
      }
      rateLimitHits = 0;
      scheduleNext(10_000);
    };

    scheduleNext(10_000);
    return () => {
      cancelled = true;
      if (timerId) window.clearTimeout(timerId);
    };
  }, [anyMonitoring, fetchCameras, fetchEvents]);

  const setCameraBusy = (id: string, busy: boolean) => {
    setBusyCameraIds((prev) => ({ ...prev, [id]: busy }));
  };

  const handleCreateCamera = async (payload: CctvCameraCreateInput) => {
    const created = await apiBridge.createCctvCamera(payload);
    setNotice(
      `Registered CCTV camera ${created.cameraCode} (${created.name}). Credentials encrypted at rest.`
    );
    await fetchCameras(false);
  };

  const handleUpdateCamera = async (cameraId: string, payload: CctvCameraUpdateInput) => {
    const updated = await apiBridge.updateCctvCamera(cameraId, payload);
    setNotice(`Updated CCTV camera ${updated.cameraCode} (${updated.name}).`);
    await fetchCameras(false);
  };

  const handleStartMonitoring = async (cam: CctvCameraRecord) => {
    setCameraBusy(cam.id, true);
    setCameraError(null);
    try {
      await apiBridge.startCctvCamera(cam.id);
      setNotice(`Started real-time monitoring worker for ${cam.cameraCode} (${cam.name}).`);
      await fetchCameras(true);
    } catch (err) {
      setCameraError(err instanceof Error ? err.message : `Failed to start ${cam.cameraCode}.`);
    } finally {
      setCameraBusy(cam.id, false);
    }
  };

  const handleStopMonitoring = async (cam: CctvCameraRecord) => {
    setCameraBusy(cam.id, true);
    setCameraError(null);
    try {
      await apiBridge.stopCctvCamera(cam.id);
      setNotice(`Stopped live monitoring for ${cam.cameraCode} (${cam.name}).`);
      await fetchCameras(true);
    } catch (err) {
      setCameraError(err instanceof Error ? err.message : `Failed to stop ${cam.cameraCode}.`);
    } finally {
      setCameraBusy(cam.id, false);
    }
  };

  const handleToggleEnabled = async (cam: CctvCameraRecord) => {
    setCameraBusy(cam.id, true);
    setCameraError(null);
    try {
      const updated = await apiBridge.updateCctvCamera(cam.id, { enabled: !cam.enabled });
      setNotice(
        `${updated.cameraCode} is now ${updated.enabled ? 'enabled' : 'disabled'} for monitoring.`
      );
      await fetchCameras(true);
    } catch (err) {
      setCameraError(err instanceof Error ? err.message : `Failed to update ${cam.cameraCode}.`);
    } finally {
      setCameraBusy(cam.id, false);
    }
  };

  const handleTestConnection = async (cam: CctvCameraRecord) => {
    setCameraBusy(cam.id, true);
    setCameraError(null);
    try {
      const result = await apiBridge.testCctvCameraConnection(cam.id);
      setTestResults((prev) => ({ ...prev, [cam.id]: result }));
    } catch (err) {
      setTestResults((prev) => ({
        ...prev,
        [cam.id]: {
          cameraId: cam.id,
          reachable: false,
          latencyMs: 0,
          message: err instanceof Error ? err.message : 'Connection test failed.',
        },
      }));
    } finally {
      setCameraBusy(cam.id, false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setIsDeleting(true);
    try {
      await apiBridge.deleteCctvCamera(deleteTarget.id);
      setNotice(`Deleted CCTV camera ${deleteTarget.cameraCode} (${deleteTarget.name}).`);
      setDeleteTarget(null);
      await fetchCameras(false);
      await fetchEvents(1, true);
    } catch (err) {
      setCameraError(err instanceof Error ? err.message : 'Failed to delete CCTV camera.');
    } finally {
      setIsDeleting(false);
    }
  };

  const onlineCount = useMemo(
    () => cameras.filter((c) => c.connectionStatus === 'online').length,
    [cameras]
  );
  const offlineOrErrorCount = useMemo(
    () => cameras.filter((c) => c.connectionStatus === 'offline' || c.connectionStatus === 'error').length,
    [cameras]
  );
  const totalLiveDetections = useMemo(
    () => cameras.reduce((acc, c) => acc + c.totalDetectionsCount, 0),
    [cameras]
  );

  return (
    <div className="space-y-6">
      {/* Top Action & Worker Status Bar */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 bg-slate-900/90 border border-slate-800 rounded-2xl p-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-bold text-emerald-400">
              <Radio className="w-3.5 h-3.5" />
              Phase 2 Real-Time Live CCTV Monitoring
            </span>
            <span className="px-2 py-0.5 rounded-md bg-slate-950 border border-slate-700 text-[10px] font-mono text-slate-300">
              Worker Mode: {workerMode === 'external' ? 'Dedicated Worker Service' : 'Embedded Multi-Camera'}
            </span>
            <span className="px-2 py-0.5 rounded-md bg-slate-950 border border-slate-700 text-[10px] font-mono text-emerald-300">
              Active Capacity: {activeWorkers} / {maxActiveCameras} Cameras
            </span>
          </div>
          <p className="text-xs text-slate-400">
            Secure server-side RTSP ingestion with MegaDetector + SpeciesNet + ByteTrack deduplication. Sightings and configured Alert Rules trigger automatically; verified Conflict Incidents are never auto-created.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => {
              void apiBridge.withManualRefresh(async () => {
                await Promise.all([fetchCameras(false), fetchEvents(undefined, false)]);
              });
            }}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-slate-950 hover:bg-slate-800 border border-slate-700 text-xs font-semibold text-slate-200 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoadingCameras ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>

          {isAdmin && (
            <button
              type="button"
              onClick={() => {
                setEditingCamera(null);
                setIsModalOpen(true);
              }}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-xs font-bold text-white shadow transition"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Add CCTV Camera</span>
            </button>
          )}
        </div>
      </div>

      {/* Notices & Errors */}
      {notice && (
        <div className="flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-emerald-950/60 border border-emerald-700/70 text-xs text-emerald-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
            <span>{notice}</span>
          </div>
          <button
            type="button"
            onClick={() => setNotice(null)}
            aria-label="Dismiss notice"
            className="text-emerald-300 hover:text-white"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {cameraError && (
        <div className="flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-red-950/60 border border-red-700/70 text-xs text-red-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
            <span>{cameraError}</span>
          </div>
          <button
            type="button"
            onClick={() => setCameraError(null)}
            aria-label="Dismiss error"
            className="text-red-300 hover:text-white"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Summary KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div className="text-[11px] text-slate-400 font-medium">Registered Cameras</div>
          <div className="text-2xl font-black text-white mt-1 font-mono">{cameras.length}</div>
          <div className="text-[10px] text-slate-500 mt-0.5">
            {cameras.filter((c) => c.enabled).length} enabled
          </div>
        </div>
        <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div className="text-[11px] text-slate-400 font-medium">Online Streams</div>
          <div className="text-2xl font-black text-emerald-400 mt-1 font-mono">{onlineCount}</div>
          <div className="text-[10px] text-slate-500 mt-0.5">
            {activeWorkers} active worker{activeWorkers === 1 ? '' : 's'}
          </div>
        </div>
        <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div className="text-[11px] text-slate-400 font-medium">Offline / Error</div>
          <div className="text-2xl font-black text-amber-400 mt-1 font-mono">{offlineOrErrorCount}</div>
          <div className="text-[10px] text-slate-500 mt-0.5">Auto-reconnect protected</div>
        </div>
        <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div className="text-[11px] text-slate-400 font-medium">Live Detections Logged</div>
          <div className="text-2xl font-black text-sky-400 mt-1 font-mono">{totalLiveDetections}</div>
          <div className="text-[10px] text-slate-500 mt-0.5">Deduplicated ByteTrack events</div>
        </div>
      </div>

      {/* Camera Grid */}
      {isLoadingCameras ? (
        <div className="flex items-center justify-center py-12 bg-slate-900/60 border border-slate-800 rounded-2xl text-xs text-slate-400 gap-2">
          <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
          <span>Loading CCTV camera registry...</span>
        </div>
      ) : cameras.length === 0 ? (
        <div className="flex flex-col items-center justify-center text-center py-12 px-6 bg-slate-900/60 border border-dashed border-slate-700 rounded-2xl">
          <Camera className="w-10 h-10 text-slate-600 mb-3" />
          <h3 className="text-sm font-bold text-white">No Live CCTV Cameras Configured Yet</h3>
          <p className="text-xs text-slate-400 max-w-md mt-1">
            Register an RTSP or RTSPS wildlife perimeter camera to enable isolated real-time species detection, ByteTrack tracking, and automatic sighting/alert integration.
          </p>
          {isAdmin && (
            <button
              type="button"
              onClick={() => {
                setEditingCamera(null);
                setIsModalOpen(true);
              }}
              className="mt-4 inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-xs font-bold text-white transition"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Add First CCTV Camera</span>
            </button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {cameras.map((cam) => {
            const badge = getCctvConnectionBadge(cam.connectionStatus);
            const busy = Boolean(busyCameraIds[cam.id]);
            const testRes = testResults[cam.id];
            const isMonitoring = cam.monitoringDesired || cam.workerAlive;

            return (
              <div
                key={cam.id}
                className="bg-slate-900/90 border border-slate-800 rounded-2xl p-4 space-y-3.5 flex flex-col justify-between"
              >
                <div className="space-y-3">
                  {/* Card Header */}
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-sm font-bold text-white truncate">{cam.name}</h3>
                        <span className="px-2 py-0.5 rounded-md bg-slate-950 border border-slate-700 text-[10px] font-mono text-slate-300">
                          {cam.cameraCode}
                        </span>
                        {!cam.enabled && (
                          <span className="px-2 py-0.5 rounded-md bg-slate-800 text-[10px] font-semibold text-slate-400">
                            Disabled
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400 mt-1">
                        <span className="inline-flex items-center gap-1">
                          <MapPin className="w-3 h-3 text-emerald-400" />
                          {cam.locationName} · {cam.forestRange}
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">
                          {cam.latitude.toFixed(4)}, {cam.longitude.toFixed(4)}
                        </span>
                      </div>
                    </div>

                    <span
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] font-semibold shrink-0 ${badge.classes}`}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full ${badge.dotClass}`} />
                      {badge.label}
                    </span>
                  </div>

                  {/* Authenticated Live Preview */}
                  <AuthCctvPreview
                    previewUrl={cam.previewUrl}
                    cameraName={cam.name}
                    cameraCode={cam.cameraCode}
                    isMonitoring={isMonitoring}
                    connectionStatus={cam.connectionStatus}
                  />

                  {/* Telemetry & Detection Metadata */}
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-[11px]">
                    <div className="bg-slate-950/80 border border-slate-800/90 rounded-xl px-2.5 py-2">
                      <div className="text-[10px] text-slate-500">Latest Species</div>
                      <div className="font-bold text-emerald-300 truncate mt-0.5">
                        {cam.lastDetectedSpecies || 'None yet'}
                      </div>
                    </div>
                    <div className="bg-slate-950/80 border border-slate-800/90 rounded-xl px-2.5 py-2">
                      <div className="text-[10px] text-slate-500">Detections / Tracks</div>
                      <div className="font-mono font-bold text-white mt-0.5">
                        {cam.totalDetectionsCount} · {cam.activeTracksCount} active
                      </div>
                    </div>
                    <div className="bg-slate-950/80 border border-slate-800/90 rounded-xl px-2.5 py-2 col-span-2 sm:col-span-1">
                      <div className="text-[10px] text-slate-500">Last Detection</div>
                      <div className="font-mono text-slate-200 truncate mt-0.5">
                        {formatDateTime(cam.lastDetectionAt)}
                      </div>
                    </div>
                  </div>

                  {/* Masked Stream Hint & Connection Info */}
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400 bg-slate-950/60 border border-slate-800/80 rounded-xl px-3 py-2">
                    <span className="truncate">
                      Stream: {cam.maskedStreamHint} {cam.hasCredentials ? '(Encrypted Auth)' : ''}
                    </span>
                    <span>
                      Last Connected: {formatDateTime(cam.lastConnectedAt)}
                    </span>
                  </div>

                  {/* Connection Test Feedback */}
                  {testRes && (
                    <div
                      className={`text-[11px] px-3 py-2 rounded-xl border ${
                        testRes.reachable
                          ? 'bg-emerald-950/50 border-emerald-700/60 text-emerald-200'
                          : 'bg-amber-950/50 border-amber-700/60 text-amber-200'
                      }`}
                    >
                      <span className="font-semibold">
                        {testRes.reachable ? 'Reachable' : 'Unreachable'} ({testRes.latencyMs} ms):
                      </span>{' '}
                      {testRes.message}
                    </div>
                  )}

                  {/* Last Worker Error */}
                  {cam.lastError && (
                    <div className="text-[11px] px-3 py-2 rounded-xl bg-red-950/40 border border-red-800/60 text-red-200">
                      <span className="font-semibold">Worker Note:</span> {cam.lastError}
                    </div>
                  )}
                </div>

                {/* Controls Footer */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-slate-800">
                  <div className="flex flex-wrap items-center gap-2">
                    {canOperate && (
                      isMonitoring ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleStopMonitoring(cam)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-red-600/90 hover:bg-red-500 disabled:opacity-50 text-xs font-bold text-white transition"
                        >
                          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Square className="w-3 h-3" />}
                          <span>Stop Monitoring</span>
                        </button>
                      ) : (
                        <button
                          type="button"
                          disabled={busy || !cam.enabled}
                          onClick={() => handleStartMonitoring(cam)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-xs font-bold text-white transition"
                        >
                          {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                          <span>Start Live</span>
                        </button>
                      )
                    )}

                    {canOperate && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleTestConnection(cam)}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-slate-950 hover:bg-slate-800 border border-slate-700 text-xs font-semibold text-slate-200 transition"
                      >
                        <Wifi className="w-3.5 h-3.5 text-sky-400" />
                        <span>Test</span>
                      </button>
                    )}
                  </div>

                  {isAdmin && (
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleToggleEnabled(cam)}
                        title={cam.enabled ? 'Disable camera' : 'Enable camera'}
                        aria-label={cam.enabled ? `Disable ${cam.name}` : `Enable ${cam.name}`}
                        className={`p-1.5 rounded-lg border transition ${
                          cam.enabled
                            ? 'bg-emerald-950/60 border-emerald-700/70 text-emerald-300 hover:bg-emerald-900/60'
                            : 'bg-slate-950 border-slate-700 text-slate-400 hover:text-white'
                        }`}
                      >
                        <Power className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setEditingCamera(cam);
                          setIsModalOpen(true);
                        }}
                        title="Edit camera configuration"
                        aria-label={`Edit ${cam.name}`}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-slate-950 hover:bg-slate-800 border border-slate-700 text-xs font-semibold text-slate-200 hover:text-white transition"
                      >
                        <Edit3 className="w-3.5 h-3.5" />
                        <span>Edit Camera</span>
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setDeleteTarget(cam)}
                        title="Delete camera"
                        aria-label={`Delete ${cam.name}`}
                        className="p-1.5 rounded-lg bg-slate-950 hover:bg-red-950/70 border border-slate-700 hover:border-red-700/70 text-slate-400 hover:text-red-300 transition"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Recent Live Detection Events Timeline */}
      <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-4 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-white flex items-center gap-2">
              <Activity className="w-4 h-4 text-emerald-400" />
              <span>Recent Live CCTV Detection Timeline</span>
              <span className="text-xs font-mono text-slate-400">({eventsTotal})</span>
            </h2>
            <p className="text-[11px] text-slate-400 mt-0.5">
              Deduplicated real-time wildlife detections linked with GIS Sightings and Alert Rules.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Filter events by camera"
              value={filterCameraId}
              onChange={(e) => {
                setFilterCameraId(e.target.value);
                setEventsPage(1);
              }}
              className="px-3 py-1.5 rounded-xl bg-slate-950 border border-slate-700 text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
            >
              <option value="">All Cameras</option>
              {cameras.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.cameraCode} — {c.name}
                </option>
              ))}
            </select>

            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                aria-label="Filter events by species"
                value={filterSpecies}
                onChange={(e) => {
                  setFilterSpecies(e.target.value);
                  setEventsPage(1);
                }}
                placeholder="Filter species..."
                className="pl-8 pr-3 py-1.5 rounded-xl bg-slate-950 border border-slate-700 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 w-44"
              />
            </div>
          </div>
        </div>

        {isLoadingEvents ? (
          <div className="flex items-center justify-center py-8 text-xs text-slate-400 gap-2">
            <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
            <span>Loading live detection timeline...</span>
          </div>
        ) : events.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-500 bg-slate-950/50 rounded-xl border border-slate-800/80">
            No live CCTV wildlife detections logged for the current filter yet.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {events.map((ev) => {
              const evConf = formatSeparatedConfidences(
                ev.detectorConfidence,
                ev.classificationConfidence,
                ev.speciesConfidence
              );
              const statusMeta = ev.classificationStatus
                ? getClassificationStatusMeta(ev.classificationStatus)
                : null;
              return (
              <div
                key={ev.id}
                onClick={() => setSelectedEvent(ev)}
                className="cursor-pointer bg-slate-950/80 hover:bg-slate-950 border border-slate-800 hover:border-emerald-700/70 rounded-xl p-3 flex gap-3 transition"
              >
                <div className="w-24 h-20 rounded-lg overflow-hidden bg-slate-900 border border-slate-800 shrink-0">
                  {ev.snapshotUrl ? (
                    <AuthImage
                      src={ev.snapshotUrl}
                      alt={`${ev.speciesLabel} snapshot from ${ev.cameraCode || 'CCTV'}`}
                      className="w-full h-full object-cover"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-[10px] text-slate-500">
                      No Snapshot
                    </div>
                  )}
                </div>

                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-xs font-bold text-white truncate">
                      {ev.speciesLabel}
                    </span>
                    <span
                      className={`text-[10px] font-mono font-bold shrink-0 tabular-nums ${
                        evConf.hasClassifierScore ? 'text-emerald-300' : 'text-amber-300'
                      }`}
                    >
                      {evConf.hasClassifierScore ? evConf.speciesText : `Det ${evConf.detectorText}`}
                    </span>
                  </div>

                  {(ev.scientificName || ev.taxonomicRank || statusMeta) && (
                    <div className="text-[10px] text-slate-400 truncate">
                      {ev.scientificName && <span className="italic">{ev.scientificName}</span>}
                      {ev.scientificName && (ev.taxonomicRank || statusMeta) ? ' · ' : ''}
                      {ev.taxonomicRank && (
                        <span className="font-mono">{formatTaxonomicRankLabel(ev.taxonomicRank)}</span>
                      )}
                      {statusMeta && (
                        <span className={`font-mono ${statusMeta.textClass}`}>
                          {ev.taxonomicRank ? ' · ' : ''}
                          {statusMeta.label}
                        </span>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono text-slate-400">
                    <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300">
                      Track #{ev.trackId}
                    </span>
                    {ev.animalCode && (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-sky-950/80 border border-sky-700/80 text-sky-200 font-bold">
                        <Fingerprint className="w-2.5 h-2.5 text-sky-400" />
                        {ev.animalCode}
                      </span>
                    )}
                    <span className="truncate">{ev.cameraCode || ev.locationName}</span>
                  </div>

                  <div className="flex items-center gap-1 text-[10px] text-slate-400 tabular-nums">
                    <Clock className="w-3 h-3 shrink-0" />
                    <span className="truncate">{formatDateTime(ev.detectedAt)}</span>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    {ev.animalIdentityId && onOpenAnimalProfile && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onOpenAnimalProfile(ev.animalIdentityId!);
                        }}
                        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-sky-950/70 hover:bg-sky-900 border border-sky-700/70 text-[10px] font-semibold text-sky-200 transition"
                      >
                        <ExternalLink className="w-2.5 h-2.5" />
                        Profile
                      </button>
                    )}
                    {ev.generatedSightingId && (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-emerald-950/70 border border-emerald-700/60 text-[10px] text-emerald-300">
                        <ShieldCheck className="w-2.5 h-2.5" />
                        Sighting
                      </span>
                    )}
                    {ev.alertTriggered && (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-950/70 border border-amber-700/60 text-[10px] text-amber-300">
                        <BellRing className="w-2.5 h-2.5" />
                        Alert ({ev.generatedAlertIds.length})
                      </span>
                    )}
                  </div>
                </div>
              </div>
              );
            })}
          </div>
        )}

        {/* Pagination */}
        {eventsTotalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-slate-800 text-xs text-slate-400">
            <span>
              Page {eventsPage} of {eventsTotalPages}
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={eventsPage <= 1}
                onClick={() => setEventsPage((p) => Math.max(1, p - 1))}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700 disabled:opacity-40 hover:bg-slate-800 text-slate-200"
              >
                <ChevronLeft className="w-3.5 h-3.5" />
                Prev
              </button>
              <button
                type="button"
                disabled={eventsPage >= eventsTotalPages}
                onClick={() => setEventsPage((p) => Math.min(eventsTotalPages, p + 1))}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700 disabled:opacity-40 hover:bg-slate-800 text-slate-200"
              >
                Next
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Add / Edit Camera Modal */}
      <CctvCameraModal
        isOpen={isModalOpen}
        editingCamera={editingCamera}
        villages={villages}
        onClose={() => {
          setIsModalOpen(false);
          setEditingCamera(null);
        }}
        onSubmitCreate={handleCreateCamera}
        onSubmitUpdate={handleUpdateCamera}
      />

      {/* Delete Confirmation Modal */}
      {deleteTarget && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-cctv-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-sm p-4"
        >
          <div className="w-full max-w-md bg-slate-900 border border-slate-700 rounded-2xl p-5 space-y-4 shadow-2xl">
            <div className="flex items-start gap-3">
              <div className="w-9 h-9 rounded-xl bg-red-950/80 border border-red-700/70 flex items-center justify-center text-red-400 shrink-0">
                <Trash2 className="w-4 h-4" />
              </div>
              <div>
                <h3 id="delete-cctv-title" className="text-sm font-bold text-white">
                  Delete CCTV Camera {deleteTarget.cameraCode}?
                </h3>
                <p className="text-xs text-slate-400 mt-1">
                  This stops any active monitoring worker for <strong>{deleteTarget.name}</strong> and deletes its encrypted RTSP configuration. Existing WICPS sightings and alerts remain preserved.
                </p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={handleConfirmDelete}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-xs font-bold text-white"
              >
                {isDeleting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Delete Camera</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Event Snapshot Lightbox Modal */}
      {selectedEvent && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="cctv-event-detail-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 backdrop-blur-sm p-4"
          onClick={() => setSelectedEvent(null)}
        >
          <div
            className="w-full max-w-2xl bg-slate-900 border border-slate-700 rounded-2xl overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800">
              <div className="flex flex-wrap items-center gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 id="cctv-event-detail-title" className="text-sm font-bold text-white">
                      {selectedEvent.speciesLabel} — Track #{selectedEvent.trackId}
                    </h3>
                    {selectedEvent.animalCode && (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-sky-950 border border-sky-700 text-[11px] font-mono font-black text-sky-200">
                        <Fingerprint className="w-3 h-3 text-sky-400" />
                        {selectedEvent.animalCode}
                      </span>
                    )}
                  </div>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    {selectedEvent.cameraCode} ({selectedEvent.locationName}) · {formatDateTime(selectedEvent.detectedAt)}
                    {selectedEvent.reidDecision
                      ? ` · Re-ID: ${selectedEvent.reidDecision}${
                          selectedEvent.reidSimilarityScore != null
                            ? ` (${(selectedEvent.reidSimilarityScore * 100).toFixed(1)}%)`
                            : ''
                        }`
                      : ''}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {selectedEvent.animalIdentityId && onOpenAnimalProfile && (
                  <button
                    type="button"
                    onClick={() => {
                      const targetId = selectedEvent.animalIdentityId!;
                      setSelectedEvent(null);
                      onOpenAnimalProfile(targetId);
                    }}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-bold text-white transition"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    <span>Open Profile</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setSelectedEvent(null)}
                  aria-label="Close event preview"
                  className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
            <div className="p-4 space-y-3">
              {(selectedEvent.snapshotUrl || selectedEvent.cropImageUrl) && (
                <div className="grid grid-cols-1 md:grid-cols-[1fr_200px] gap-3">
                  {selectedEvent.snapshotUrl && (
                    <div className="aspect-video w-full rounded-xl overflow-hidden bg-slate-950 border border-slate-800">
                      <AuthImage
                        src={selectedEvent.snapshotUrl}
                        alt={`Annotated detection snapshot of ${selectedEvent.speciesLabel}`}
                        className="w-full h-full object-contain"
                      />
                    </div>
                  )}
                  {selectedEvent.cropImageUrl && (
                    <div className="rounded-xl overflow-hidden bg-slate-950 border border-slate-800 flex flex-col">
                      <div className="px-2.5 py-1.5 border-b border-slate-800 text-[10px] font-mono uppercase tracking-wider text-slate-400">
                        Animal Crop
                      </div>
                      <div className="flex-1 min-h-[140px] flex items-center justify-center p-1">
                        <AuthImage
                          src={selectedEvent.cropImageUrl}
                          alt={`Individual animal crop of ${selectedEvent.speciesLabel}`}
                          className="w-full h-full max-h-48 object-contain rounded"
                        />
                      </div>
                    </div>
                  )}
                </div>
              )}
              <div className="space-y-1.5">
                {(selectedEvent.scientificName || selectedEvent.taxonomicHierarchy || selectedEvent.classificationStatus) && (
                  <div className="bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-[11px] flex flex-wrap items-center justify-between gap-2">
                    <div className="text-slate-300">
                      {selectedEvent.scientificName && (
                        <span className="italic font-semibold text-white">{selectedEvent.scientificName}</span>
                      )}
                      {selectedEvent.taxonomicRank && (
                        <span className="font-mono text-slate-400">
                          {selectedEvent.scientificName ? ' · ' : ''}
                          {formatTaxonomicRankLabel(selectedEvent.taxonomicRank)}
                        </span>
                      )}
                      {selectedEvent.classificationStatus && (
                        <span className={`font-mono ${getClassificationStatusMeta(selectedEvent.classificationStatus).textClass}`}>
                          {' · '}
                          {getClassificationStatusMeta(selectedEvent.classificationStatus).label}
                        </span>
                      )}
                    </div>
                    {formatTaxonomicBreadcrumb(selectedEvent.taxonomicHierarchy, selectedEvent.taxonomicRank) && (
                      <div className="font-mono text-[10px] text-slate-500">
                        {formatTaxonomicBreadcrumb(selectedEvent.taxonomicHierarchy, selectedEvent.taxonomicRank)}
                      </div>
                    )}
                  </div>
                )}
                {formatUncertaintyReason(selectedEvent.uncertaintyReason, selectedEvent.originalPrediction, null) && (
                  <div className="bg-amber-950/35 border border-amber-800/50 rounded-xl px-3 py-2 text-[11px] text-amber-200 flex items-start gap-2">
                    <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
                    <span>
                      {formatUncertaintyReason(
                        selectedEvent.uncertaintyReason,
                        selectedEvent.originalPrediction,
                        null
                      )}
                    </span>
                  </div>
                )}
              </div>
              {(() => {
                const modalConf = formatSeparatedConfidences(
                  selectedEvent.detectorConfidence,
                  selectedEvent.classificationConfidence,
                  selectedEvent.speciesConfidence
                );
                return (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-2.5">
                  <div className="text-[10px] text-slate-500">Species Classifier</div>
                  <div
                    className={`font-mono font-bold mt-0.5 tabular-nums ${
                      modalConf.hasClassifierScore ? 'text-emerald-300' : 'text-amber-300'
                    }`}
                  >
                    {modalConf.speciesText}
                  </div>
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-2.5">
                  <div className="text-[10px] text-slate-500">Detector Localization</div>
                  <div className="font-mono font-bold text-sky-300 mt-0.5 tabular-nums">
                    {modalConf.detectorText}
                  </div>
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-2.5">
                  <div className="text-[10px] text-slate-500">GPS Coordinates</div>
                  <div className="font-mono text-slate-200 mt-0.5 tabular-nums">
                    {selectedEvent.latitude.toFixed(4)}, {selectedEvent.longitude.toFixed(4)}
                  </div>
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-2.5">
                  <div className="text-[10px] text-slate-500">WICPS Integration</div>
                  <div className="text-slate-200 mt-0.5">
                    {selectedEvent.alertTriggered
                      ? `Sighting + ${selectedEvent.generatedAlertIds.length} Alert`
                      : selectedEvent.generatedSightingId
                        ? 'Sighting Linked'
                        : 'Event Logged'}
                  </div>
                </div>
              </div>
                );
              })()}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
