import type {
  AlertDeliveryRecord,
  AlertNotification,
  NightWatchEscalationPolicy,
  NightWatchSchedule,
} from '../types';

export interface NightWatchUserLike {
  role?: string | null;
  roles?: string[] | null;
  effectiveRoles?: string[] | null;
}

export interface NightWatchAlertFilterState {
  severity: string;
  lifecycleStatus: string;
  forestRange: string;
  search: string;
}

function normalizedRoles(user: NightWatchUserLike | null | undefined): Set<string> {
  const out = new Set<string>();
  if (!user) return out;
  if (user.role) out.add(String(user.role).trim().toLowerCase());
  for (const r of user.roles || []) {
    if (r) out.add(String(r).trim().toLowerCase());
  }
  for (const r of user.effectiveRoles || []) {
    if (r) out.add(String(r).trim().toLowerCase());
  }
  return out;
}

export function canManageNightWatchSchedules(user: NightWatchUserLike | null | undefined): boolean {
  const roles = normalizedRoles(user);
  return roles.has('admin') || roles.has('reviewer') || roles.has('forest_officer') || roles.has('rfo');
}

export function canManageNightWatchPolicies(user: NightWatchUserLike | null | undefined): boolean {
  const roles = normalizedRoles(user);
  return roles.has('admin') || roles.has('reviewer') || roles.has('dfo');
}

export function canRetryNightWatchNotifications(user: NightWatchUserLike | null | undefined): boolean {
  const roles = normalizedRoles(user);
  return roles.has('admin') || roles.has('reviewer') || roles.has('dfo');
}

export function canPerformOfficerActions(user: NightWatchUserLike | null | undefined): boolean {
  const roles = normalizedRoles(user);
  return (
    roles.has('admin') ||
    roles.has('reviewer') ||
    roles.has('operator') ||
    roles.has('officer') ||
    roles.has('forest_officer') ||
    roles.has('rfo') ||
    roles.has('dfo')
  );
}

export function filterNightWatchAlerts(
  alerts: AlertNotification[],
  filters: NightWatchAlertFilterState
): AlertNotification[] {
  const severityFilter = filters.severity.trim().toLowerCase();
  const statusFilter = filters.lifecycleStatus.trim().toLowerCase();
  const rangeFilter = filters.forestRange.trim().toLowerCase();
  const search = filters.search.trim().toLowerCase();

  return alerts.filter((alert) => {
    if (severityFilter && severityFilter !== 'all') {
      if ((alert.severity || '').toLowerCase() !== severityFilter) return false;
    }
    if (statusFilter && statusFilter !== 'all') {
      const lifecycle = (alert.lifecycleStatus || 'New').toLowerCase();
      if (statusFilter === 'active') {
        if (lifecycle === 'resolved' || lifecycle === 'dismissed') return false;
      } else if (statusFilter === 'unacknowledged') {
        if (alert.acknowledged || lifecycle === 'resolved' || lifecycle === 'dismissed') {
          return false;
        }
      } else if (lifecycle !== statusFilter) {
        return false;
      }
    }
    if (rangeFilter && rangeFilter !== 'all') {
      if ((alert.forestRange || '').toLowerCase() !== rangeFilter) return false;
    }
    if (search) {
      const haystack = [
        alert.title,
        alert.species,
        alert.affectedVillage,
        alert.forestRange,
        alert.district,
        alert.assignedOfficer,
        alert.message,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      if (!haystack.includes(search)) return false;
    }
    return true;
  });
}

export interface DeliveryStatusPresentation {
  label: string;
  tone: 'emerald' | 'sky' | 'amber' | 'red' | 'slate';
  description: string;
}

export function formatDeliveryStatus(status: string | null | undefined): DeliveryStatusPresentation {
  const normalized = (status || '').trim().toUpperCase();
  switch (normalized) {
    case 'READ':
      return {
        label: 'Read',
        tone: 'emerald',
        description: 'Confirmed read receipt received from Meta WhatsApp webhook.',
      };
    case 'DELIVERED':
      return {
        label: 'Delivered',
        tone: 'emerald',
        description: 'Confirmed delivered to recipient handset via provider webhook.',
      };
    case 'SENT':
      return {
        label: 'Sent (Pending Delivery)',
        tone: 'sky',
        description: 'Accepted by Meta Cloud API; awaiting handset delivery webhook.',
      };
    case 'RETRYING':
      return {
        label: 'Retrying',
        tone: 'amber',
        description: 'Transient failure; scheduled for bounded exponential backoff retry.',
      };
    case 'PENDING':
      return {
        label: 'Pending',
        tone: 'amber',
        description: 'Queued for dispatch.',
      };
    case 'FAILED':
      return {
        label: 'Failed',
        tone: 'red',
        description: 'Delivery failed or retry budget exhausted.',
      };
    case 'SKIPPED_NOT_CONFIGURED':
    case 'CONFIGURATION_REQUIRED':
      return {
        label: 'Not Configured',
        tone: 'slate',
        description: 'Provider credentials or recipient WhatsApp opt-in not configured.',
      };
    case 'CANCELLED_ALERT_CLOSED':
      return {
        label: 'Cancelled (Alert Closed)',
        tone: 'slate',
        description: 'Retry cancelled because the alert was already resolved or dismissed.',
      };
    default:
      return {
        label: status || 'Unknown',
        tone: 'slate',
        description: 'Recorded notification delivery state.',
      };
  }
}

export function canRetryDeliveryRecord(delivery: AlertDeliveryRecord): boolean {
  const normalized = (delivery.status || '').trim().toUpperCase();
  return normalized === 'FAILED' || normalized === 'RETRYING' || normalized === 'PENDING';
}

export function formatEscalationLevel(level: number | null | undefined): string {
  const n = Number(level ?? 0);
  if (n <= 0) return 'L0 · Primary';
  if (n === 1) return 'L1 · Backup';
  if (n === 2) return 'L2 · Supervisor';
  return `L${n} · Escalated`;
}

export function formatTriggerType(triggerType: string): string {
  switch (triggerType) {
    case 'timeout':
      return 'Unacknowledged Timeout';
    case 'manual':
      return 'Manual Escalation';
    case 'critical_immediate':
      return 'Critical Immediate Supervisor';
    case 'fallback_skip_inactive':
      return 'Fallback (Skipped Inactive Officer)';
    default:
      return triggerType;
  }
}

export function validateEscalationPolicyInput(input: {
  name: string;
  ackTimeoutMinutes: number;
  maxEscalationLevels: number;
  channels: string[];
}): string | null {
  if (!input.name.trim() || input.name.trim().length < 2) {
    return 'Policy name must be at least 2 characters.';
  }
  if (!Number.isFinite(input.ackTimeoutMinutes) || input.ackTimeoutMinutes < 1 || input.ackTimeoutMinutes > 180) {
    return 'Acknowledgement timeout must be between 1 and 180 minutes.';
  }
  if (!Number.isFinite(input.maxEscalationLevels) || input.maxEscalationLevels < 1 || input.maxEscalationLevels > 5) {
    return 'Max escalation levels must be between 1 and 5.';
  }
  if (!input.channels || input.channels.length === 0) {
    return 'Select at least one notification channel.';
  }
  return null;
}

export function validateScheduleInput(input: {
  name: string;
  startTime: string;
  endTime: string;
  daysOfWeek: number[];
}): string | null {
  const hhmm = /^([01]\d|2[0-3]):[0-5]\d$/;
  if (!input.name.trim() || input.name.trim().length < 2) {
    return 'Schedule name must be at least 2 characters.';
  }
  if (!hhmm.test(input.startTime.trim())) {
    return 'Start time must use 24-hour HH:MM format (e.g. 23:00).';
  }
  if (!hhmm.test(input.endTime.trim())) {
    return 'End time must use 24-hour HH:MM format (e.g. 06:00).';
  }
  if (!input.daysOfWeek || input.daysOfWeek.length === 0) {
    return 'Select at least one active day of the week.';
  }
  return null;
}

export function summarizeScheduleWindow(schedule: Pick<NightWatchSchedule, 'startTime' | 'endTime' | 'timezone'>): string {
  return `${schedule.startTime} – ${schedule.endTime} (${schedule.timezone})`;
}

export function summarizePolicyScope(policy: Pick<NightWatchEscalationPolicy, 'forestRange' | 'riskZoneId'>): string {
  if (policy.riskZoneId) return `Zone-specific (${policy.riskZoneId.slice(0, 8)})`;
  if (policy.forestRange) return `Range: ${policy.forestRange}`;
  return 'Division-wide Default';
}

export function resolveSafeNightWatchMediaUrl(
  rawUrl: unknown,
  apiBaseUrl: string
): string | null {
  if (typeof rawUrl !== 'string') return null;
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  // Strictly reject dangerous schemes and raw object-storage keys (no leading '/' and not http(s))
  if (/^(javascript|data|vbscript|blob|file):/i.test(trimmed)) return null;
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  if (!trimmed.startsWith('/')) return null;
  const base = apiBaseUrl.replace(/\/+$/, '');
  if (trimmed.startsWith('/api/v1/')) {
    return `${base}${trimmed.slice('/api/v1'.length)}`;
  }
  return `${base}${trimmed}`;
}

export interface NightWatchMediaMeta {
  cropImageUrl: string | null;
  snapshotUrl: string | null;
  preferredImageUrl: string | null;
  commonName: string | null;
  scientificName: string | null;
  taxonomyId: string | null;
  taxonomicRank: string | null;
  detectorConfidence: number | null;
  speciesConfidence: number | null;
  classificationConfidence: number | null;
  classificationStatus: string | null;
  needsReview: boolean;
  uncertaintyReason: string | null;
  cameraCode: string | null;
  cameraName: string | null;
  locationName: string | null;
  animalCode: string | null;
  trackId: number | null;
  timestamp: string | null;
}

function asOptionalString(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function asOptionalNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function extractNightWatchMediaMeta(
  alert: Pick<
    AlertNotification,
    'species' | 'imageUrl' | 'supportingEvidence' | 'triggeredAt' | 'alertTime' | 'affectedVillage'
  >,
  apiBaseUrl: string
): NightWatchMediaMeta {
  const ev =
    alert.supportingEvidence && typeof alert.supportingEvidence === 'object'
      ? alert.supportingEvidence
      : {};
  const cropImageUrl = resolveSafeNightWatchMediaUrl(ev.crop_image_url, apiBaseUrl);
  const snapshotUrl =
    resolveSafeNightWatchMediaUrl(ev.snapshot_url, apiBaseUrl) ||
    resolveSafeNightWatchMediaUrl(alert.imageUrl, apiBaseUrl);
  return {
    cropImageUrl,
    snapshotUrl,
    preferredImageUrl: cropImageUrl || snapshotUrl,
    commonName: asOptionalString(ev.common_name) || asOptionalString(alert.species),
    scientificName: asOptionalString(ev.scientific_name),
    taxonomyId: asOptionalString(ev.taxonomy_id),
    taxonomicRank: asOptionalString(ev.taxonomic_rank),
    detectorConfidence: asOptionalNumber(ev.detector_confidence),
    speciesConfidence: asOptionalNumber(ev.species_confidence),
    classificationConfidence: asOptionalNumber(ev.classification_confidence),
    classificationStatus: asOptionalString(ev.classification_status),
    needsReview: Boolean(ev.needs_review),
    uncertaintyReason: asOptionalString(ev.uncertainty_reason),
    cameraCode: asOptionalString(ev.camera_code),
    cameraName: asOptionalString(ev.camera_name),
    locationName: asOptionalString(ev.location_name) || asOptionalString(alert.affectedVillage),
    animalCode: asOptionalString(ev.animal_code),
    trackId: asOptionalNumber(ev.track_id),
    timestamp: asOptionalString(alert.triggeredAt) || asOptionalString(alert.alertTime),
  };
}

export function extractNightWatchEventMediaMeta(
  event: {
    evidenceRef?: string | null;
    evidenceJson?: Record<string, unknown> | null;
  },
  apiBaseUrl: string
): {
  cropImageUrl: string | null;
  snapshotUrl: string | null;
  preferredImageUrl: string | null;
  scientificName: string | null;
  cameraCode: string | null;
  cameraName: string | null;
  classificationStatus: string | null;
  needsReview: boolean;
} {
  const ev = event.evidenceJson && typeof event.evidenceJson === 'object' ? event.evidenceJson : {};
  const cropImageUrl = resolveSafeNightWatchMediaUrl(ev.crop_image_url, apiBaseUrl);
  const snapshotUrl =
    resolveSafeNightWatchMediaUrl(ev.snapshot_url, apiBaseUrl) ||
    resolveSafeNightWatchMediaUrl(event.evidenceRef, apiBaseUrl);
  return {
    cropImageUrl,
    snapshotUrl,
    preferredImageUrl: cropImageUrl || snapshotUrl,
    scientificName: asOptionalString(ev.scientific_name),
    cameraCode: asOptionalString(ev.camera_code),
    cameraName: asOptionalString(ev.camera_name),
    classificationStatus: asOptionalString(ev.classification_status),
    needsReview: Boolean(ev.needs_review),
  };
}

export function formatConfidencePercent(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const pct = value <= 1 ? value * 100 : value;
  return `${Math.round(pct)}%`;
}
