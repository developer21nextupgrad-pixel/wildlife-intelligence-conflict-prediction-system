import React, { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {
  AlertDetailBundle,
  ForestOfficerRecord,
  NightWatchEscalationEvent,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { AuthenticatedUserProfile } from '../utils/authStorage';
import {
  canPerformOfficerActions,
  canRetryDeliveryRecord,
  canRetryNightWatchNotifications,
  extractNightWatchMediaMeta,
  formatConfidencePercent,
  formatDeliveryStatus,
  formatEscalationLevel,
  formatTriggerType,
} from '../utils/nightWatchHelpers';
import { AuthImage } from './AuthImage';
import {
  AlertTriangle,
  ArrowUpRight,
  Camera,
  CheckCircle2,
  Clock,
  MapPin,
  Maximize2,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  X,
} from 'lucide-react';

interface NightWatchAlertDetailDrawerProps {
  isOpen: boolean;
  isLoading: boolean;
  bundle: AlertDetailBundle | null;
  escalations: NightWatchEscalationEvent[];
  officers: ForestOfficerRecord[];
  currentUser: AuthenticatedUserProfile;
  actionBusy: boolean;
  actionError: string | null;
  onClose: () => void;
  onRefresh: () => void;
  onPerformAction: (
    action: 'acknowledge' | 'investigate' | 'action-taken' | 'resolve' | 'escalate',
    remarks: string,
    targetOfficerId?: string
  ) => Promise<void>;
  onRetryDelivery: (deliveryId: string) => Promise<void>;
}

const DELIVERY_TONE_CLASSES: Record<string, string> = {
  emerald: 'bg-emerald-950/70 text-emerald-300 border-emerald-700/60',
  sky: 'bg-sky-950/70 text-sky-300 border-sky-700/60',
  amber: 'bg-amber-950/70 text-amber-300 border-amber-700/60',
  red: 'bg-red-950/70 text-red-300 border-red-700/60',
  slate: 'bg-slate-800 text-slate-300 border-slate-700',
};

const SEVERITY_CLASSES: Record<string, string> = {
  Critical: 'bg-red-950/80 text-red-300 border-red-700/70',
  High: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
  Medium: 'bg-sky-950/80 text-sky-300 border-sky-700/70',
  Low: 'bg-slate-800 text-slate-300 border-slate-700',
};

function formatDateTime(value?: string | null): string {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const NightWatchAlertDetailDrawer: React.FC<NightWatchAlertDetailDrawerProps> = ({
  isOpen,
  isLoading,
  bundle,
  escalations,
  officers,
  currentUser,
  actionBusy,
  actionError,
  onClose,
  onRefresh,
  onPerformAction,
  onRetryDelivery,
}) => {
  const [remarks, setRemarks] = useState('');
  const [escalateTargetId, setEscalateTargetId] = useState('');
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [activeMediaView, setActiveMediaView] = useState<'crop' | 'snapshot'>('crop');
  const [enlargedMedia, setEnlargedMedia] = useState<{ url: string; label: string } | null>(null);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<L.Map | null>(null);

  const alert = bundle?.alert || null;
  const mediaMeta = alert ? extractNightWatchMediaMeta(alert, apiBridge.getApiBaseUrl()) : null;
  const canAct = canPerformOfficerActions(currentUser);
  const canRetry = canRetryNightWatchNotifications(currentUser);

  useEffect(() => {
    if (!isOpen) {
      setRemarks('');
      setEscalateTargetId('');
      setEnlargedMedia(null);
    }
    setActiveMediaView(mediaMeta?.cropImageUrl ? 'crop' : 'snapshot');
  }, [isOpen, alert?.id, mediaMeta?.cropImageUrl]);

  useEffect(() => {
    if (!enlargedMedia) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setEnlargedMedia(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [enlargedMedia]);

  // Mount clean Leaflet mini-map for alert coordinates
  useEffect(() => {
    if (!isOpen || !alert || !mapContainerRef.current) return;
    const [lat, lng] = alert.coordinates || [0, 0];
    if (!Number.isFinite(lat) || !Number.isFinite(lng) || (lat === 0 && lng === 0)) {
      return;
    }

    if (mapInstanceRef.current) {
      mapInstanceRef.current.remove();
      mapInstanceRef.current = null;
    }

    const map = L.map(mapContainerRef.current, {
      center: [lat, lng],
      zoom: 13,
      zoomControl: true,
      attributionControl: false,
    });
    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
      maxZoom: 18,
    }).addTo(map);
    L.circleMarker([lat, lng], {
      radius: 9,
      color: alert.severity === 'Critical' ? '#ef4444' : '#f59e0b',
      fillColor: alert.severity === 'Critical' ? '#dc2626' : '#d97706',
      fillOpacity: 0.75,
      weight: 2,
    })
      .addTo(map)
      .bindPopup(`${alert.species} · ${alert.affectedVillage}`);

    mapInstanceRef.current = map;
    const resizeTimer = window.setTimeout(() => map.invalidateSize(), 120);

    return () => {
      window.clearTimeout(resizeTimer);
      map.remove();
      mapInstanceRef.current = null;
    };
  }, [isOpen, alert?.id, alert?.coordinates?.[0], alert?.coordinates?.[1], alert?.severity, alert?.species, alert?.affectedVillage]);

  if (!isOpen) return null;

  const isClosed =
    alert?.lifecycleStatus === 'Resolved' || alert?.lifecycleStatus === 'Dismissed';

  const handleAction = async (
    action: 'acknowledge' | 'investigate' | 'action-taken' | 'resolve' | 'escalate'
  ) => {
    await onPerformAction(action, remarks, action === 'escalate' ? escalateTargetId || undefined : undefined);
    setRemarks('');
  };

  const handleRetry = async (deliveryId: string) => {
    setRetryingId(deliveryId);
    try {
      await onRetryDelivery(deliveryId);
    } finally {
      setRetryingId(null);
    }
  };

  const evidenceEntries = alert?.supportingEvidence
    ? Object.entries(alert.supportingEvidence).filter(
        ([k, v]) => v !== null && v !== undefined && typeof v !== 'object' && k !== 'scoring_breakdown'
      )
    : [];

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-950/75 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Night Watch Alert Details"
      data-testid="night-watch-alert-drawer"
    >
      <div className="fixed inset-0" onClick={onClose} aria-hidden="true" />
      <aside className="relative z-10 w-full max-w-2xl bg-slate-950 border-l border-slate-800 h-full flex flex-col shadow-2xl">
        {/* Drawer Header */}
        <div className="px-5 py-4 border-b border-slate-800 bg-slate-900/60 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              {alert && (
                <span
                  className={`text-[11px] font-semibold px-2 py-0.5 rounded-md border ${
                    SEVERITY_CLASSES[alert.severity] || SEVERITY_CLASSES.Low
                  }`}
                >
                  {alert.severity}
                </span>
              )}
              {alert && (
                <span className="text-[11px] font-mono px-2 py-0.5 rounded-md bg-slate-800 text-slate-200 border border-slate-700">
                  {alert.lifecycleStatus || 'New'}
                </span>
              )}
              {alert && (
                <span className="text-[11px] text-slate-400 font-mono">
                  {alert.forestRange || alert.district}
                </span>
              )}
            </div>
            <h2 className="text-base font-bold text-white mt-1.5 leading-snug">
              {alert ? alert.title : 'Loading Night Watch Alert…'}
            </h2>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={onRefresh}
              className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
              title="Refresh alert details"
              aria-label="Refresh alert details"
            >
              <RefreshCw className={`w-4 h-4 ${isLoading ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
              aria-label="Close alert drawer"
              data-testid="close-nw-drawer-btn"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Drawer Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {isLoading && !alert && (
            <div className="py-12 text-center text-sm text-slate-400">
              Loading alert telemetry, delivery logs, and escalation history…
            </div>
          )}

          {alert && mediaMeta && (
            <>
              {/* Captured Animal Evidence */}
              <div
                className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3"
                data-testid="nw-captured-evidence"
              >
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                    <Camera className="w-3.5 h-3.5 text-emerald-400" />
                    Captured Animal Evidence
                  </div>
                  {(mediaMeta.cropImageUrl || mediaMeta.snapshotUrl) && (
                    <div className="flex items-center gap-1 bg-slate-950 border border-slate-800 rounded-lg p-0.5 text-[11px]">
                      {mediaMeta.cropImageUrl && (
                        <button
                          type="button"
                          onClick={() => setActiveMediaView('crop')}
                          className={`px-2 py-0.5 rounded-md font-medium transition ${
                            activeMediaView === 'crop'
                              ? 'bg-emerald-600 text-white'
                              : 'text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          Animal Crop
                        </button>
                      )}
                      {mediaMeta.snapshotUrl && (
                        <button
                          type="button"
                          onClick={() => setActiveMediaView('snapshot')}
                          className={`px-2 py-0.5 rounded-md font-medium transition ${
                            activeMediaView === 'snapshot' || !mediaMeta.cropImageUrl
                              ? 'bg-emerald-600 text-white'
                              : 'text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          Annotated Frame
                        </button>
                      )}
                    </div>
                  )}
                </div>

                {(() => {
                  const selectedUrl =
                    activeMediaView === 'crop'
                      ? mediaMeta.cropImageUrl || mediaMeta.snapshotUrl
                      : mediaMeta.snapshotUrl || mediaMeta.cropImageUrl;
                  const isShowingCrop =
                    Boolean(selectedUrl) && selectedUrl === mediaMeta.cropImageUrl;
                  const imageAlt = `${
                    isShowingCrop ? 'Individual animal crop' : 'Annotated CCTV snapshot'
                  } of ${mediaMeta.commonName || alert.species}`;

                  return (
                    <div className="grid grid-cols-1 sm:grid-cols-[180px_1fr] gap-3 items-start">
                      {selectedUrl ? (
                        <button
                          type="button"
                          onClick={() =>
                            setEnlargedMedia({
                              url: selectedUrl,
                              label: `${mediaMeta.commonName || alert.species} · ${
                                isShowingCrop ? 'Animal Crop' : 'Annotated CCTV Snapshot'
                              }`,
                            })
                          }
                          className="group relative w-full h-40 rounded-lg overflow-hidden bg-slate-950 border border-slate-800 hover:border-emerald-500/70 transition focus:outline-none focus:border-emerald-500"
                          title="Click to enlarge image"
                        >
                          <AuthImage
                            src={selectedUrl}
                            alt={imageAlt}
                            className="w-full h-full object-contain"
                          />
                          <span className="absolute bottom-1.5 right-1.5 p-1 rounded bg-slate-950/80 text-slate-200 opacity-80 group-hover:opacity-100">
                            <Maximize2 className="w-3 h-3" />
                          </span>
                        </button>
                      ) : (
                        <div className="w-full h-36 rounded-lg bg-slate-950 border border-dashed border-slate-700 flex flex-col items-center justify-center gap-1.5 text-slate-500 text-xs px-3 text-center">
                          <Camera className="w-5 h-5" />
                          <span>No captured image attached</span>
                        </div>
                      )}

                      <div className="space-y-2 text-xs min-w-0">
                        <div>
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="text-sm font-bold text-white">
                              {mediaMeta.commonName || 'Unknown species'}
                            </span>
                            {mediaMeta.needsReview && (
                              <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-950/80 text-amber-300 border border-amber-700/70 inline-flex items-center gap-1">
                                <AlertTriangle className="w-3 h-3" />
                                Needs Review
                              </span>
                            )}
                            {mediaMeta.animalCode && (
                              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-950/80 text-sky-300 border border-sky-700/70">
                                {mediaMeta.animalCode}
                              </span>
                            )}
                          </div>
                          {mediaMeta.scientificName && (
                            <div className="text-[11px] italic text-slate-300 mt-0.5">
                              {mediaMeta.scientificName}
                              {mediaMeta.taxonomicRank ? ` (${mediaMeta.taxonomicRank})` : ''}
                              {mediaMeta.taxonomyId ? ` · ID: ${mediaMeta.taxonomyId}` : ''}
                            </div>
                          )}
                        </div>

                        <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
                          <div>
                            <dt className="text-slate-400">Species Confidence</dt>
                            <dd className="text-emerald-300 font-mono font-semibold tabular-nums">
                              {formatConfidencePercent(
                                mediaMeta.classificationConfidence ?? mediaMeta.speciesConfidence
                              )}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">Detector Confidence</dt>
                            <dd className="text-sky-300 font-mono font-semibold tabular-nums">
                              {formatConfidencePercent(mediaMeta.detectorConfidence)}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">Camera</dt>
                            <dd className="text-slate-200 truncate">
                              {mediaMeta.cameraName || mediaMeta.cameraCode
                                ? `${mediaMeta.cameraName || ''}${
                                    mediaMeta.cameraCode ? ` (${mediaMeta.cameraCode})` : ''
                                  }`.trim()
                                : '—'}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">Classification</dt>
                            <dd className="text-slate-200 font-mono truncate">
                              {mediaMeta.classificationStatus || 'unclassified'}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">Track ID</dt>
                            <dd className="text-slate-200 font-mono">
                              {mediaMeta.trackId != null ? `#${mediaMeta.trackId}` : '—'}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">Location</dt>
                            <dd className="text-slate-200 truncate">
                              {mediaMeta.locationName || alert.affectedVillage}
                            </dd>
                          </div>
                          <div>
                            <dt className="text-slate-400">Captured At</dt>
                            <dd className="text-slate-200 font-mono">
                              {formatDateTime(mediaMeta.timestamp)}
                            </dd>
                          </div>
                        </dl>

                        {mediaMeta.uncertaintyReason && (
                          <div className="bg-amber-950/35 border border-amber-800/50 rounded-lg px-2.5 py-1.5 text-[11px] text-amber-200">
                            Uncertainty: {mediaMeta.uncertaintyReason}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })()}
              </div>

              {/* Summary + Map Grid */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2.5">
                  <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400">
                    Event Metadata
                  </div>
                  <p className="text-xs text-slate-200 leading-relaxed">{alert.message}</p>
                  <dl className="grid grid-cols-2 gap-x-3 gap-y-2 pt-2 border-t border-slate-800 text-xs">
                    <div>
                      <dt className="text-slate-400">Species</dt>
                      <dd className="text-white font-semibold">{alert.species}</dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">Zone / Village</dt>
                      <dd className="text-white font-semibold truncate">{alert.affectedVillage}</dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">Assigned Officer</dt>
                      <dd className="text-emerald-300 font-medium">
                        {alert.assignedOfficer || 'Unassigned'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">Heuristic Risk</dt>
                      <dd className="text-white font-mono tabular-nums font-semibold">
                        {alert.riskScore !== null && alert.riskScore !== undefined
                          ? `${Math.round(alert.riskScore)} / 100`
                          : '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">Triggered</dt>
                      <dd className="text-slate-200 font-mono text-[11px]">
                        {formatDateTime(alert.triggeredAt || alert.alertTime)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">Acknowledged</dt>
                      <dd className="text-slate-200 font-mono text-[11px]">
                        {alert.acknowledged
                          ? `${alert.acknowledgedBy || 'Officer'} · ${formatDateTime(alert.acknowledgedAt)}`
                          : 'Pending'}
                      </dd>
                    </div>
                  </dl>
                </div>

                <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden flex flex-col">
                  <div className="px-3.5 py-2 border-b border-slate-800 flex items-center justify-between text-[11px]">
                    <span className="font-mono uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                      <MapPin className="w-3.5 h-3.5 text-emerald-400" />
                      Detection Coordinates
                    </span>
                    <span className="font-mono text-slate-300 tabular-nums">
                      {alert.coordinates[0].toFixed(4)}, {alert.coordinates[1].toFixed(4)}
                    </span>
                  </div>
                  <div ref={mapContainerRef} className="h-44 w-full bg-slate-950" />
                </div>
              </div>

              {/* Supporting Evidence / Heuristic Transparency */}
              {evidenceEntries.length > 0 && (
                <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
                  <div className="flex items-center justify-between gap-2 mb-2.5">
                    <span className="text-[11px] font-mono uppercase tracking-wider text-slate-400">
                      Explainable Risk Evidence ({alert.scoringVersion || 'heuristic'})
                    </span>
                    <span className="text-[11px] text-amber-300 font-medium">
                      Heuristic Decision Support
                    </span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
                    {evidenceEntries.slice(0, 6).map(([key, val]) => (
                      <div key={key} className="bg-slate-950/70 border border-slate-800/80 rounded-lg px-2.5 py-2">
                        <div className="text-[10px] text-slate-400 font-mono truncate">{key}</div>
                        <div className="text-slate-100 font-semibold truncate mt-0.5">
                          {String(val)}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Officer Response Action Panel */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="text-xs font-bold text-white flex items-center gap-2">
                    <ShieldCheck className="w-4 h-4 text-emerald-400" />
                    Officer Response Controls
                  </div>
                  {isClosed && (
                    <span className="text-[11px] text-emerald-400 font-mono">
                      Alert Closed ({alert.lifecycleStatus})
                    </span>
                  )}
                </div>

                {actionError && (
                  <div className="text-xs bg-red-950/70 border border-red-800/80 text-red-200 px-3 py-2 rounded-lg">
                    {actionError}
                  </div>
                )}

                {!canAct ? (
                  <p className="text-xs text-slate-400">
                    Your role has read-only access to Night Watch response actions.
                  </p>
                ) : (
                  <>
                    <div>
                      <label
                        htmlFor="nw-action-remarks"
                        className="block text-[11px] text-slate-400 mb-1"
                      >
                        Field Remarks / Dispatch Notes
                      </label>
                      <input
                        id="nw-action-remarks"
                        type="text"
                        value={remarks}
                        onChange={(e) => setRemarks(e.target.value)}
                        placeholder="e.g., RRT team en route to Maddur checkpost, flares deployed…"
                        className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                      />
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={actionBusy || isClosed || alert.acknowledged}
                        onClick={() => void handleAction('acknowledge')}
                        data-testid="nw-action-acknowledge"
                        className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-semibold flex items-center gap-1.5 transition"
                      >
                        <UserCheck className="w-3.5 h-3.5" />
                        Acknowledge
                      </button>
                      <button
                        type="button"
                        disabled={actionBusy || isClosed}
                        onClick={() => void handleAction('investigate')}
                        data-testid="nw-action-investigate"
                        className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-100 border border-slate-700 text-xs font-semibold transition"
                      >
                        Investigating
                      </button>
                      <button
                        type="button"
                        disabled={actionBusy || isClosed}
                        onClick={() => void handleAction('action-taken')}
                        data-testid="nw-action-taken"
                        className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-100 border border-slate-700 text-xs font-semibold transition"
                      >
                        Action Taken
                      </button>
                      <button
                        type="button"
                        disabled={actionBusy || isClosed}
                        onClick={() => void handleAction('resolve')}
                        data-testid="nw-action-resolve"
                        className="px-3 py-1.5 rounded-lg bg-sky-700 hover:bg-sky-600 disabled:opacity-40 text-white text-xs font-semibold flex items-center gap-1.5 transition"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        Resolve Alert
                      </button>
                    </div>

                    {/* Manual Escalate Sub-row */}
                    <div className="pt-2.5 border-t border-slate-800 flex flex-col sm:flex-row gap-2">
                      <select
                        aria-label="Target officer for manual escalation"
                        value={escalateTargetId}
                        onChange={(e) => setEscalateTargetId(e.target.value)}
                        disabled={actionBusy || isClosed}
                        className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-amber-500"
                      >
                        <option value="">Auto-select next escalation officer (policy)</option>
                        {officers
                          .filter((o) => o.isActive !== false)
                          .map((officer) => (
                            <option key={officer.id} value={officer.id}>
                              {officer.name} · {officer.role} ({officer.forestRange})
                              {officer.onDuty ? '' : ' [Off Duty]'}
                            </option>
                          ))}
                      </select>
                      <button
                        type="button"
                        disabled={actionBusy || isClosed}
                        onClick={() => void handleAction('escalate')}
                        data-testid="nw-action-escalate"
                        className="px-3 py-1.5 rounded-lg bg-amber-700/90 hover:bg-amber-600 disabled:opacity-40 text-white text-xs font-semibold flex items-center justify-center gap-1.5 transition shrink-0"
                      >
                        <ArrowUpRight className="w-3.5 h-3.5" />
                        Manual Escalate
                      </button>
                    </div>
                  </>
                )}
              </div>

              {/* Notification Delivery Timeline */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="text-xs font-bold text-white flex items-center gap-2">
                    <MessageSquare className="w-4 h-4 text-sky-400" />
                    Notification Delivery Timeline ({bundle?.deliveries.length ?? 0})
                  </div>
                </div>
                {!bundle?.deliveries.length ? (
                  <p className="text-xs text-slate-400">
                    No notification dispatch attempts recorded for this alert yet.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {bundle.deliveries.map((d) => {
                      const pres = formatDeliveryStatus(d.status);
                      const retryable = canRetry && canRetryDeliveryRecord(d);
                      return (
                        <div
                          key={d.id}
                          className="bg-slate-950/70 border border-slate-800 rounded-lg p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
                        >
                          <div className="space-y-1 min-w-0">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="font-semibold text-white">{d.officerName}</span>
                              <span className="font-mono uppercase text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                                {d.channel}
                              </span>
                              <span className="font-mono text-[10px] text-slate-400">
                                {formatEscalationLevel(d.escalationLevel)}
                              </span>
                              <span
                                className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${
                                  DELIVERY_TONE_CLASSES[pres.tone]
                                }`}
                                title={pres.description}
                              >
                                {pres.label}
                              </span>
                            </div>
                            <div className="text-[11px] text-slate-400 flex flex-wrap gap-x-3 gap-y-0.5">
                              <span>Attempted: {formatDateTime(d.attemptedAt)}</span>
                              {d.providerMessageId && (
                                <span className="font-mono text-slate-300 truncate max-w-[220px]">
                                  ID: {d.providerMessageId}
                                </span>
                              )}
                              {(d.retryCount ?? 0) > 0 && (
                                <span className="font-mono text-amber-300">
                                  Retries: {d.retryCount}/{d.maxRetries ?? 3}
                                </span>
                              )}
                              {d.failureCategory && (
                                <span className="text-red-300">Reason: {d.failureCategory}</span>
                              )}
                            </div>
                            {d.detail && (
                              <div className="text-[11px] text-slate-400">{d.detail}</div>
                            )}
                          </div>
                          {retryable && (
                            <button
                              type="button"
                              disabled={retryingId === d.id}
                              onClick={() => void handleRetry(d.id)}
                              className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-amber-300 text-[11px] font-semibold shrink-0 transition disabled:opacity-50"
                            >
                              {retryingId === d.id ? 'Retrying…' : 'Retry'}
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Escalation History Timeline */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
                <div className="text-xs font-bold text-white flex items-center gap-2">
                  <ShieldAlert className="w-4 h-4 text-amber-400" />
                  Escalation Timeline ({escalations.length})
                </div>
                {escalations.length === 0 ? (
                  <p className="text-xs text-slate-400">
                    No escalations triggered for this alert.
                  </p>
                ) : (
                  <ol className="space-y-2 border-l border-slate-800 pl-3.5">
                    {escalations.map((ev) => (
                      <li key={ev.id} className="text-xs space-y-0.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-amber-200">
                            {formatEscalationLevel(ev.fromLevel)} → {formatEscalationLevel(ev.toLevel)}
                          </span>
                          <span className="text-[11px] font-mono text-slate-400">
                            {formatDateTime(ev.createdAt)}
                          </span>
                        </div>
                        <div className="text-slate-200">
                          {ev.fromOfficerName || 'Primary'} →{' '}
                          <span className="font-semibold text-white">
                            {ev.toOfficerName || 'Supervisor'}
                          </span>{' '}
                          <span className="text-slate-400">({formatTriggerType(ev.triggerType)})</span>
                        </div>
                        <div className="text-[11px] text-slate-400">{ev.reason}</div>
                      </li>
                    ))}
                  </ol>
                )}
              </div>

              {/* Immutable Audit Log */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
                <div className="text-xs font-bold text-white flex items-center gap-2">
                  <Clock className="w-4 h-4 text-slate-400" />
                  Audit Trail ({bundle?.auditLogs.length ?? 0})
                </div>
                {!bundle?.auditLogs.length ? (
                  <p className="text-xs text-slate-400">No audit entries recorded yet.</p>
                ) : (
                  <div className="space-y-2">
                    {bundle.auditLogs.map((log) => (
                      <div
                        key={log.id}
                        className="text-xs bg-slate-950/60 border border-slate-800/80 rounded-lg px-3 py-2 flex items-start justify-between gap-3"
                      >
                        <div className="min-w-0">
                          <div className="text-slate-100 font-medium">
                            {log.action}
                            {log.fromStatus && log.toStatus && (
                              <span className="text-slate-400 font-mono text-[11px] ml-1.5">
                                ({log.fromStatus} → {log.toStatus})
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-slate-400 mt-0.5">
                            By {log.actorName}
                            {log.note ? ` · ${log.note}` : ''}
                          </div>
                        </div>
                        <span className="text-[11px] font-mono text-slate-500 shrink-0">
                          {formatDateTime(log.createdAt)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </aside>

      {enlargedMedia && (
        <div
          className="fixed inset-0 z-[60] bg-slate-950/90 flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Enlarged animal evidence preview"
          onClick={() => setEnlargedMedia(null)}
        >
          <div
            className="relative max-w-4xl w-full bg-slate-900 border border-slate-700 rounded-2xl overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between gap-3">
              <span className="text-xs font-semibold text-white truncate">
                {enlargedMedia.label}
              </span>
              <button
                type="button"
                onClick={() => setEnlargedMedia(null)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
                aria-label="Close enlarged preview"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="bg-slate-950 p-3 flex items-center justify-center max-h-[80vh]">
              <AuthImage
                src={enlargedMedia.url}
                alt={enlargedMedia.label}
                className="max-h-[74vh] w-auto max-w-full object-contain rounded-lg"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
