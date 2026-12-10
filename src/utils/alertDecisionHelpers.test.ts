import test from 'node:test';
import assert from 'node:assert/strict';

import {
  canAssignAlertByRole,
  canDeleteAlertByRole,
  canDismissAlertByRole,
  canTransitionAlert,
  computeAlertKpis,
  filterAndSortAlerts,
  getAllowedAlertTransitions,
  inferAlertLifecycleStatus,
  isAlertActive,
  isAlertTerminal,
  normalizeAlertSeverityBucket,
} from './alertDecisionHelpers';
import { AlertNotification } from '../types';

function makeAlert(overrides: Partial<AlertNotification> = {}): AlertNotification {
  return {
    id: overrides.id || 'alert-1',
    title: overrides.title || 'Predicted Critical Conflict Risk (24h)',
    message: overrides.message || 'Advisory heuristic score 86/100.',
    severity: overrides.severity || 'Critical',
    species: overrides.species || 'Bengal Tiger',
    affectedVillage: overrides.affectedVillage || 'Dudhwa Buffer',
    district: overrides.district || 'Dudhwa Division',
    forestRange: overrides.forestRange || 'Gauriphanta Range',
    coordinates: overrides.coordinates || [28.5, 80.65],
    alertTime: overrides.alertTime || '2026-12-09 10:00 UTC',
    triggeredAt: overrides.triggeredAt || '2026-12-09T10:00:00.000Z',
    acknowledged: overrides.acknowledged ?? false,
    responseStatus: overrides.responseStatus || 'Pending Dispatch',
    lifecycleStatus: overrides.lifecycleStatus,
    sourceType: overrides.sourceType || 'conflict_prediction',
    riskScore: overrides.riskScore ?? 86,
    isHeuristicScore: true,
    ...overrides,
  };
}

test('lifecycle transitions enforce valid state machine and block terminal transitions', () => {
  assert.equal(canTransitionAlert('New', 'Acknowledged'), true);
  assert.equal(canTransitionAlert('New', 'Assigned'), true);
  assert.equal(canTransitionAlert('New', 'Dismissed'), true);
  assert.equal(canTransitionAlert('New', 'Resolved'), false);
  assert.equal(canTransitionAlert('New', 'In Progress'), false);

  assert.equal(canTransitionAlert('Acknowledged', 'Assigned'), true);
  assert.equal(canTransitionAlert('Acknowledged', 'In Progress'), true);
  assert.equal(canTransitionAlert('Assigned', 'In Progress'), true);
  assert.equal(canTransitionAlert('In Progress', 'Resolved'), true);

  assert.equal(isAlertTerminal('Resolved'), true);
  assert.equal(isAlertTerminal('Dismissed'), true);
  assert.equal(isAlertTerminal('In Progress'), false);
  assert.deepEqual(getAllowedAlertTransitions('Resolved'), []);
  assert.deepEqual(getAllowedAlertTransitions('Dismissed'), []);
});

test('inferAlertLifecycleStatus preserves backward compatibility for legacy alerts', () => {
  assert.equal(inferAlertLifecycleStatus(makeAlert({ lifecycleStatus: 'Assigned' })), 'Assigned');
  assert.equal(
    inferAlertLifecycleStatus(makeAlert({ lifecycleStatus: undefined, responseStatus: 'Area Cleared' })),
    'Resolved'
  );
  assert.equal(
    inferAlertLifecycleStatus(makeAlert({ lifecycleStatus: undefined, responseStatus: 'False Alarm' })),
    'Dismissed'
  );
  assert.equal(
    inferAlertLifecycleStatus(makeAlert({ lifecycleStatus: undefined, responseStatus: 'RRT En Route' })),
    'In Progress'
  );
  assert.equal(
    inferAlertLifecycleStatus(
      makeAlert({ lifecycleStatus: undefined, acknowledged: true, responseStatus: 'Pending Dispatch' })
    ),
    'Acknowledged'
  );
  assert.equal(
    inferAlertLifecycleStatus(
      makeAlert({ lifecycleStatus: undefined, acknowledged: false, responseStatus: 'Pending Dispatch' })
    ),
    'New'
  );
});

test('role permission helpers enforce reviewer/admin for assignment and dismissal', () => {
  assert.equal(canAssignAlertByRole(['operator']), false);
  assert.equal(canDismissAlertByRole(['operator']), false);
  assert.equal(canDeleteAlertByRole(['operator']), false);

  assert.equal(canAssignAlertByRole(['reviewer']), true);
  assert.equal(canDismissAlertByRole(['reviewer']), true);
  assert.equal(canDeleteAlertByRole(['reviewer']), false);

  assert.equal(canAssignAlertByRole(['admin']), true);
  assert.equal(canDismissAlertByRole(['admin']), true);
  assert.equal(canDeleteAlertByRole(['admin']), true);
});

test('severity bucketing treats Moderate and Medium consistently', () => {
  assert.equal(normalizeAlertSeverityBucket('Moderate'), 'Medium');
  assert.equal(normalizeAlertSeverityBucket('Medium'), 'Medium');
  assert.equal(normalizeAlertSeverityBucket('Critical'), 'Critical');
  assert.equal(normalizeAlertSeverityBucket('High'), 'High');
  assert.equal(normalizeAlertSeverityBucket('Low'), 'Low');
});

test('filterAndSortAlerts prioritizes active higher-severity alerts and filters by division/range/source', () => {
  const alerts: AlertNotification[] = [
    makeAlert({
      id: 'a-resolved',
      severity: 'Critical',
      lifecycleStatus: 'Resolved',
      acknowledged: true,
      district: 'Bandipur Division',
    }),
    makeAlert({
      id: 'a-high',
      severity: 'High',
      lifecycleStatus: 'New',
      district: 'Dudhwa Division',
      forestRange: 'Gauriphanta Range',
      sourceType: 'conflict_prediction',
    }),
    makeAlert({
      id: 'a-crit',
      severity: 'Critical',
      lifecycleStatus: 'Acknowledged',
      acknowledged: true,
      district: 'Dudhwa Division',
      forestRange: 'Sathiana Range',
      sourceType: 'manual',
    }),
  ];

  const sortedAll = filterAndSortAlerts(alerts, {
    severity: 'All',
    lifecycleStatus: 'All',
    division: 'All',
    forestRange: 'All',
    sourceType: 'All',
    search: '',
  });
  assert.deepEqual(
    sortedAll.map((a) => a.id),
    ['a-crit', 'a-high', 'a-resolved']
  );

  const onlyActiveDudhwaPred = filterAndSortAlerts(alerts, {
    severity: 'High',
    lifecycleStatus: 'Active',
    division: 'Dudhwa',
    forestRange: 'Gauriphanta',
    sourceType: 'conflict_prediction',
    search: '',
  });
  assert.deepEqual(
    onlyActiveDudhwaPred.map((a) => a.id),
    ['a-high']
  );
  assert.equal(isAlertActive(alerts[0]), false);
  assert.equal(isAlertActive(alerts[1]), true);
});

test('computeAlertKpis accurately counts active, severity, forecast-linked, and closed alerts', () => {
  const kpis = computeAlertKpis([
    makeAlert({ id: '1', severity: 'Critical', lifecycleStatus: 'New', sourceType: 'conflict_prediction' }),
    makeAlert({
      id: '2',
      severity: 'High',
      lifecycleStatus: 'Assigned',
      assignedOfficer: 'RFO Verma',
      sourceType: 'conflict_prediction',
    }),
    makeAlert({ id: '3', severity: 'Moderate', lifecycleStatus: 'Resolved', sourceType: 'manual' }),
    makeAlert({ id: '4', severity: 'Low', lifecycleStatus: 'Dismissed', sourceType: 'detection_rule' }),
  ]);

  assert.equal(kpis.total, 4);
  assert.equal(kpis.active, 2);
  assert.equal(kpis.critical, 1);
  assert.equal(kpis.high, 1);
  assert.equal(kpis.medium, 1);
  assert.equal(kpis.low, 1);
  assert.equal(kpis.newCount, 1);
  assert.equal(kpis.inProgressOrAssigned, 1);
  assert.equal(kpis.unassignedActive, 1);
  assert.equal(kpis.predictionLinked, 2);
  assert.equal(kpis.resolvedOrDismissed, 2);
});
