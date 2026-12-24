import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertDeliveryRecord,
  AlertDetailBundle,
  AlertNotification,
  ForestOfficerRecord,
  NightWatchDashboard,
  NightWatchEscalationEvent,
  NightWatchEscalationPolicy,
  NightWatchNotificationStatus,
  NightWatchSchedule,
  NightWatchZoneConfig,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { AuthenticatedUserProfile } from '../utils/authStorage';
import {
  canManageNightWatchPolicies,
  canManageNightWatchSchedules,
  canRetryDeliveryRecord,
  canRetryNightWatchNotifications,
  extractNightWatchEventMediaMeta,
  extractNightWatchMediaMeta,
  filterNightWatchAlerts,
  formatConfidencePercent,
  formatDeliveryStatus,
  formatEscalationLevel,
  summarizePolicyScope,
  summarizeScheduleWindow,
  validateEscalationPolicyInput,
  validateScheduleInput,
} from '../utils/nightWatchHelpers';
import { AuthImage } from './AuthImage';
import { NightWatchAlertDetailDrawer } from './NightWatchAlertDetailDrawer';
import {
  AlertTriangle,
  BellRing,
  Camera,
  CheckCircle2,
  Clock,
  MessageSquare,
  Moon,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Sliders,
  Zap,
} from 'lucide-react';

type NightWatchSubTab = 'overview' | 'alerts' | 'policies' | 'notifications';

interface NightWatchViewProps {
  currentUser: AuthenticatedUserProfile;
  selectedDistrict: string;
  onAlertsMutated?: () => void;
}

const SEVERITY_BADGE: Record<string, string> = {
  Critical: 'bg-red-950/80 text-red-300 border-red-700/70',
  High: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
  Medium: 'bg-sky-950/80 text-sky-300 border-sky-700/70',
  Low: 'bg-slate-800 text-slate-300 border-slate-700',
};

const DELIVERY_BADGE: Record<string, string> = {
  emerald: 'bg-emerald-950/70 text-emerald-300 border-emerald-700/60',
  sky: 'bg-sky-950/70 text-sky-300 border-sky-700/60',
  amber: 'bg-amber-950/70 text-amber-300 border-amber-700/60',
  red: 'bg-red-950/70 text-red-300 border-red-700/60',
  slate: 'bg-slate-800 text-slate-300 border-slate-700',
};

const LOCAL_NIGHT_WATCH_TEST_FOREST_RANGE =
  import.meta.env.DEV ? import.meta.env.VITE_NIGHT_WATCH_TEST_FOREST_RANGE?.trim() || null : null;

function formatTimestamp(value?: string | null): string {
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

export const NightWatchView: React.FC<NightWatchViewProps> = ({
  currentUser,
  onAlertsMutated,
}) => {
  const [subTab, setSubTab] = useState<NightWatchSubTab>('overview');
  const [dashboard, setDashboard] = useState<NightWatchDashboard | null>(null);
  const [alerts, setAlerts] = useState<AlertNotification[]>([]);
  const [schedules, setSchedules] = useState<NightWatchSchedule[]>([]);
  const [zones, setZones] = useState<NightWatchZoneConfig[]>([]);
  const [policies, setPolicies] = useState<NightWatchEscalationPolicy[]>([]);
  const [officers, setOfficers] = useState<ForestOfficerRecord[]>([]);
  const [notificationStatus, setNotificationStatus] = useState<NightWatchNotificationStatus | null>(
    null
  );
  const [deliveries, setDeliveries] = useState<AlertDeliveryRecord[]>([]);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [bannerMessage, setBannerMessage] = useState<{
    tone: 'emerald' | 'amber' | 'red';
    text: string;
  } | null>(null);

  // Alert table filters
  const [severityFilter, setSeverityFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [rangeFilter, setRangeFilter] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');

  // Delivery filter
  const [deliveryStatusFilter, setDeliveryStatusFilter] = useState<string>('all');
  const [deliveryChannelFilter, setDeliveryChannelFilter] = useState<string>('all');

  // Detail Drawer state
  const [selectedAlertId, setSelectedAlertId] = useState<string | null>(null);
  const [detailBundle, setDetailBundle] = useState<AlertDetailBundle | null>(null);
  const [detailEscalations, setDetailEscalations] = useState<NightWatchEscalationEvent[]>([]);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [actionBusy, setActionBusy] = useState<boolean>(false);
  const [actionError, setActionError] = useState<string | null>(null);

  // Schedule create form state
  const [showScheduleForm, setShowScheduleForm] = useState<boolean>(false);
  const [schedName, setSchedName] = useState<string>('');
  const [schedRange, setSchedRange] = useState<string>('');
  const [schedStart, setSchedStart] = useState<string>('23:00');
  const [schedEnd, setSchedEnd] = useState<string>('06:00');
  const [schedError, setSchedError] = useState<string | null>(null);

  // Escalation policy create form state
  const [showPolicyForm, setShowPolicyForm] = useState<boolean>(false);
  const [polName, setPolName] = useState<string>('');
  const [polRange, setPolRange] = useState<string>('');
  const [polMinSeverity, setPolMinSeverity] = useState<'Low' | 'Medium' | 'High' | 'Critical'>(
    'High'
  );
  const [polTimeout, setPolTimeout] = useState<number>(10);
  const [polMaxLevels, setPolMaxLevels] = useState<number>(3);
  const [polPrimaryId, setPolPrimaryId] = useState<string>('');
  const [polBackupId, setPolBackupId] = useState<string>('');
  const [polSupervisorId, setPolSupervisorId] = useState<string>('');
  const [polUseWhatsapp, setPolUseWhatsapp] = useState<boolean>(true);
  const [polCriticalImmediate, setPolCriticalImmediate] = useState<boolean>(true);
  const [polError, setPolError] = useState<string | null>(null);

  const [sweepBusy, setSweepBusy] = useState<boolean>(false);
  const [retryingDeliveryId, setRetryingDeliveryId] = useState<string | null>(null);

  const canManageSched = canManageNightWatchSchedules(currentUser);
  const canManagePol = canManageNightWatchPolicies(currentUser);
  const canRetry = canRetryNightWatchNotifications(currentUser);

  const loadAll = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const [dashRes, alertsRes, schedRes, zonesRes, polRes, notifStatusRes, delivRes, officersRes] =
        await Promise.allSettled([
          apiBridge.getNightWatchDashboard(LOCAL_NIGHT_WATCH_TEST_FOREST_RANGE ?? undefined),
          apiBridge.getNightWatchAlerts({ pageSize: 100 }),
          apiBridge.getNightWatchSchedules(),
          apiBridge.getNightWatchZones(),
          apiBridge.getNightWatchEscalationPolicies(),
          apiBridge.getNightWatchNotificationStatus(),
          apiBridge.getNightWatchNotifications({ pageSize: 100 }),
          apiBridge.getForestOfficers(),
        ]);

      if (dashRes.status === 'fulfilled') setDashboard(dashRes.value);
      else throw dashRes.reason;

      if (alertsRes.status === 'fulfilled') setAlerts(alertsRes.value.items);
      if (schedRes.status === 'fulfilled') setSchedules(schedRes.value);
      if (zonesRes.status === 'fulfilled') setZones(zonesRes.value);
      if (polRes.status === 'fulfilled') setPolicies(polRes.value);
      if (notifStatusRes.status === 'fulfilled') setNotificationStatus(notifStatusRes.value);
      if (delivRes.status === 'fulfilled') setDeliveries(delivRes.value.items);
      if (officersRes.status === 'fulfilled') setOfficers(officersRes.value);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to load Night Watch telemetry.';
      setLoadError(msg);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadAlertDetail = useCallback(async (alertId: string) => {
    setDetailLoading(true);
    setActionError(null);
    try {
      const [bundle, escalations] = await Promise.all([
        apiBridge.getNightWatchAlertDetail(alertId),
        apiBridge.getNightWatchAlertEscalations(alertId),
      ]);
      setDetailBundle(bundle);
      setDetailEscalations(escalations);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to load alert details.');
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const openAlertDrawer = (alertId: string) => {
    setSelectedAlertId(alertId);
    setDetailBundle(null);
    setDetailEscalations([]);
    void loadAlertDetail(alertId);
  };

  const handlePerformAlertAction = async (
    action: 'acknowledge' | 'investigate' | 'action-taken' | 'resolve' | 'escalate',
    remarks: string,
    targetOfficerId?: string
  ) => {
    if (!selectedAlertId) return;
    setActionBusy(true);
    setActionError(null);
    try {
      await apiBridge.performNightWatchAlertAction(selectedAlertId, action, {
        remarks,
        targetOfficerId,
      });
      await Promise.all([loadAlertDetail(selectedAlertId), loadAll()]);
      onAlertsMutated?.();
      setBannerMessage({
        tone: 'emerald',
        text: `Alert updated (${action.replace('-', ' ')}). Audit log recorded.`,
      });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Unable to execute officer action.');
    } finally {
      setActionBusy(false);
    }
  };

  const handleRetryDelivery = async (deliveryId: string) => {
    setRetryingDeliveryId(deliveryId);
    try {
      const updated = await apiBridge.retryNightWatchNotification(deliveryId);
      setBannerMessage({
        tone: updated.status === 'SENT' || updated.status === 'DELIVERED' ? 'emerald' : 'amber',
        text: `Retry processed for ${updated.officerName} (${updated.channel}): ${formatDeliveryStatus(updated.status).label}.`,
      });
      await loadAll();
      if (selectedAlertId) {
        await loadAlertDetail(selectedAlertId);
      }
    } catch (err) {
      setBannerMessage({
        tone: 'red',
        text: err instanceof Error ? err.message : 'Notification retry failed.',
      });
    } finally {
      setRetryingDeliveryId(null);
    }
  };

  const handleEvaluateEscalations = async () => {
    setSweepBusy(true);
    try {
      const result = await apiBridge.evaluateNightWatchEscalations();
      setBannerMessage({
        tone: result.escalatedCount > 0 ? 'amber' : 'emerald',
        text: `Escalation evaluation complete: checked ${result.evaluatedAlerts} alert(s), triggered ${result.escalatedCount} escalation(s).`,
      });
      await loadAll();
    } catch (err) {
      setBannerMessage({
        tone: 'red',
        text: err instanceof Error ? err.message : 'Escalation evaluation failed.',
      });
    } finally {
      setSweepBusy(false);
    }
  };

  const handleProcessRetries = async () => {
    setSweepBusy(true);
    try {
      const result = await apiBridge.processDueNightWatchRetries();
      setBannerMessage({
        tone: 'emerald',
        text: `Retry sweep complete: ${result.processedCount} processed (${result.sentCount} sent, ${result.rescheduledCount} rescheduled, ${result.deadLetteredCount} dead-lettered).`,
      });
      await loadAll();
    } catch (err) {
      setBannerMessage({
        tone: 'red',
        text: err instanceof Error ? err.message : 'Retry sweep failed.',
      });
    } finally {
      setSweepBusy(false);
    }
  };

  const handleCreateSchedule = async (e: React.FormEvent) => {
    e.preventDefault();
    const validationErr = validateScheduleInput({
      name: schedName,
      startTime: schedStart,
      endTime: schedEnd,
      daysOfWeek: [0, 1, 2, 3, 4, 5, 6],
    });
    if (validationErr) {
      setSchedError(validationErr);
      return;
    }
    setSchedError(null);
    try {
      await apiBridge.createNightWatchSchedule({
        name: schedName,
        forestRange: schedRange || null,
        startTime: schedStart,
        endTime: schedEnd,
        timezone: 'Asia/Kolkata',
        daysOfWeek: [0, 1, 2, 3, 4, 5, 6],
        isEnabled: true,
      });
      setSchedName('');
      setSchedRange('');
      setShowScheduleForm(false);
      setBannerMessage({ tone: 'emerald', text: 'Night Watch schedule created.' });
      await loadAll();
    } catch (err) {
      setSchedError(err instanceof Error ? err.message : 'Unable to create schedule.');
    }
  };

  const handleToggleSchedule = async (schedule: NightWatchSchedule) => {
    try {
      await apiBridge.updateNightWatchSchedule(schedule.id, { isEnabled: !schedule.isEnabled });
      await loadAll();
    } catch (err) {
      setBannerMessage({
        tone: 'red',
        text: err instanceof Error ? err.message : 'Unable to update schedule.',
      });
    }
  };

  const handleScheduleOverride = async (
    schedule: NightWatchSchedule,
    overrideMode: 'automatic' | 'force_on' | 'force_off'
  ) => {
    try {
      await apiBridge.updateNightWatchSchedule(schedule.id, {
        overrideMode,
        overrideReason: overrideMode === 'automatic' ? null : `Manual ${overrideMode} from Night Watch console`,
      });
      await loadAll();
    } catch (err) {
      setBannerMessage({
        tone: 'red',
        text: err instanceof Error ? err.message : 'Unable to change override mode.',
      });
    }
  };

  const handleCreatePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    const channels = polUseWhatsapp ? ['in_app', 'whatsapp'] : ['in_app'];
    const validationErr = validateEscalationPolicyInput({
      name: polName,
      ackTimeoutMinutes: polTimeout,
      maxEscalationLevels: polMaxLevels,
      channels,
    });
    if (validationErr) {
      setPolError(validationErr);
      return;
    }
    setPolError(null);
    try {
      await apiBridge.createNightWatchEscalationPolicy({
        name: polName,
        forestRange: polRange || null,
        minSeverity: polMinSeverity,
        ackTimeoutMinutes: polTimeout,
        maxEscalationLevels: polMaxLevels,
        primaryOfficerId: polPrimaryId || null,
        backupOfficerId: polBackupId || null,
        supervisorOfficerId: polSupervisorId || null,
        channels,
        criticalImmediateSupervisor: polCriticalImmediate,
        isEnabled: true,
      });
      setPolName('');
      setPolRange('');
      setShowPolicyForm(false);
      setBannerMessage({ tone: 'emerald', text: 'Escalation policy created.' });
      await loadAll();
    } catch (err) {
      setPolError(err instanceof Error ? err.message : 'Unable to create escalation policy.');
    }
  };

  const handleTogglePolicy = async (policy: NightWatchEscalationPolicy) => {
    try {
      await apiBridge.updateNightWatchEscalationPolicy(policy.id, { isEnabled: !policy.isEnabled });
      await loadAll();
    } catch (err) {
      setBannerMessage({
        tone: 'red',
        text: err instanceof Error ? err.message : 'Unable to update escalation policy.',
      });
    }
  };

  const availableRanges = useMemo(() => {
    const set = new Set<string>();
    for (const a of alerts) if (a.forestRange) set.add(a.forestRange);
    for (const o of officers) if (o.forestRange) set.add(o.forestRange);
    return Array.from(set).sort();
  }, [alerts, officers]);

  const filteredAlerts = useMemo(
    () =>
      filterNightWatchAlerts(alerts, {
        severity: severityFilter,
        lifecycleStatus: statusFilter,
        forestRange: rangeFilter,
        search: searchQuery,
      }),
    [alerts, severityFilter, statusFilter, rangeFilter, searchQuery]
  );

  const filteredDeliveries = useMemo(() => {
    return deliveries.filter((d) => {
      if (deliveryStatusFilter !== 'all') {
        if ((d.status || '').toUpperCase() !== deliveryStatusFilter.toUpperCase()) return false;
      }
      if (deliveryChannelFilter !== 'all') {
        if ((d.channel || '').toLowerCase() !== deliveryChannelFilter.toLowerCase()) return false;
      }
      return true;
    });
  }, [deliveries, deliveryStatusFilter, deliveryChannelFilter]);

  const officerNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const o of officers) map.set(o.id, `${o.name} (${o.role})`);
    return map;
  }, [officers]);

  const status = dashboard?.status;
  const testRangeSchedule = LOCAL_NIGHT_WATCH_TEST_FOREST_RANGE
    ? schedules.find(
        (schedule) =>
          schedule.forestRange?.trim().toLowerCase() ===
          LOCAL_NIGHT_WATCH_TEST_FOREST_RANGE.toLowerCase()
      )
    : undefined;
  const monitoringWindowStart =
    testRangeSchedule?.startTime ?? status?.windowStartTime ?? '23:00';
  const monitoringWindowEnd = testRangeSchedule?.endTime ?? status?.windowEndTime ?? '06:00';
  const monitoringTimezone = testRangeSchedule?.timezone ?? status?.timezone ?? 'Asia/Kolkata';

  return (
    <div className="p-4 sm:p-6 lg:p-8 max-w-7xl mx-auto space-y-6" data-testid="night-watch-view">
      {/* Header Bar */}
      <div className="space-y-4 border-b border-slate-800 pb-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono uppercase tracking-wider text-emerald-400 font-semibold">
              <Moon className="w-3.5 h-3.5" />
              <span>Night Watch Command</span>
              <span className="text-slate-600">·</span>
              <span className={status?.active ? 'text-emerald-300' : 'text-slate-400'}>
                {status ? (status.active ? 'Active Window' : 'Standby') : 'Checking Schedule'}
              </span>
            </div>
            <h1 className="text-xl sm:text-2xl font-bold text-white tracking-tight mt-1">
              Night Watch & Smart Emergency Escalation
            </h1>
            <p className="text-xs text-slate-400 mt-1">
              Restricted-hours wildlife surveillance, Meta WhatsApp Cloud delivery tracking, and timed officer escalation.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            disabled={isLoading}
            className="self-start sm:self-auto px-3 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-200 text-xs font-semibold flex items-center gap-1.5 whitespace-nowrap transition shrink-0"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>

        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
          <div className="inline-flex items-center bg-slate-900 border border-slate-800 p-1 rounded-xl">
            {(
              [
                { id: 'overview', label: 'Live Overview', icon: Moon },
                { id: 'alerts', label: `Alerts (${alerts.length})`, icon: BellRing },
                { id: 'policies', label: 'Schedules & Escalation', icon: Sliders },
                { id: 'notifications', label: 'Notification Monitor', icon: MessageSquare },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const active = subTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setSubTab(tab.id)}
                  data-testid={`nw-subtab-${tab.id}`}
                  className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold whitespace-nowrap transition ${
                    active
                      ? 'bg-emerald-600 text-white'
                      : 'text-slate-400 hover:text-white hover:bg-slate-800/70'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5 shrink-0" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Feedback & Error Banners */}
      {bannerMessage && (
        <div
          role="status"
          className={`px-4 py-3 rounded-xl border text-xs flex items-center justify-between gap-3 ${
            bannerMessage.tone === 'emerald'
              ? 'bg-emerald-950/60 border-emerald-700/70 text-emerald-100'
              : bannerMessage.tone === 'amber'
                ? 'bg-amber-950/60 border-amber-700/70 text-amber-100'
                : 'bg-red-950/60 border-red-700/70 text-red-100'
          }`}
        >
          <span>{bannerMessage.text}</span>
          <button
            type="button"
            onClick={() => setBannerMessage(null)}
            className="text-current opacity-75 hover:opacity-100 font-semibold"
          >
            Dismiss
          </button>
        </div>
      )}

      {loadError && (
        <div
          role="alert"
          className="px-4 py-3 rounded-xl bg-red-950/70 border border-red-700/70 text-red-100 text-xs flex items-center justify-between gap-3"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
            <span>{loadError}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="px-3 py-1 rounded-lg bg-red-800 hover:bg-red-700 text-white font-semibold"
          >
            Retry
          </button>
        </div>
      )}

      {/* SUB-TAB 1: LIVE OVERVIEW */}
      {subTab === 'overview' && (
        <div className="space-y-6">
          {/* Status Strip: Schedule Window + WhatsApp Provider Readiness */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex items-start justify-between gap-4">
              <div className="space-y-1">
                <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400">
                  Monitoring Schedule Status
                </div>
                <div className="text-base font-bold text-white flex items-center gap-2">
                  <span
                    className={`w-2 h-2 rounded-full ${
                      status?.active ? 'bg-emerald-400' : 'bg-slate-500'
                    }`}
                  />
                  {status?.active ? 'Night Watch Active' : 'Outside Restricted Window'}
                </div>
                <p className="text-xs text-slate-400">
                  {status?.reason || 'Evaluating configured Night Watch schedules…'}
                </p>
              </div>
              <div className="text-right font-mono text-xs shrink-0">
                <div className="text-slate-200 font-semibold">
                  {`${monitoringWindowStart} – ${monitoringWindowEnd}`}
                </div>
                <div className="text-[11px] text-slate-400 mt-0.5">
                  {monitoringTimezone} · Mode: {status?.mode || 'automatic'}
                </div>
              </div>
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex items-start justify-between gap-4">
              <div className="space-y-1">
                <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400">
                  Meta WhatsApp Cloud API
                </div>
                <div className="text-base font-bold text-white flex items-center gap-2">
                  <span
                    className={`w-2 h-2 rounded-full ${
                      dashboard?.whatsappProvider.status === 'ready'
                        ? 'bg-emerald-400'
                        : dashboard?.whatsappProvider.status === 'configuration_required'
                          ? 'bg-amber-400'
                          : 'bg-slate-500'
                    }`}
                  />
                  {dashboard?.whatsappProvider.status === 'ready'
                    ? 'Provider Ready'
                    : dashboard?.whatsappProvider.status === 'configuration_required'
                      ? 'Credentials Required'
                      : 'Provider Disabled'}
                </div>
                <p className="text-xs text-slate-400">
                  {dashboard?.whatsappProvider.detail ||
                    'In-app notifications remain active; configure Meta Cloud API credentials to enable WhatsApp.'}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSubTab('notifications')}
                className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 font-semibold shrink-0 transition"
              >
                Inspect
              </button>
            </div>
          </div>

          {/* KPI Strip */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
            {[
              {
                label: 'Active Night Alerts',
                value: dashboard?.activeNightAlertsCount ?? 0,
                accent: 'text-white',
              },
              {
                label: 'Unacknowledged',
                value: dashboard?.unacknowledgedNightAlertsCount ?? 0,
                accent:
                  (dashboard?.unacknowledgedNightAlertsCount ?? 0) > 0
                    ? 'text-red-400'
                    : 'text-emerald-400',
              },
              {
                label: 'Escalated',
                value: dashboard?.escalatedNightAlertsCount ?? 0,
                accent:
                  (dashboard?.escalatedNightAlertsCount ?? 0) > 0
                    ? 'text-amber-300'
                    : 'text-slate-200',
              },
              {
                label: 'Failed / Retrying',
                value: dashboard?.failedDeliveriesCount ?? 0,
                accent:
                  (dashboard?.failedDeliveriesCount ?? 0) > 0
                    ? 'text-red-300'
                    : 'text-slate-200',
              },
              {
                label: 'WhatsApp Sent',
                value: dashboard?.sentWhatsappCount ?? 0,
                accent: 'text-sky-300',
              },
              {
                label: 'Monitored Zones',
                value: dashboard?.monitoredZonesCount ?? zones.filter((z) => z.isMonitored).length,
                accent: 'text-emerald-300',
              },
            ].map((kpi) => (
              <div
                key={kpi.label}
                className="bg-slate-900 border border-slate-800 rounded-xl p-4"
              >
                <div className="text-[11px] text-slate-400 font-medium">{kpi.label}</div>
                <div className={`text-2xl font-bold tabular-nums mt-1.5 ${kpi.accent}`}>
                  {kpi.value}
                </div>
              </div>
            ))}
          </div>

          {/* Active Alerts Quick List + Recent Evaluated Events */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <section className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between">
                <h2 className="text-sm font-bold text-white">Recent Night Watch Alerts</h2>
                <button
                  type="button"
                  onClick={() => setSubTab('alerts')}
                  className="text-xs text-emerald-400 hover:text-emerald-300 font-semibold"
                >
                  View all →
                </button>
              </div>
              {!(dashboard?.recentAlerts.length || alerts.length) ? (
                <div className="p-6 text-center text-xs text-slate-400">
                  No Night Watch emergency alerts recorded yet.
                </div>
              ) : (
                <div className="divide-y divide-slate-800">
                  {(dashboard?.recentAlerts.length ? dashboard.recentAlerts : alerts)
                    .slice(0, 6)
                    .map((alert) => {
                      const media = extractNightWatchMediaMeta(alert, apiBridge.getApiBaseUrl());
                      return (
                        <button
                          key={alert.id}
                          type="button"
                          onClick={() => openAlertDrawer(alert.id)}
                          className="w-full text-left px-4 py-3 hover:bg-slate-800/50 transition flex items-start justify-between gap-3"
                        >
                          <div className="flex items-start gap-3 min-w-0">
                            {media.preferredImageUrl ? (
                              <div className="w-14 h-14 rounded-lg overflow-hidden bg-slate-950 border border-slate-800 shrink-0">
                                <AuthImage
                                  src={media.preferredImageUrl}
                                  alt={`${media.commonName || alert.species} capture`}
                                  className="w-full h-full object-cover"
                                />
                              </div>
                            ) : (
                              <div
                                className="w-14 h-14 rounded-lg bg-slate-950 border border-dashed border-slate-800 shrink-0 flex items-center justify-center text-slate-600"
                                title="No captured image"
                              >
                                <Camera className="w-4 h-4" />
                              </div>
                            )}
                            <div className="min-w-0 space-y-1">
                              <div className="flex items-center gap-2 flex-wrap">
                                <span
                                  className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${
                                    SEVERITY_BADGE[alert.severity] || SEVERITY_BADGE.Low
                                  }`}
                                >
                                  {alert.severity}
                                </span>
                                <span className="text-xs font-semibold text-white truncate">
                                  {media.commonName || alert.species} · {alert.affectedVillage}
                                </span>
                                {media.needsReview && (
                                  <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-950/70 text-amber-300 border border-amber-700/60">
                                    Review
                                  </span>
                                )}
                              </div>
                              {media.scientificName && (
                                <div className="text-[11px] italic text-slate-400 truncate">
                                  {media.scientificName}
                                  {(media.classificationConfidence ?? media.speciesConfidence) !== null
                                    ? ` · ${formatConfidencePercent(
                                        media.classificationConfidence ?? media.speciesConfidence
                                      )}`
                                    : ''}
                                </div>
                              )}
                              <div className="text-[11px] text-slate-400 truncate">
                                {media.cameraCode ? `${media.cameraCode} · ` : ''}
                                {alert.forestRange || alert.district} · Officer:{' '}
                                {alert.assignedOfficer || 'Unassigned'} ·{' '}
                                {alert.acknowledged ? 'Acknowledged' : 'Pending Ack'}
                              </div>
                            </div>
                          </div>
                          <div className="text-right shrink-0">
                            <div className="text-[11px] font-mono text-slate-300">
                              {alert.lifecycleStatus || 'New'}
                            </div>
                            <div className="text-[10px] font-mono text-slate-500 mt-0.5">
                              {formatTimestamp(alert.triggeredAt || alert.alertTime)}
                            </div>
                          </div>
                        </button>
                      );
                    })}
                </div>
              )}
            </section>

            <section className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
              <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between">
                <h2 className="text-sm font-bold text-white">Recent Evaluated Night Events</h2>
                <span className="text-[11px] font-mono text-slate-400">
                  24h Total: {dashboard?.last24hEventsCount ?? 0}
                </span>
              </div>
              {!dashboard?.recentEvents.length ? (
                <div className="p-6 text-center text-xs text-slate-400">
                  No Night Watch detection events evaluated in the last 24 hours.
                </div>
              ) : (
                <div className="divide-y divide-slate-800">
                  {dashboard.recentEvents.slice(0, 6).map((ev) => {
                    const media = extractNightWatchEventMediaMeta(ev, apiBridge.getApiBaseUrl());
                    return (
                      <div
                        key={ev.id}
                        className="px-4 py-3 flex items-start justify-between gap-3 text-xs"
                      >
                        <div className="flex items-start gap-3 min-w-0">
                          {media.preferredImageUrl ? (
                            <div className="w-12 h-12 rounded-lg overflow-hidden bg-slate-950 border border-slate-800 shrink-0">
                              <AuthImage
                                src={media.preferredImageUrl}
                                alt={`${ev.species} capture`}
                                className="w-full h-full object-cover"
                              />
                            </div>
                          ) : (
                            <div
                              className="w-12 h-12 rounded-lg bg-slate-950 border border-dashed border-slate-800 shrink-0 flex items-center justify-center text-slate-600"
                              title="No captured image"
                            >
                              <Camera className="w-4 h-4" />
                            </div>
                          )}
                          <div className="min-w-0">
                            <div className="font-semibold text-white flex items-center gap-1.5 flex-wrap">
                              <span>{ev.species}</span>
                              <span className="text-slate-400 font-normal">
                                via {media.cameraCode || ev.sourceType} ({Math.round(ev.confidence * 100)}%)
                              </span>
                              {media.needsReview && (
                                <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-950/70 text-amber-300 border border-amber-700/60">
                                  Review
                                </span>
                              )}
                            </div>
                            {media.scientificName && (
                              <div className="text-[11px] italic text-slate-400 truncate">
                                {media.scientificName}
                              </div>
                            )}
                            <div className="text-[11px] text-slate-400 truncate mt-0.5">
                              {ev.zoneName || ev.forestRange || 'Monitored Sector'} ·{' '}
                              {ev.decisionReason}
                            </div>
                          </div>
                        </div>
                        <div className="text-right shrink-0">
                          <div className="font-mono text-slate-200 tabular-nums">
                            Score {Math.round(ev.riskScore)}
                          </div>
                          <div className="text-[10px] font-mono text-slate-500">
                            {ev.processingStatus}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </div>
        </div>
      )}

      {/* SUB-TAB 2: ALERTS & OFFICER RESPONSE */}
      {subTab === 'alerts' && (
        <div className="space-y-4">
          {/* Filter Bar */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search species, zone, officer…"
                aria-label="Search Night Watch alerts"
                className="w-full bg-slate-950 border border-slate-700 rounded-lg pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
              />
            </div>
            <select
              aria-label="Filter by severity"
              value={severityFilter}
              onChange={(e) => setSeverityFilter(e.target.value)}
              className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
            >
              <option value="all">All Severities</option>
              <option value="Critical">Critical</option>
              <option value="High">High</option>
              <option value="Medium">Medium</option>
              <option value="Low">Low</option>
            </select>
            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
            >
              <option value="all">All Lifecycle States</option>
              <option value="unacknowledged">Unacknowledged Only</option>
              <option value="active">All Active</option>
              <option value="New">New</option>
              <option value="Acknowledged">Acknowledged</option>
              <option value="In Progress">In Progress</option>
              <option value="Resolved">Resolved</option>
            </select>
            <select
              aria-label="Filter by forest range"
              value={rangeFilter}
              onChange={(e) => setRangeFilter(e.target.value)}
              className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
            >
              <option value="all">All Forest Ranges</option>
              {availableRanges.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>

          {/* Alerts Table */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] font-mono uppercase text-slate-400">
                  <th className="py-3 px-4">Severity</th>
                  <th className="py-3 px-4">Species & Zone</th>
                  <th className="py-3 px-4">Range</th>
                  <th className="py-3 px-4">Assigned Officer</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Triggered</th>
                  <th className="py-3 px-4 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {filteredAlerts.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-8 text-center text-slate-400">
                      No Night Watch alerts match the active filters.
                    </td>
                  </tr>
                ) : (
                  filteredAlerts.map((alert) => {
                    const media = extractNightWatchMediaMeta(alert, apiBridge.getApiBaseUrl());
                    return (
                      <tr
                        key={alert.id}
                        className="hover:bg-slate-800/40 transition cursor-pointer"
                        onClick={() => openAlertDrawer(alert.id)}
                        data-testid={`nw-alert-row-${alert.id}`}
                      >
                        <td className="py-3 px-4 whitespace-nowrap">
                          <span
                            className={`text-[10px] font-semibold px-2 py-0.5 rounded border ${
                              SEVERITY_BADGE[alert.severity] || SEVERITY_BADGE.Low
                            }`}
                          >
                            {alert.severity}
                          </span>
                        </td>
                        <td className="py-3 px-4">
                          <div className="flex items-center gap-2.5">
                            {media.preferredImageUrl ? (
                              <div className="w-11 h-11 rounded-lg overflow-hidden bg-slate-950 border border-slate-800 shrink-0">
                                <AuthImage
                                  src={media.preferredImageUrl}
                                  alt={`${media.commonName || alert.species} capture`}
                                  className="w-full h-full object-cover"
                                />
                              </div>
                            ) : (
                              <div
                                className="w-11 h-11 rounded-lg bg-slate-950 border border-dashed border-slate-800 shrink-0 flex items-center justify-center text-slate-600"
                                title="No capture"
                              >
                                <Camera className="w-3.5 h-3.5" />
                              </div>
                            )}
                            <div className="min-w-0">
                              <div className="font-semibold text-white flex items-center gap-1.5 flex-wrap">
                                <span>{media.commonName || alert.species}</span>
                                {(media.classificationConfidence ?? media.speciesConfidence) !== null && (
                                  <span className="font-mono text-[10px] text-emerald-300">
                                    {formatConfidencePercent(
                                      media.classificationConfidence ?? media.speciesConfidence
                                    )}
                                  </span>
                                )}
                                {media.needsReview && (
                                  <span className="text-[10px] font-semibold px-1 py-0.5 rounded bg-amber-950/70 text-amber-300 border border-amber-700/60">
                                    Review
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-slate-400 truncate">
                                {media.scientificName ? (
                                  <span className="italic mr-1">{media.scientificName} ·</span>
                                ) : null}
                                {alert.affectedVillage}
                                {media.cameraCode ? ` · ${media.cameraCode}` : ''}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td className="py-3 px-4 text-slate-300">
                          {alert.forestRange || alert.district}
                        </td>
                        <td className="py-3 px-4 text-slate-200">
                          {alert.assignedOfficer || 'Unassigned'}
                        </td>
                        <td className="py-3 px-4">
                          <div className="font-medium text-slate-100">
                            {alert.lifecycleStatus || 'New'}
                          </div>
                          <div className="text-[10px] text-slate-400">
                            {alert.acknowledged ? 'Ack received' : 'Awaiting ack'}
                          </div>
                        </td>
                        <td className="py-3 px-4 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                          {formatTimestamp(alert.triggeredAt || alert.alertTime)}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openAlertDrawer(alert.id);
                            }}
                            className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-emerald-600 text-slate-200 hover:text-white text-[11px] font-semibold transition"
                          >
                            Open
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* SUB-TAB 3: SCHEDULES & ESCALATION POLICIES */}
      {subTab === 'policies' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Monitoring Schedules Column */}
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-white flex items-center gap-2">
                  <Clock className="w-4 h-4 text-emerald-400" />
                  Monitoring Schedules ({schedules.length})
                </h2>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  Configure restricted night hours and manual force-on/force-off overrides.
                </p>
              </div>
              {canManageSched && (
                <button
                  type="button"
                  onClick={() => setShowScheduleForm((v) => !v)}
                  className="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold flex items-center gap-1 whitespace-nowrap shrink-0 transition"
                >
                  <Plus className="w-3.5 h-3.5 shrink-0" />
                  New Schedule
                </button>
              )}
            </div>

            {showScheduleForm && canManageSched && (
              <form
                onSubmit={(e) => void handleCreateSchedule(e)}
                className="bg-slate-950 border border-slate-800 rounded-xl p-3.5 space-y-3 text-xs"
              >
                {schedError && (
                  <div className="text-red-300 bg-red-950/60 border border-red-800/70 rounded-lg px-2.5 py-1.5">
                    {schedError}
                  </div>
                )}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <input
                    type="text"
                    required
                    value={schedName}
                    onChange={(e) => setSchedName(e.target.value)}
                    placeholder="Schedule name (e.g., Maddur Night Watch)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                  />
                  <input
                    type="text"
                    value={schedRange}
                    onChange={(e) => setSchedRange(e.target.value)}
                    placeholder="Forest range (optional, blank = global)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                  />
                  <input
                    type="text"
                    value={schedStart}
                    onChange={(e) => setSchedStart(e.target.value)}
                    placeholder="Start HH:MM (23:00)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                  />
                  <input
                    type="text"
                    value={schedEnd}
                    onChange={(e) => setSchedEnd(e.target.value)}
                    placeholder="End HH:MM (06:00)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                  />
                </div>
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setShowScheduleForm(false)}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold"
                  >
                    Save Schedule
                  </button>
                </div>
              </form>
            )}

            <div className="space-y-2.5">
              {schedules.length === 0 ? (
                <div className="text-xs text-slate-400 py-4 text-center">
                  Using default automatic 23:00 – 06:00 IST window. Create a schedule to customize per range.
                </div>
              ) : (
                schedules.map((sched) => (
                  <div
                    key={sched.id}
                    className="bg-slate-950/70 border border-slate-800 rounded-xl p-3.5 space-y-2.5 text-xs"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <div className="font-semibold text-white">{sched.name}</div>
                        <div className="text-[11px] text-slate-400 font-mono mt-0.5">
                          {summarizeScheduleWindow(sched)} ·{' '}
                          {sched.forestRange || 'Division-wide Default'}
                        </div>
                      </div>
                      {canManageSched && (
                        <button
                          type="button"
                          onClick={() => void handleToggleSchedule(sched)}
                          className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition ${
                            sched.isEnabled
                              ? 'bg-emerald-950/70 text-emerald-300 border-emerald-700/60'
                              : 'bg-slate-800 text-slate-400 border-slate-700'
                          }`}
                        >
                          {sched.isEnabled ? 'Enabled' : 'Disabled'}
                        </button>
                      )}
                    </div>
                    {canManageSched && (
                      <div className="flex items-center gap-1.5 pt-1 border-t border-slate-800/80">
                        <span className="text-[11px] text-slate-400 mr-1">Override:</span>
                        {(['automatic', 'force_on', 'force_off'] as const).map((mode) => (
                          <button
                            key={mode}
                            type="button"
                            onClick={() => void handleScheduleOverride(sched, mode)}
                            className={`px-2 py-0.5 rounded text-[11px] font-mono transition ${
                              sched.overrideMode === mode
                                ? 'bg-emerald-600 text-white'
                                : 'bg-slate-900 text-slate-400 hover:text-white border border-slate-800'
                            }`}
                          >
                            {mode}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </section>

          {/* Escalation Policies Column */}
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-white flex items-center gap-2">
                  <ShieldAlert className="w-4 h-4 text-amber-400" />
                  Escalation Policies ({policies.length})
                </h2>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  Primary → Backup → Supervisor timeout chains and notification channels.
                </p>
              </div>
              {canManagePol && (
                <button
                  type="button"
                  onClick={() => setShowPolicyForm((v) => !v)}
                  data-testid="nw-new-policy-btn"
                  className="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold flex items-center gap-1 whitespace-nowrap shrink-0 transition"
                >
                  <Plus className="w-3.5 h-3.5 shrink-0" />
                  New Policy
                </button>
              )}
            </div>

            {showPolicyForm && canManagePol && (
              <form
                onSubmit={(e) => void handleCreatePolicy(e)}
                className="bg-slate-950 border border-slate-800 rounded-xl p-3.5 space-y-3 text-xs"
                data-testid="nw-policy-form"
              >
                {polError && (
                  <div className="text-red-300 bg-red-950/60 border border-red-800/70 rounded-lg px-2.5 py-1.5">
                    {polError}
                  </div>
                )}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <input
                    type="text"
                    required
                    value={polName}
                    onChange={(e) => setPolName(e.target.value)}
                    placeholder="Policy name"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                  />
                  <input
                    type="text"
                    value={polRange}
                    onChange={(e) => setPolRange(e.target.value)}
                    placeholder="Forest range (optional)"
                    className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                  />
                  <label className="flex flex-col gap-1">
                    <span className="text-[11px] text-slate-400">Ack Timeout (min)</span>
                    <input
                      type="number"
                      min={1}
                      max={180}
                      value={polTimeout}
                      onChange={(e) => setPolTimeout(Number(e.target.value))}
                      className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                    />
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[11px] text-slate-400">Min Severity</span>
                    <select
                      value={polMinSeverity}
                      onChange={(e) =>
                        setPolMinSeverity(
                          e.target.value as 'Low' | 'Medium' | 'High' | 'Critical'
                        )
                      }
                      className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                    >
                      <option value="Critical">Critical</option>
                      <option value="High">High</option>
                      <option value="Medium">Medium</option>
                      <option value="Low">Low</option>
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[11px] text-slate-400">Primary Officer (L0)</span>
                    <select
                      value={polPrimaryId}
                      onChange={(e) => setPolPrimaryId(e.target.value)}
                      className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                    >
                      <option value="">Auto-route on-duty range officer</option>
                      {officers.map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name} ({o.forestRange})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[11px] text-slate-400">Backup Officer (L1)</span>
                    <select
                      value={polBackupId}
                      onChange={(e) => setPolBackupId(e.target.value)}
                      className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                    >
                      <option value="">Auto-select backup</option>
                      {officers.map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name} ({o.forestRange})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[11px] text-slate-400">Supervisor (L2)</span>
                    <select
                      value={polSupervisorId}
                      onChange={(e) => setPolSupervisorId(e.target.value)}
                      className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white"
                    >
                      <option value="">Auto-select supervisor / DFO</option>
                      {officers.map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name} ({o.role})
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-[11px] text-slate-400">Max Levels</span>
                    <input
                      type="number"
                      min={1}
                      max={5}
                      value={polMaxLevels}
                      onChange={(e) => setPolMaxLevels(Number(e.target.value))}
                      className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white font-mono"
                    />
                  </label>
                </div>
                <div className="flex flex-wrap gap-4 pt-1">
                  <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={polUseWhatsapp}
                      onChange={(e) => setPolUseWhatsapp(e.target.checked)}
                    />
                    Include WhatsApp Cloud API
                  </label>
                  <label className="flex items-center gap-2 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={polCriticalImmediate}
                      onChange={(e) => setPolCriticalImmediate(e.target.checked)}
                    />
                    Copy Supervisor Immediately on Critical
                  </label>
                </div>
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setShowPolicyForm(false)}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    data-testid="nw-save-policy-btn"
                    className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold"
                  >
                    Save Policy
                  </button>
                </div>
              </form>
            )}

            <div className="space-y-2.5">
              {policies.length === 0 ? (
                <div className="text-xs text-slate-400 py-4 text-center">
                  No custom escalation policies yet. Built-in default timeout (10m, 3 levels) applies automatically.
                </div>
              ) : (
                policies.map((pol) => (
                  <div
                    key={pol.id}
                    className="bg-slate-950/70 border border-slate-800 rounded-xl p-3.5 space-y-2 text-xs"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <div className="font-semibold text-white">{pol.name}</div>
                        <div className="text-[11px] text-slate-400 mt-0.5">
                          {summarizePolicyScope(pol)} · Min: {pol.minSeverity} · Timeout:{' '}
                          <span className="font-mono text-slate-200">{pol.ackTimeoutMinutes}m</span>{' '}
                          · Levels:{' '}
                          <span className="font-mono text-slate-200">
                            {pol.maxEscalationLevels}
                          </span>
                        </div>
                      </div>
                      {canManagePol && (
                        <button
                          type="button"
                          onClick={() => void handleTogglePolicy(pol)}
                          className={`px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition ${
                            pol.isEnabled
                              ? 'bg-emerald-950/70 text-emerald-300 border-emerald-700/60'
                              : 'bg-slate-800 text-slate-400 border-slate-700'
                          }`}
                        >
                          {pol.isEnabled ? 'Enabled' : 'Disabled'}
                        </button>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-400 grid grid-cols-1 sm:grid-cols-3 gap-1.5 pt-1.5 border-t border-slate-800/80">
                      <div>
                        L0:{' '}
                        <span className="text-slate-200">
                          {(pol.primaryOfficerId && officerNameById.get(pol.primaryOfficerId)) ||
                            'Auto'}
                        </span>
                      </div>
                      <div>
                        L1:{' '}
                        <span className="text-slate-200">
                          {(pol.backupOfficerId && officerNameById.get(pol.backupOfficerId)) ||
                            'Auto'}
                        </span>
                      </div>
                      <div>
                        L2:{' '}
                        <span className="text-slate-200">
                          {(pol.supervisorOfficerId &&
                            officerNameById.get(pol.supervisorOfficerId)) ||
                            'Auto'}
                        </span>
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      )}

      {/* SUB-TAB 4: NOTIFICATION MONITORING */}
      {subTab === 'notifications' && (
        <div className="space-y-5">
          {/* Provider Status Cards */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {[
              {
                title: 'Meta WhatsApp Cloud API',
                channel: notificationStatus?.whatsapp,
                extra: notificationStatus
                  ? `API ${notificationStatus.apiVersion} · Template: ${notificationStatus.templateName} · Sig Check: ${
                      notificationStatus.webhookSignatureEnforced ? 'Enforced' : 'Not Configured'
                    }`
                  : '',
              },
              {
                title: 'In-App Command Alerts',
                channel: notificationStatus?.inApp,
                extra: 'Always available for authenticated forest officers.',
              },
              {
                title: 'SMS Fallback Channel',
                channel: notificationStatus?.sms,
                extra: 'Optional secondary channel when SMS provider is configured.',
              },
            ].map((card) => (
              <div
                key={card.title}
                className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-white">{card.title}</span>
                  <span
                    className={`text-[10px] font-mono uppercase px-2 py-0.5 rounded border ${
                      card.channel?.status === 'ready'
                        ? 'bg-emerald-950/70 text-emerald-300 border-emerald-700/60'
                        : card.channel?.status === 'configuration_required'
                          ? 'bg-amber-950/70 text-amber-300 border-amber-700/60'
                          : 'bg-slate-800 text-slate-400 border-slate-700'
                    }`}
                  >
                    {card.channel?.status || 'disabled'}
                  </span>
                </div>
                <p className="text-xs text-slate-400">
                  {card.channel?.detail || 'Loading channel status…'}
                </p>
                {card.extra && <div className="text-[11px] font-mono text-slate-500">{card.extra}</div>}
              </div>
            ))}
          </div>

          {/* Delivery Totals + Sweeper Controls */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div className="flex flex-wrap gap-6 text-xs">
              <div>
                <div className="text-slate-400">WhatsApp Sent</div>
                <div className="text-lg font-bold text-sky-300 tabular-nums">
                  {notificationStatus?.sentWhatsappCount ?? 0}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Confirmed Delivered</div>
                <div className="text-lg font-bold text-emerald-300 tabular-nums">
                  {notificationStatus?.deliveredWhatsappCount ?? 0}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Confirmed Read</div>
                <div className="text-lg font-bold text-emerald-400 tabular-nums">
                  {notificationStatus?.readWhatsappCount ?? 0}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Pending Retries</div>
                <div className="text-lg font-bold text-amber-300 tabular-nums">
                  {notificationStatus?.pendingRetries ?? 0}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Failed / Dead-Letter</div>
                <div className="text-lg font-bold text-red-300 tabular-nums">
                  {notificationStatus?.failedDeliveries ?? 0}
                </div>
              </div>
            </div>

            {canRetry && (
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={sweepBusy}
                  onClick={() => void handleProcessRetries()}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 text-xs font-semibold flex items-center gap-1.5 transition disabled:opacity-50"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${sweepBusy ? 'animate-spin' : ''}`} />
                  Run Due Retries
                </button>
                <button
                  type="button"
                  disabled={sweepBusy}
                  onClick={() => void handleEvaluateEscalations()}
                  data-testid="nw-eval-escalations-btn"
                  className="px-3 py-1.5 rounded-lg bg-amber-700/90 hover:bg-amber-600 text-white text-xs font-semibold flex items-center gap-1.5 transition disabled:opacity-50"
                >
                  <Zap className="w-3.5 h-3.5" />
                  Evaluate Escalations
                </button>
              </div>
            )}
          </div>

          {/* Delivery Attempt Audit Table */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-sm font-bold text-white">
                Notification Delivery Log ({filteredDeliveries.length})
              </h2>
              <div className="flex items-center gap-2">
                <select
                  aria-label="Filter deliveries by channel"
                  value={deliveryChannelFilter}
                  onChange={(e) => setDeliveryChannelFilter(e.target.value)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1 text-xs text-slate-200"
                >
                  <option value="all">All Channels</option>
                  <option value="whatsapp">WhatsApp</option>
                  <option value="in_app">In-App</option>
                  <option value="sms">SMS</option>
                </select>
                <select
                  aria-label="Filter deliveries by status"
                  value={deliveryStatusFilter}
                  onChange={(e) => setDeliveryStatusFilter(e.target.value)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1 text-xs text-slate-200"
                >
                  <option value="all">All Statuses</option>
                  <option value="SENT">Sent</option>
                  <option value="DELIVERED">Delivered</option>
                  <option value="READ">Read</option>
                  <option value="RETRYING">Retrying</option>
                  <option value="FAILED">Failed</option>
                  <option value="SKIPPED_NOT_CONFIGURED">Not Configured</option>
                </select>
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[11px] font-mono uppercase text-slate-400">
                    <th className="py-3 px-4">Officer</th>
                    <th className="py-3 px-4">Channel & Level</th>
                    <th className="py-3 px-4">Delivery Status</th>
                    <th className="py-3 px-4">Provider Message ID</th>
                    <th className="py-3 px-4">Retries</th>
                    <th className="py-3 px-4">Attempted</th>
                    <th className="py-3 px-4 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {filteredDeliveries.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-8 text-center text-slate-400">
                        No notification delivery attempts recorded for the selected filters.
                      </td>
                    </tr>
                  ) : (
                    filteredDeliveries.map((d) => {
                      const pres = formatDeliveryStatus(d.status);
                      const retryable = canRetry && canRetryDeliveryRecord(d);
                      return (
                        <tr key={d.id} className="hover:bg-slate-800/40">
                          <td className="py-3 px-4">
                            <div className="font-semibold text-white">{d.officerName}</div>
                            {d.detail && (
                              <div className="text-[11px] text-slate-400 max-w-xs truncate">
                                {d.detail}
                              </div>
                            )}
                          </td>
                          <td className="py-3 px-4 whitespace-nowrap">
                            <span className="font-mono uppercase text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-200 mr-1.5">
                              {d.channel}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              {formatEscalationLevel(d.escalationLevel)}
                            </span>
                          </td>
                          <td className="py-3 px-4 whitespace-nowrap">
                            <span
                              className={`text-[10px] font-semibold px-2 py-0.5 rounded border ${
                                DELIVERY_BADGE[pres.tone]
                              }`}
                              title={pres.description}
                            >
                              {pres.label}
                            </span>
                            {d.failureCategory && (
                              <div className="text-[10px] text-red-300 mt-0.5">
                                {d.failureCategory}
                              </div>
                            )}
                          </td>
                          <td className="py-3 px-4 font-mono text-[11px] text-slate-300 max-w-[180px] truncate">
                            {d.providerMessageId || '—'}
                          </td>
                          <td className="py-3 px-4 font-mono text-slate-300 tabular-nums">
                            {d.retryCount ?? 0}/{d.maxRetries ?? 3}
                          </td>
                          <td className="py-3 px-4 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                            {formatTimestamp(d.attemptedAt)}
                          </td>
                          <td className="py-3 px-4 text-right whitespace-nowrap space-x-1.5">
                            <button
                              type="button"
                              onClick={() => openAlertDrawer(d.alertId)}
                              className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] font-semibold"
                            >
                              Alert
                            </button>
                            {retryable && (
                              <button
                                type="button"
                                disabled={retryingDeliveryId === d.id}
                                onClick={() => void handleRetryDelivery(d.id)}
                                className="px-2 py-1 rounded bg-amber-800/80 hover:bg-amber-700 text-amber-100 text-[11px] font-semibold disabled:opacity-50"
                              >
                                {retryingDeliveryId === d.id ? 'Retrying…' : 'Retry'}
                              </button>
                            )}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* Alert Detail Slide-Over Drawer */}
      <NightWatchAlertDetailDrawer
        isOpen={Boolean(selectedAlertId)}
        isLoading={detailLoading}
        bundle={detailBundle}
        escalations={detailEscalations}
        officers={officers}
        currentUser={currentUser}
        actionBusy={actionBusy}
        actionError={actionError}
        onClose={() => setSelectedAlertId(null)}
        onRefresh={() => {
          if (selectedAlertId) void loadAlertDetail(selectedAlertId);
        }}
        onPerformAction={handlePerformAlertAction}
        onRetryDelivery={handleRetryDelivery}
      />
    </div>
  );
};
