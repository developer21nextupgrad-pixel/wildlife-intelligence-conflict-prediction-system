import React, { useEffect, useState } from 'react';
import {
  AlertDetailBundle,
  AlertLifecycleStatus,
  AlertNotification,
  AlertNotificationChannel,
  ForestOfficerRecord,
  UserStaff,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { AuthenticatedUserProfile } from '../utils/authStorage';
import {
  canAssignAlertByRole,
  canDismissAlertByRole,
  inferAlertLifecycleStatus,
  isAlertTerminal,
} from '../utils/alertDecisionHelpers';
import { formatCoordinates } from '../utils/conflictCalculations';
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  History,
  Info,
  MapPin,
  RefreshCw,
  Send,
  ShieldAlert,
  UserCheck,
  X,
} from 'lucide-react';

interface AlertDetailDrawerProps {
  alert: AlertNotification;
  currentUser?: AuthenticatedUserProfile | null;
  officers: ForestOfficerRecord[];
  staffFallback?: UserStaff[];
  onClose: () => void;
  onAlertMutated: () => Promise<void> | void;
}

const LIFECYCLE_BADGE_CLASS: Record<AlertLifecycleStatus, string> = {
  New: 'bg-red-100 text-red-800 border-red-200',
  Acknowledged: 'bg-amber-100 text-amber-800 border-amber-200',
  Assigned: 'bg-sky-100 text-sky-800 border-sky-200',
  'In Progress': 'bg-indigo-100 text-indigo-800 border-indigo-200',
  Resolved: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  Dismissed: 'bg-slate-200 text-slate-700 border-slate-300',
};

const DELIVERY_STATUS_CLASS: Record<string, string> = {
  delivered: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  sent: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  disabled: 'bg-slate-100 text-slate-600 border-slate-200',
  configuration_required: 'bg-amber-100 text-amber-800 border-amber-200',
  opt_out: 'bg-slate-100 text-slate-600 border-slate-200',
  failed: 'bg-red-100 text-red-800 border-red-200',
};

export const AlertDetailDrawer: React.FC<AlertDetailDrawerProps> = ({
  alert,
  currentUser,
  officers,
  staffFallback = [],
  onClose,
  onAlertMutated,
}) => {
  const [detail, setDetail] = useState<AlertDetailBundle | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Action states
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);

  // Assignment & lifecycle inputs
  const [selectedOfficerId, setSelectedOfficerId] = useState<string>(
    alert.assignedOfficerId || ''
  );
  const [lifecycleNote, setLifecycleNote] = useState<string>('');
  const [selectedChannels, setSelectedChannels] = useState<AlertNotificationChannel[]>(['in_app']);

  const userRoles = currentUser?.roles || [];
  // In local preview mode without auth user, allow inspection controls cleanly;
  // when authenticated, strictly enforce backend RBAC parity in UI too.
  const canAssign = currentUser ? canAssignAlertByRole(userRoles) : true;
  const canDismiss = currentUser ? canDismissAlertByRole(userRoles) : true;

  const loadDetail = async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const bundle = await apiBridge.getAlertDetail(alert.id);
      setDetail(bundle);
      if (bundle.alert.assignedOfficerId) {
        setSelectedOfficerId(bundle.alert.assignedOfficerId);
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Unable to load alert detail.');
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    void loadDetail();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [alert.id]);

  const activeAlert = detail?.alert || alert;
  const lifecycle = inferAlertLifecycleStatus(activeAlert);
  const terminal = isAlertTerminal(lifecycle);
  const evidence = (activeAlert.supportingEvidence || {}) as Record<string, unknown>;
  const contributingFactors = Array.isArray(evidence.contributing_factors)
    ? (evidence.contributing_factors as Array<Record<string, unknown>>)
    : [];

  const officerOptions: Array<{ id: string; label: string; meta: string }> =
    officers.length > 0
      ? officers.map((o) => ({
          id: o.id,
          label: `${o.name} (${o.role})`,
          meta: `${o.forestRange} • ${o.dutyStatus}`,
        }))
      : staffFallback.map((u) => ({
          id: u.id,
          label: `${u.name} (${u.role})`,
          meta: `${u.assignedBeat} • ${u.status}`,
        }));

  const runAction = async (
    key: string,
    fn: () => Promise<void>,
    successMsg: string
  ) => {
    setActionBusy(key);
    setActionError(null);
    setActionFeedback(null);
    try {
      await fn();
      setActionFeedback(successMsg);
      setLifecycleNote('');
      await loadDetail();
      await onAlertMutated();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Action failed.');
    } finally {
      setActionBusy(null);
    }
  };

  const handleToggleChannel = (channel: AlertNotificationChannel) => {
    setSelectedChannels((prev) =>
      prev.includes(channel)
        ? prev.length > 1
          ? prev.filter((c) => c !== channel)
          : prev
        : [...prev, channel]
    );
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/60 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Alert Decision & Evidence Inspector"
    >
      <div className="bg-white w-full max-w-2xl h-full shadow-2xl border-l border-slate-200 flex flex-col overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 bg-slate-900 text-white flex items-start justify-between gap-4 shrink-0">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 mb-1.5">
              <span
                className={`px-2 py-0.5 rounded text-[11px] font-bold uppercase tracking-wider border ${LIFECYCLE_BADGE_CLASS[lifecycle]}`}
              >
                {lifecycle}
              </span>
              <span
                className={`px-2 py-0.5 rounded text-[11px] font-bold uppercase tracking-wider ${
                  activeAlert.severity === 'Critical'
                    ? 'bg-red-600 text-white'
                    : activeAlert.severity === 'High'
                      ? 'bg-orange-500 text-white'
                      : activeAlert.severity === 'Medium' || activeAlert.severity === 'Moderate'
                        ? 'bg-amber-400 text-slate-900'
                        : 'bg-slate-600 text-white'
                }`}
              >
                {activeAlert.severity} Risk
              </span>
              {activeAlert.sourceType === 'conflict_prediction' && (
                <span className="px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-500/20 text-emerald-200 border border-emerald-400/30">
                  Conflict Prediction Engine ({activeAlert.forecastHorizonHours || 24}h)
                </span>
              )}
            </div>
            <h3 className="text-base font-bold leading-snug text-white">
              {activeAlert.title}
            </h3>
            <p className="text-xs text-slate-300 mt-1 flex flex-wrap items-center gap-3">
              <span className="inline-flex items-center gap-1">
                <MapPin className="w-3.5 h-3.5 text-emerald-400" />
                {activeAlert.affectedVillage} ({activeAlert.district}
                {activeAlert.forestRange ? ` • ${activeAlert.forestRange}` : ''})
              </span>
              <span className="inline-flex items-center gap-1">
                <Clock className="w-3.5 h-3.5 text-slate-400" />
                {activeAlert.alertTime}
              </span>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 transition-colors"
            aria-label="Close alert inspector"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {/* Advisory & Heuristic Notice Banner */}
          <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-950 text-xs leading-relaxed flex items-start gap-2.5">
            <ShieldAlert className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
            <div>
              <p className="font-bold text-amber-900 mb-0.5">
                Advisory Decision Support — Predicted Risk, Not a Confirmed Wildlife Attack
              </p>
              <p>
                {detail?.advisoryNotice ||
                  'Heuristic risk scores (0-100) are not calibrated probabilities and do not auto-dispatch patrol teams or emergency hardware. Officers must verify supporting evidence before taking operational action.'}
              </p>
            </div>
          </div>

          {loadError && (
            <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-xs text-red-800 flex items-center justify-between gap-2">
              <span className="flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                {loadError}
              </span>
              <button
                type="button"
                onClick={() => void loadDetail()}
                className="px-2.5 py-1 bg-white border border-red-200 rounded font-semibold hover:bg-red-50"
              >
                Retry
              </button>
            </div>
          )}

          {actionError && (
            <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-xs text-red-800 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              {actionError}
            </div>
          )}

          {actionFeedback && (
            <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-800 flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              {actionFeedback}
            </div>
          )}

          {isLoading && !detail ? (
            <div className="py-10 text-center text-sm text-slate-500 flex items-center justify-center gap-2">
              <RefreshCw className="w-4 h-4 animate-spin text-emerald-600" />
              Loading alert evidence, recommendations, and audit trail...
            </div>
          ) : (
            <>
              {/* Overview & Risk Score Breakdown */}
              <section className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600">
                    Alert Context &amp; Evidence Summary
                  </h4>
                  <span className="text-[11px] font-mono text-slate-500">
                    {formatCoordinates(activeAlert.coordinates[0], activeAlert.coordinates[1])}
                  </span>
                </div>
                <p className="text-sm text-slate-800 leading-relaxed">{activeAlert.message}</p>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 pt-1">
                  <div className="bg-white rounded-lg border border-slate-200 p-2.5">
                    <p className="text-[10px] font-semibold uppercase text-slate-500">Species</p>
                    <p className="text-xs font-bold text-slate-900 mt-0.5">{activeAlert.species}</p>
                  </div>
                  <div className="bg-white rounded-lg border border-slate-200 p-2.5">
                    <p className="text-[10px] font-semibold uppercase text-slate-500">
                      Heuristic Score
                    </p>
                    <p className="text-xs font-bold text-slate-900 mt-0.5">
                      {activeAlert.riskScore !== null && activeAlert.riskScore !== undefined
                        ? `${activeAlert.riskScore.toFixed(1)} / 100`
                        : 'Manual / Rule'}
                    </p>
                    <p className="text-[10px] text-slate-400">Not probability</p>
                  </div>
                  <div className="bg-white rounded-lg border border-slate-200 p-2.5">
                    <p className="text-[10px] font-semibold uppercase text-slate-500">
                      Assigned Officer
                    </p>
                    <p className="text-xs font-bold text-slate-900 mt-0.5 truncate">
                      {activeAlert.assignedOfficer || 'Unassigned'}
                    </p>
                  </div>
                  <div className="bg-white rounded-lg border border-slate-200 p-2.5">
                    <p className="text-[10px] font-semibold uppercase text-slate-500">
                      Field Status
                    </p>
                    <p className="text-xs font-bold text-slate-900 mt-0.5">
                      {activeAlert.responseStatus}
                    </p>
                  </div>
                </div>

                {/* Supporting Evidence Counts (when prediction-linked) */}
                {Object.keys(evidence).length > 0 && (
                  <div className="pt-2 border-t border-slate-200/80 space-y-2">
                    <p className="text-[11px] font-bold text-slate-700">
                      Supporting Prediction Evidence
                    </p>
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                      <div className="px-2.5 py-1.5 rounded bg-white border border-slate-200">
                        <span className="text-slate-500">Incidents: </span>
                        <strong className="text-slate-900">
                          {Number(evidence.historical_incidents_count ?? 0)}
                        </strong>
                      </div>
                      <div className="px-2.5 py-1.5 rounded bg-white border border-slate-200">
                        <span className="text-slate-500">Confirmed Sightings: </span>
                        <strong className="text-slate-900">
                          {Number(evidence.confirmed_sightings_count ?? 0)}
                        </strong>
                      </div>
                      <div className="px-2.5 py-1.5 rounded bg-white border border-slate-200">
                        <span className="text-slate-500">Provisional: </span>
                        <strong className="text-slate-900">
                          {Number(evidence.provisional_sightings_count ?? 0)}
                        </strong>
                      </div>
                      <div className="px-2.5 py-1.5 rounded bg-white border border-slate-200">
                        <span className="text-slate-500">Horizon: </span>
                        <strong className="text-slate-900">
                          {activeAlert.forecastHorizonHours
                            ? `${activeAlert.forecastHorizonHours}h`
                            : 'N/A'}
                        </strong>
                      </div>
                    </div>
                    {contributingFactors.length > 0 && (
                      <div className="space-y-1.5 pt-1">
                        {contributingFactors.map((f, idx) => (
                          <div
                            key={`${String(f.factor_key || idx)}`}
                            className="text-[11px] bg-white border border-slate-200 rounded-lg px-2.5 py-1.5 flex items-center justify-between gap-2"
                          >
                            <span className="font-semibold text-slate-700">
                              {String(f.label || f.factor_key || 'Factor')}
                            </span>
                            <span className="text-slate-500 truncate">
                              {String(f.raw_value || '')}
                            </span>
                            <span className="font-mono font-bold text-emerald-700 shrink-0">
                              +{Number(f.contribution_points ?? 0).toFixed(1)} pts
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </section>

              {/* Lifecycle Actions & Officer Assignment */}
              <section className="rounded-xl border border-slate-200 p-4 space-y-3.5">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                    <ClipboardCheck className="w-4 h-4 text-emerald-600" />
                    Alert Lifecycle &amp; Officer Assignment
                  </h4>
                  <span className="text-[11px] text-slate-500">
                    Current: <strong>{lifecycle}</strong>
                  </span>
                </div>

                {terminal ? (
                  <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 text-xs text-slate-700">
                    <p className="font-semibold">
                      This alert is in terminal state ({lifecycle}).
                    </p>
                    {activeAlert.resolvedBy && (
                      <p className="mt-1 text-slate-500">
                        Closed by <strong>{activeAlert.resolvedBy}</strong>
                        {activeAlert.resolutionNotes ? ` — "${activeAlert.resolutionNotes}"` : ''}
                      </p>
                    )}
                  </div>
                ) : (
                  <>
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">
                        Operational Note / Resolution Reason
                      </label>
                      <input
                        type="text"
                        value={lifecycleNote}
                        onChange={(e) => setLifecycleNote(e.target.value)}
                        placeholder="Add verification note, assignment guidance, or resolution summary..."
                        className="w-full min-w-0 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-emerald-500"
                      />
                    </div>

                    {/* Assign Officer Row */}
                    <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-2 overflow-hidden">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                          <UserCheck className="w-3.5 h-3.5 text-sky-600 shrink-0" />
                          Assign to Authorized Officer
                        </span>
                        {!canAssign && (
                          <span className="text-[11px] text-amber-700 font-medium">
                            Reviewer / Admin role required
                          </span>
                        )}
                      </div>
                      <div className="flex flex-col sm:flex-row gap-2 min-w-0">
                        <select
                          aria-label="Select officer to assign"
                          value={selectedOfficerId}
                          onChange={(e) => setSelectedOfficerId(e.target.value)}
                          disabled={!canAssign || actionBusy !== null}
                          className="w-full sm:flex-1 min-w-0 truncate text-xs text-slate-900 border border-slate-300 rounded-lg px-2.5 py-2 bg-white disabled:bg-slate-100 disabled:text-slate-500 focus:outline-none focus:ring-2 focus:ring-sky-500"
                        >
                          <option value="">Select authorized officer...</option>
                          {officerOptions.map((opt) => (
                            <option key={opt.id} value={opt.id}>
                              {opt.label} — {opt.meta}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          disabled={!canAssign || !selectedOfficerId || actionBusy !== null}
                          onClick={() =>
                            void runAction(
                              'assign',
                              async () => {
                                await apiBridge.assignAlertOfficer(activeAlert.id, {
                                  officerId: selectedOfficerId,
                                  note: lifecycleNote || undefined,
                                  notifyChannels: ['in_app'],
                                });
                              },
                              'Officer assigned and notified via in-app channel.'
                            )
                          }
                          className="px-3.5 py-2 rounded-lg text-xs font-bold bg-sky-600 text-white hover:bg-sky-700 disabled:opacity-50 transition-colors shrink-0"
                        >
                          {actionBusy === 'assign' ? 'Assigning...' : 'Assign Officer'}
                        </button>
                      </div>
                    </div>

                    {/* Lifecycle Step Buttons */}
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      {lifecycle === 'New' && (
                        <button
                          type="button"
                          disabled={actionBusy !== null}
                          onClick={() =>
                            void runAction(
                              'acknowledge',
                              async () => {
                                await apiBridge.acknowledgeAlertLifecycle(
                                  activeAlert.id,
                                  lifecycleNote || undefined
                                );
                              },
                              'Alert acknowledged and logged in audit trail.'
                            )
                          }
                          className="px-3.5 py-2 rounded-lg text-xs font-bold bg-amber-600 text-white hover:bg-amber-700 disabled:opacity-50"
                        >
                          {actionBusy === 'acknowledge' ? 'Saving...' : 'Acknowledge Alert'}
                        </button>
                      )}

                      {(lifecycle === 'Acknowledged' || lifecycle === 'Assigned') && (
                        <button
                          type="button"
                          disabled={actionBusy !== null}
                          onClick={() =>
                            void runAction(
                              'in_progress',
                              async () => {
                                await apiBridge.transitionAlertLifecycle(activeAlert.id, {
                                  targetStatus: 'In Progress',
                                  note: lifecycleNote || undefined,
                                });
                              },
                              'Alert moved to In Progress.'
                            )
                          }
                          className="px-3.5 py-2 rounded-lg text-xs font-bold bg-indigo-600 text-white hover:bg-indigo-700 disabled:opacity-50"
                        >
                          {actionBusy === 'in_progress' ? 'Updating...' : 'Mark In Progress'}
                        </button>
                      )}

                      {lifecycle !== 'New' && (
                        <button
                          type="button"
                          disabled={actionBusy !== null}
                          onClick={() =>
                            void runAction(
                              'resolve',
                              async () => {
                                await apiBridge.transitionAlertLifecycle(activeAlert.id, {
                                  targetStatus: 'Resolved',
                                  note: lifecycleNote || 'Resolved after officer review.',
                                  responseStatus: 'Area Cleared',
                                });
                              },
                              'Alert marked as Resolved.'
                            )
                          }
                          className="px-3.5 py-2 rounded-lg text-xs font-bold bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-50"
                        >
                          {actionBusy === 'resolve' ? 'Closing...' : 'Resolve Alert'}
                        </button>
                      )}

                      <button
                        type="button"
                        disabled={!canDismiss || actionBusy !== null}
                        title={
                          canDismiss
                            ? 'Dismiss this alert with audit trail'
                            : 'Reviewer or Admin role required to dismiss alerts'
                        }
                        onClick={() =>
                          void runAction(
                            'dismiss',
                            async () => {
                              await apiBridge.transitionAlertLifecycle(activeAlert.id, {
                                targetStatus: 'Dismissed',
                                note: lifecycleNote || 'Dismissed after supervisory review.',
                                responseStatus: 'False Alarm',
                              });
                            },
                            'Alert dismissed and recorded in audit trail.'
                          )
                        }
                        className="px-3.5 py-2 rounded-lg text-xs font-semibold bg-slate-200 text-slate-800 hover:bg-slate-300 disabled:opacity-50"
                      >
                        {actionBusy === 'dismiss' ? 'Dismissing...' : 'Dismiss Alert'}
                      </button>
                    </div>
                  </>
                )}
              </section>

              {/* Explainable Advisory Recommendations */}
              <section className="rounded-xl border border-slate-200 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                    <Info className="w-4 h-4 text-emerald-600" />
                    Recommended Advisory Actions
                  </h4>
                  <span className="text-[11px] font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded">
                    Advisory Only • No Auto-Dispatch
                  </span>
                </div>
                <div className="space-y-2.5">
                  {(detail?.recommendations || activeAlert.recommendedActions || []).map((rec) => (
                    <div
                      key={rec.actionKey}
                      className="p-3 rounded-lg bg-slate-50 border border-slate-200 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-xs font-bold text-slate-900">{rec.title}</p>
                        <span
                          className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded ${
                            rec.priority === 'Critical'
                              ? 'bg-red-100 text-red-700'
                              : rec.priority === 'High'
                                ? 'bg-orange-100 text-orange-700'
                                : 'bg-slate-200 text-slate-700'
                          }`}
                        >
                          {rec.priority}
                        </span>
                      </div>
                      <p className="text-xs text-slate-600 leading-relaxed">{rec.description}</p>
                      {rec.evidenceBasis && (
                        <p className="text-[11px] text-slate-500">
                          Evidence basis: <span className="font-medium">{rec.evidenceBasis}</span>
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </section>

              {/* Notification Channels & Delivery Log */}
              <section className="rounded-xl border border-slate-200 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                    <Bell className="w-4 h-4 text-sky-600" />
                    Notification Channels &amp; Delivery Log
                  </h4>
                </div>

                {/* Channel availability badges */}
                {detail?.channelStatus && detail.channelStatus.length > 0 && (
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    {detail.channelStatus.map((ch) => (
                      <label
                        key={ch.channel}
                        className="flex items-start gap-2 p-2.5 rounded-lg border border-slate-200 bg-slate-50 cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          checked={selectedChannels.includes(ch.channel)}
                          onChange={() => handleToggleChannel(ch.channel)}
                          className="mt-0.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
                        />
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="text-xs font-bold uppercase text-slate-800">
                              {ch.channel === 'in_app' ? 'In-App' : ch.channel.toUpperCase()}
                            </span>
                            <span
                              className={`text-[10px] font-semibold px-1.5 py-0.5 rounded ${
                                ch.status === 'ready'
                                  ? 'bg-emerald-100 text-emerald-700'
                                  : ch.status === 'configuration_required'
                                    ? 'bg-amber-100 text-amber-800'
                                    : 'bg-slate-200 text-slate-600'
                              }`}
                            >
                              {ch.status === 'ready'
                                ? 'Ready'
                                : ch.status === 'configuration_required'
                                  ? 'Config Needed'
                                  : 'Disabled'}
                            </span>
                          </div>
                          <p className="text-[10px] text-slate-500 mt-0.5 leading-snug">
                            {ch.detail}
                          </p>
                        </div>
                      </label>
                    ))}
                  </div>
                )}

                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-slate-500">
                    Duplicate deliveries per alert, recipient, and channel are automatically skipped.
                  </span>
                  <button
                    type="button"
                    disabled={!canAssign || actionBusy !== null}
                    onClick={() =>
                      void runAction(
                        'notify',
                        async () => {
                          await apiBridge.dispatchAlertNotifications(activeAlert.id, {
                            channels: selectedChannels,
                          });
                        },
                        'Notification dispatch completed. Check delivery statuses below.'
                      )
                    }
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-slate-900 text-white hover:bg-slate-800 disabled:opacity-50 shrink-0"
                  >
                    <Send className="w-3.5 h-3.5" />
                    {actionBusy === 'notify' ? 'Sending...' : 'Dispatch Notification'}
                  </button>
                </div>

                {/* Delivery attempts table */}
                {detail?.deliveries && detail.deliveries.length > 0 ? (
                  <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
                    {detail.deliveries.map((d) => (
                      <div
                        key={d.id}
                        className="p-2.5 rounded-lg border border-slate-200 bg-white text-xs flex items-start justify-between gap-2"
                      >
                        <div className="min-w-0">
                          <p className="font-semibold text-slate-800">
                            {d.officerName}{' '}
                            <span className="text-[11px] font-normal text-slate-500">
                              via {d.channel === 'in_app' ? 'In-App' : d.channel.toUpperCase()} (attempt #{d.attemptNumber})
                            </span>
                          </p>
                          {d.detail && (
                            <p className="text-[11px] text-slate-600 mt-0.5">{d.detail}</p>
                          )}
                        </div>
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase border shrink-0 ${
                            DELIVERY_STATUS_CLASS[d.status] ||
                            'bg-slate-100 text-slate-700 border-slate-200'
                          }`}
                        >
                          {d.status}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500 italic">
                    No notification delivery attempts recorded for this alert yet.
                  </p>
                )}
              </section>

              {/* Audit History Timeline */}
              <section className="rounded-xl border border-slate-200 p-4 space-y-3">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                  <History className="w-4 h-4 text-slate-500" />
                  Audit Trail ({detail?.auditLogs.length || 0})
                </h4>
                {detail?.auditLogs && detail.auditLogs.length > 0 ? (
                  <ol className="space-y-2.5 border-l-2 border-slate-200 pl-3.5">
                    {detail.auditLogs.map((entry) => (
                      <li key={entry.id} className="relative text-xs">
                        <span className="w-2 h-2 rounded-full bg-emerald-600 absolute -left-[19px] top-1.5" />
                        <div className="flex flex-wrap items-center justify-between gap-1">
                          <span className="font-bold text-slate-900 capitalize">
                            {entry.action.replace(/_/g, ' ')}
                            {entry.fromStatus || entry.toStatus
                              ? ` (${entry.fromStatus || '—'} → ${entry.toStatus || '—'})`
                              : ''}
                          </span>
                          <span className="text-[10px] text-slate-400">
                            {new Date(entry.createdAt).toLocaleString()}
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-600 mt-0.5">
                          By <span className="font-semibold">{entry.actorName}</span>
                          {entry.actorRole ? ` [${entry.actorRole}]` : ''}
                        </p>
                        {entry.note && (
                          <p className="text-[11px] text-slate-700 mt-0.5 bg-slate-50 border border-slate-200 rounded px-2 py-1">
                            {entry.note}
                          </p>
                        )}
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="text-xs text-slate-500 italic">
                    No lifecycle audit entries recorded yet. Actions taken above will be logged here.
                  </p>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
