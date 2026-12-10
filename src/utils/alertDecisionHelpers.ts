import {
  AlertLifecycleStatus,
  AlertNotification,
  AlertSeverity,
} from '../types';

export const ALERT_LIFECYCLE_STATES: readonly AlertLifecycleStatus[] = [
  'New',
  'Acknowledged',
  'Assigned',
  'In Progress',
  'Resolved',
  'Dismissed',
] as const;

export const TERMINAL_ALERT_STATES: ReadonlySet<AlertLifecycleStatus> = new Set([
  'Resolved',
  'Dismissed',
]);

export const ALLOWED_ALERT_TRANSITIONS: Readonly<
  Record<AlertLifecycleStatus, readonly AlertLifecycleStatus[]>
> = {
  New: ['Acknowledged', 'Assigned', 'Dismissed'],
  Acknowledged: ['Assigned', 'In Progress', 'Resolved', 'Dismissed'],
  Assigned: ['Assigned', 'In Progress', 'Resolved', 'Dismissed'],
  'In Progress': ['Assigned', 'Resolved', 'Dismissed'],
  Resolved: [],
  Dismissed: [],
};

export function inferAlertLifecycleStatus(alert: Pick<
  AlertNotification,
  'lifecycleStatus' | 'responseStatus' | 'assignedOfficer' | 'acknowledged'
>): AlertLifecycleStatus {
  if (
    alert.lifecycleStatus &&
    ALERT_LIFECYCLE_STATES.includes(alert.lifecycleStatus)
  ) {
    return alert.lifecycleStatus;
  }
  if (alert.responseStatus === 'Area Cleared') return 'Resolved';
  if (alert.responseStatus === 'False Alarm') return 'Dismissed';
  if (alert.responseStatus === 'RRT En Route' || alert.responseStatus === 'On Scene') {
    return 'In Progress';
  }
  if (alert.assignedOfficer && alert.assignedOfficer.trim().length > 0) {
    return 'Assigned';
  }
  if (alert.acknowledged) return 'Acknowledged';
  return 'New';
}

export function isAlertTerminal(status: AlertLifecycleStatus): boolean {
  return TERMINAL_ALERT_STATES.has(status);
}

export function isAlertActive(alert: AlertNotification): boolean {
  return !isAlertTerminal(inferAlertLifecycleStatus(alert));
}

export function getAllowedAlertTransitions(
  current: AlertLifecycleStatus
): AlertLifecycleStatus[] {
  return (ALLOWED_ALERT_TRANSITIONS[current] || []).filter((s) => s !== current);
}

export function canTransitionAlert(
  current: AlertLifecycleStatus,
  target: AlertLifecycleStatus
): boolean {
  return (ALLOWED_ALERT_TRANSITIONS[current] || []).includes(target);
}

export function normalizeAlertSeverityBucket(
  severity: AlertSeverity | string
): 'Critical' | 'High' | 'Medium' | 'Low' {
  if (severity === 'Critical') return 'Critical';
  if (severity === 'High') return 'High';
  if (severity === 'Medium' || severity === 'Moderate') return 'Medium';
  return 'Low';
}

export function severityPriorityWeight(severity: AlertSeverity | string): number {
  const bucket = normalizeAlertSeverityBucket(severity);
  switch (bucket) {
    case 'Critical':
      return 4;
    case 'High':
      return 3;
    case 'Medium':
      return 2;
    default:
      return 1;
  }
}

export function canAssignAlertByRole(roles: readonly string[] | undefined): boolean {
  if (!roles || roles.length === 0) return false;
  return roles.some((r) => {
    const norm = r.trim().toLowerCase();
    return norm === 'reviewer' || norm === 'admin';
  });
}

export function canDismissAlertByRole(roles: readonly string[] | undefined): boolean {
  return canAssignAlertByRole(roles);
}

export function canDeleteAlertByRole(roles: readonly string[] | undefined): boolean {
  if (!roles || roles.length === 0) return false;
  return roles.some((r) => r.trim().toLowerCase() === 'admin');
}

export interface AlertFilterCriteria {
  severity: string;
  lifecycleStatus: string;
  division: string;
  forestRange: string;
  sourceType: string;
  search: string;
}

export function filterAndSortAlerts(
  alerts: readonly AlertNotification[],
  criteria: AlertFilterCriteria
): AlertNotification[] {
  const searchTerm = criteria.search.trim().toLowerCase();

  return alerts
    .filter((alert) => {
      if (criteria.severity && criteria.severity !== 'All') {
        const targetBucket = normalizeAlertSeverityBucket(criteria.severity);
        const itemBucket = normalizeAlertSeverityBucket(alert.severity);
        if (itemBucket !== targetBucket) return false;
      }

      const lifecycle = inferAlertLifecycleStatus(alert);
      if (criteria.lifecycleStatus && criteria.lifecycleStatus !== 'All') {
        if (criteria.lifecycleStatus === 'Active') {
          if (isAlertTerminal(lifecycle)) return false;
        } else if (criteria.lifecycleStatus === 'Unacknowledged') {
          if (alert.acknowledged || lifecycle !== 'New') return false;
        } else if (lifecycle !== criteria.lifecycleStatus) {
          return false;
        }
      }

      if (
        criteria.division &&
        criteria.division !== 'All' &&
        criteria.division !== 'All Divisions'
      ) {
        const div = criteria.division.trim().toLowerCase();
        if (!alert.district.toLowerCase().includes(div)) return false;
      }

      if (criteria.forestRange && criteria.forestRange !== 'All') {
        const rng = criteria.forestRange.trim().toLowerCase();
        if (!(alert.forestRange || '').toLowerCase().includes(rng)) return false;
      }

      if (criteria.sourceType && criteria.sourceType !== 'All') {
        const src = alert.sourceType || 'manual';
        if (src !== criteria.sourceType) return false;
      }

      if (searchTerm) {
        const haystack = [
          alert.title,
          alert.message,
          alert.affectedVillage,
          alert.species,
          alert.district,
          alert.forestRange || '',
          alert.assignedOfficer || '',
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(searchTerm)) return false;
      }

      return true;
    })
    .sort((a, b) => {
      const aTerminal = isAlertTerminal(inferAlertLifecycleStatus(a)) ? 1 : 0;
      const bTerminal = isAlertTerminal(inferAlertLifecycleStatus(b)) ? 1 : 0;
      if (aTerminal !== bTerminal) return aTerminal - bTerminal;

      const sevDiff = severityPriorityWeight(b.severity) - severityPriorityWeight(a.severity);
      if (sevDiff !== 0) return sevDiff;

      const aTime = Date.parse(a.triggeredAt || a.createdAt || '') || 0;
      const bTime = Date.parse(b.triggeredAt || b.createdAt || '') || 0;
      return bTime - aTime;
    });
}

export interface ComputedAlertKpis {
  total: number;
  active: number;
  critical: number;
  high: number;
  medium: number;
  low: number;
  newCount: number;
  inProgressOrAssigned: number;
  resolvedOrDismissed: number;
  predictionLinked: number;
  unassignedActive: number;
}

export function computeAlertKpis(alerts: readonly AlertNotification[]): ComputedAlertKpis {
  let active = 0;
  let critical = 0;
  let high = 0;
  let medium = 0;
  let low = 0;
  let newCount = 0;
  let inProgressOrAssigned = 0;
  let resolvedOrDismissed = 0;
  let predictionLinked = 0;
  let unassignedActive = 0;

  for (const alert of alerts) {
    const lifecycle = inferAlertLifecycleStatus(alert);
    const bucket = normalizeAlertSeverityBucket(alert.severity);
    if (bucket === 'Critical') critical += 1;
    else if (bucket === 'High') high += 1;
    else if (bucket === 'Medium') medium += 1;
    else low += 1;

    if (alert.sourceType === 'conflict_prediction') {
      predictionLinked += 1;
    }

    if (isAlertTerminal(lifecycle)) {
      resolvedOrDismissed += 1;
    } else {
      active += 1;
      if (lifecycle === 'New') newCount += 1;
      if (lifecycle === 'Assigned' || lifecycle === 'In Progress') {
        inProgressOrAssigned += 1;
      }
      if (!alert.assignedOfficer || !alert.assignedOfficer.trim()) {
        unassignedActive += 1;
      }
    }
  }

  return {
    total: alerts.length,
    active,
    critical,
    high,
    medium,
    low,
    newCount,
    inProgressOrAssigned,
    resolvedOrDismissed,
    predictionLinked,
    unassignedActive,
  };
}
