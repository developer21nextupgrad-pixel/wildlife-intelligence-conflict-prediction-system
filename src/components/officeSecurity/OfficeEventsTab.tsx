import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Eye,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  X,
  XCircle,
} from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  OfficeSecurityCamera,
  OfficeSecurityEventDetail,
  OfficeSecurityEventSummary,
  OfficeSecurityReviewAction,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import {
  canReviewOfficeSecurityEvents,
  formatOfficeSecurityEventType,
  getEventStatusBadgeClass,
  getSeverityBadgeClass,
} from '../../utils/officeSecurityHelpers';
import { AuthImage } from '../AuthImage';
import { AuthVideo } from '../AuthVideo';

interface OfficeEventsTabProps {
  currentUser: AuthenticatedUserProfile;
  onChanged?: () => void;
}

export const OfficeEventsTab: React.FC<OfficeEventsTabProps> = ({ currentUser, onChanged }) => {
  const canReview = canReviewOfficeSecurityEvents(currentUser);
  const [events, setEvents] = useState<OfficeSecurityEventSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [cameras, setCameras] = useState<OfficeSecurityCamera[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Filters
  const [cameraFilter, setCameraFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');

  // Detail drawer
  const [detail, setDetail] = useState<OfficeSecurityEventDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [reviewNotes, setReviewNotes] = useState('');
  const [reviewBusy, setReviewBusy] = useState(false);

  const loadEvents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [res, camList] = await Promise.all([
        apiBridge.listOfficeSecurityEvents({
          cameraId: cameraFilter || undefined,
          eventType: typeFilter || undefined,
          severity: severityFilter || undefined,
          status: statusFilter || undefined,
          limit: 50,
        }),
        apiBridge.listOfficeSecurityCameras(),
      ]);
      setEvents(res.items);
      setTotal(res.total);
      setCameras(camList);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load security events.');
    } finally {
      setLoading(false);
    }
  }, [cameraFilter, typeFilter, severityFilter, statusFilter]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);

  const openDetail = async (eventId: string) => {
    setDetailLoading(true);
    setError(null);
    try {
      const d = await apiBridge.getOfficeSecurityEventDetail(eventId);
      setDetail(d);
      setReviewNotes(d.reviewNotes || '');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load event detail.');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleReviewAction = async (action: OfficeSecurityReviewAction) => {
    if (!detail) return;
    setReviewBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiBridge.reviewOfficeSecurityEvent(detail.id, action, reviewNotes);
      setNotice(`Event updated to '${action.replace('_', ' ')}'.`);
      await Promise.all([openDetail(detail.id), loadEvents()]);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update event status.');
    } finally {
      setReviewBusy(false);
    }
  };

  const handleRetryAlert = async (alertId: string) => {
    if (!detail) return;
    setError(null);
    setNotice(null);
    try {
      const updated = await apiBridge.retryOfficeSecurityAlert(alertId);
      setNotice(`Alert retry result: ${updated.deliveryStatus}.`);
      await openDetail(detail.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Alert retry failed.');
    }
  };

  const getCamName = (id?: string | null) => {
    if (!id) return '—';
    const found = cameras.find((c) => c.id === id);
    return found ? `${found.cameraCode} (${found.name})` : id.slice(0, 8);
  };

  const snapshotEvidence = detail?.evidence.find((e) => e.evidenceType === 'snapshot');
  const videoEvidence = detail?.evidence.find((e) => e.evidenceType === 'video_clip');

  return (
    <div className="space-y-5">
      {/* Filter Bar */}
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={cameraFilter}
            onChange={(e) => setCameraFilter(e.target.value)}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
          >
            <option value="">All cameras</option>
            {cameras.map((c) => (
              <option key={c.id} value={c.id}>
                {c.cameraCode} — {c.name}
              </option>
            ))}
          </select>
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
          >
            <option value="">All event types</option>
            <option value="unauthorized_person_detected">Unauthorized Person</option>
            <option value="restricted_zone_entry">Restricted Zone Entry</option>
            <option value="loitering_detected">Loitering Detected</option>
            <option value="possible_laptop_removal">Possible Laptop Removal</option>
            <option value="camera_disconnected">Camera Disconnected</option>
            <option value="camera_restored">Camera Restored</option>
          </select>
          <select
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
          >
            <option value="">All severities</option>
            <option value="Critical">Critical</option>
            <option value="High">High</option>
            <option value="Medium">Medium</option>
            <option value="Low">Low</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
          >
            <option value="">All statuses</option>
            <option value="open">Open</option>
            <option value="acknowledged">Acknowledged</option>
            <option value="resolved">Resolved</option>
            <option value="false_positive">False Positive</option>
          </select>
        </div>

        <button
          type="button"
          onClick={() => void loadEvents()}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 self-start lg:self-auto"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh ({total})
        </button>
      </div>

      {error && (
        <div className="bg-red-950/60 border border-red-800 rounded-xl p-3 text-xs text-red-200">
          {error}
        </div>
      )}
      {notice && (
        <div className="bg-emerald-950/60 border border-emerald-800 rounded-xl p-3 text-xs text-emerald-200">
          {notice}
        </div>
      )}

      {/* Events Table */}
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl overflow-x-auto">
        {events.length === 0 ? (
          <div className="p-10 text-center text-xs text-slate-400">
            {loading
              ? 'Loading security events...'
              : 'No Office Security events match the current filters.'}
          </div>
        ) : (
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-[11px] uppercase font-mono text-slate-400">
              <tr>
                <th className="px-4 py-3">Timestamp</th>
                <th className="px-4 py-3">Event</th>
                <th className="px-4 py-3">Camera</th>
                <th className="px-4 py-3">Severity</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-right">Inspect</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {events.map((ev) => (
                <tr key={ev.id} className="hover:bg-slate-800/40">
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                    {new Date(ev.eventTimestamp).toLocaleString()}
                  </td>
                  <td className="px-4 py-3">
                    <div className="font-semibold text-white">
                      {formatOfficeSecurityEventType(ev.eventType)}
                    </div>
                    <div className="text-[11px] text-slate-400 max-w-md truncate">{ev.summary}</div>
                  </td>
                  <td className="px-4 py-3 text-slate-300 font-mono text-[11px]">
                    {getCamName(ev.cameraId)}
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`text-[10px] font-mono px-2 py-0.5 rounded border ${getSeverityBadgeClass(
                        ev.severity
                      )}`}
                    >
                      {ev.severity}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`text-[10px] font-mono px-2 py-0.5 rounded border ${getEventStatusBadgeClass(
                        ev.status
                      )}`}
                    >
                      {ev.status.replace(/_/g, ' ')}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-right">
                    <button
                      type="button"
                      onClick={() => void openDetail(ev.id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-100"
                    >
                      <Eye className="w-3.5 h-3.5" />
                      Review
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Review Modal / Drawer */}
      {(detail || detailLoading) && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-3xl max-h-[90vh] overflow-y-auto p-5 space-y-5">
            {detailLoading && !detail ? (
              <div className="py-12 flex justify-center text-slate-400">
                <Loader2 className="w-6 h-6 animate-spin" />
              </div>
            ) : detail ? (
              <>
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2 flex-wrap">
                      <ShieldAlert className="w-5 h-5 text-sky-400" />
                      <h3 className="text-base font-semibold text-white">
                        {formatOfficeSecurityEventType(detail.eventType)}
                      </h3>
                      <span
                        className={`text-[10px] font-mono px-2 py-0.5 rounded border ${getSeverityBadgeClass(
                          detail.severity
                        )}`}
                      >
                        {detail.severity}
                      </span>
                      <span
                        className={`text-[10px] font-mono px-2 py-0.5 rounded border ${getEventStatusBadgeClass(
                          detail.status
                        )}`}
                      >
                        {detail.status.replace(/_/g, ' ')}
                      </span>
                    </div>
                    <p className="text-xs text-slate-300 mt-1">{detail.summary}</p>
                    <p className="text-[11px] font-mono text-slate-400 mt-1">
                      {new Date(detail.eventTimestamp).toLocaleString()} · Camera:{' '}
                      {getCamName(detail.cameraId)}
                      {detail.durationSeconds ? ` · Duration: ${Math.round(detail.durationSeconds)}s` : ''}
                      {detail.confidence !== null && detail.confidence !== undefined
                        ? ` · Confidence: ${(detail.confidence * 100).toFixed(0)}%`
                        : ''}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setDetail(null)}
                    className="text-slate-400 hover:text-white"
                  >
                    <X className="w-5 h-5" />
                  </button>
                </div>

                {/* Protected Media Evidence */}
                {canReview && (snapshotEvidence || videoEvidence) && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {snapshotEvidence && (
                      <div className="space-y-1">
                        <div className="text-[11px] font-mono text-slate-400">Snapshot Evidence</div>
                        <AuthImage
                          src={apiBridge.getOfficeSecurityEvidenceFileUrl(snapshotEvidence.id)}
                          alt="Security event snapshot"
                          className="w-full aspect-video object-cover rounded-xl border border-slate-800"
                        />
                      </div>
                    )}
                    {videoEvidence && (
                      <div className="space-y-1">
                        <div className="text-[11px] font-mono text-slate-400">Video Clip Evidence</div>
                        <AuthVideo
                          src={apiBridge.getOfficeSecurityEvidenceFileUrl(videoEvidence.id)}
                          downloadFilename={`event-${detail.id.slice(0, 8)}.mp4`}
                          className="aspect-video"
                        />
                      </div>
                    )}
                  </div>
                )}

                {/* Alert Delivery Table */}
                <div className="space-y-2">
                  <h4 className="text-xs font-semibold text-white uppercase font-mono tracking-wider">
                    Alert Deliveries ({detail.alerts.length})
                  </h4>
                  {detail.alerts.length === 0 ? (
                    <div className="text-xs text-slate-500 border border-dashed border-slate-800 rounded-xl p-3">
                      No alert deliveries recorded for this event.
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      {detail.alerts.map((a) => (
                        <div
                          key={a.id}
                          className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 flex items-center justify-between gap-3 text-xs"
                        >
                          <div className="min-w-0">
                            <div className="font-mono text-slate-200">
                              {a.channel.toUpperCase()} → {a.recipientMasked} ·{' '}
                              <span className="text-sky-300">{a.deliveryStatus}</span>
                              {a.retryCount > 0 ? ` (retries: ${a.retryCount})` : ''}
                            </div>
                            {a.errorDetail && (
                              <div className="text-[11px] text-amber-300/90 mt-0.5 truncate">
                                {a.errorDetail}
                              </div>
                            )}
                          </div>
                          {canReview && a.channel === 'email' && a.deliveryStatus === 'failed' && (
                            <button
                              type="button"
                              onClick={() => void handleRetryAlert(a.id)}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-[11px] text-slate-100 shrink-0"
                            >
                              <RotateCcw className="w-3 h-3" />
                              Retry
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Review Actions */}
                <div className="space-y-3 border-t border-slate-800 pt-4 text-xs">
                  <label className="space-y-1 block">
                    <span className="text-slate-400">Reviewer Notes</span>
                    <textarea
                      rows={3}
                      value={reviewNotes}
                      onChange={(e) => setReviewNotes(e.target.value)}
                      placeholder="Add investigation findings or context..."
                      className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                    />
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={reviewBusy}
                      onClick={() => void handleReviewAction('acknowledge')}
                      className="px-3.5 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-semibold disabled:opacity-50"
                    >
                      Acknowledge
                    </button>
                    {canReview && (
                      <>
                        <button
                          type="button"
                          disabled={reviewBusy}
                          onClick={() => void handleReviewAction('resolve')}
                          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
                        >
                          <CheckCircle2 className="w-3.5 h-3.5" />
                          Mark Resolved
                        </button>
                        <button
                          type="button"
                          disabled={reviewBusy}
                          onClick={() => void handleReviewAction('false_positive')}
                          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-slate-700 hover:bg-slate-600 text-white font-semibold disabled:opacity-50"
                        >
                          <XCircle className="w-3.5 h-3.5" />
                          False Positive
                        </button>
                        {detail.status !== 'open' && (
                          <button
                            type="button"
                            disabled={reviewBusy}
                            onClick={() => void handleReviewAction('reopen')}
                            className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 disabled:opacity-50"
                          >
                            Reopen
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </div>
              </>
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
};
