import test from 'node:test';
import assert from 'node:assert/strict';
import {
  canManageNightWatchPolicies,
  canManageNightWatchSchedules,
  canPerformOfficerActions,
  canRetryDeliveryRecord,
  canRetryNightWatchNotifications,
  filterNightWatchAlerts,
  formatDeliveryStatus,
  formatEscalationLevel,
  validateEscalationPolicyInput,
  validateScheduleInput,
} from './nightWatchHelpers';
import type { AlertDeliveryRecord, AlertNotification } from '../types';

const sampleAlerts: AlertNotification[] = [
  {
    id: 'nw-1',
    title: 'Night Watch Critical: Tiger near Maddur Corridor',
    message: 'Thermal camera detected Bengal Tiger near village boundary during restricted hours.',
    severity: 'Critical',
    species: 'Bengal Tiger',
    affectedVillage: 'Maddur Settlement',
    district: 'Bandipur Division',
    forestRange: 'Maddur Range',
    coordinates: [11.6712, 76.6291],
    alertTime: '2026-06-01T23:30:00Z',
    acknowledged: false,
    assignedOfficer: 'Arjun Nair',
    responseStatus: 'Pending Dispatch',
    lifecycleStatus: 'New',
    sourceType: 'night_watch',
  },
  {
    id: 'nw-2',
    title: 'Night Watch High: Elephant herd at Hediyala Gate',
    message: 'Repeated thermal detections near solar fence.',
    severity: 'High',
    species: 'Asian Elephant',
    affectedVillage: 'Hediyala Border',
    district: 'Bandipur Division',
    forestRange: 'Hediyala Range',
    coordinates: [11.712, 76.591],
    alertTime: '2026-06-01T23:45:00Z',
    acknowledged: true,
    assignedOfficer: 'Kavya Rao',
    responseStatus: 'On Scene',
    lifecycleStatus: 'In Progress',
    sourceType: 'night_watch',
  },
  {
    id: 'nw-3',
    title: 'Night Watch Resolved: Leopard cleared',
    message: 'Patrol dispersed leopard back to forest buffer.',
    severity: 'High',
    species: 'Indian Leopard',
    affectedVillage: 'Gundlupet Fringe',
    district: 'Bandipur Division',
    forestRange: 'Maddur Range',
    coordinates: [11.68, 76.64],
    alertTime: '2026-06-01T22:15:00Z',
    acknowledged: true,
    assignedOfficer: 'Arjun Nair',
    responseStatus: 'Area Cleared',
    lifecycleStatus: 'Resolved',
    sourceType: 'night_watch',
  },
];

test('RBAC helpers enforce policy, retry, and officer action permissions accurately', () => {
  assert.equal(canManageNightWatchPolicies({ role: 'admin' }), true);
  assert.equal(canManageNightWatchPolicies({ role: 'reviewer' }), true);
  assert.equal(canManageNightWatchPolicies({ role: 'operator' }), false);

  assert.equal(canRetryNightWatchNotifications({ role: 'admin' }), true);
  assert.equal(canRetryNightWatchNotifications({ role: 'operator' }), false);

  assert.equal(canPerformOfficerActions({ role: 'operator' }), true);
  assert.equal(canPerformOfficerActions({ role: 'viewer' }), false);
  assert.equal(canManageNightWatchSchedules({ roles: ['rfo'] }), true);
});

test('filterNightWatchAlerts filters by severity, lifecycle state, range, and search', () => {
  const unack = filterNightWatchAlerts(sampleAlerts, {
    severity: 'all',
    lifecycleStatus: 'unacknowledged',
    forestRange: 'all',
    search: '',
  });
  assert.deepEqual(
    unack.map((a) => a.id),
    ['nw-1']
  );

  const activeMaddur = filterNightWatchAlerts(sampleAlerts, {
    severity: 'all',
    lifecycleStatus: 'active',
    forestRange: 'Maddur Range',
    search: 'tiger',
  });
  assert.deepEqual(
    activeMaddur.map((a) => a.id),
    ['nw-1']
  );
});

test('formatDeliveryStatus keeps SENT distinct from DELIVERED and READ', () => {
  const sent = formatDeliveryStatus('SENT');
  const delivered = formatDeliveryStatus('DELIVERED');
  const read = formatDeliveryStatus('READ');
  const failed = formatDeliveryStatus('FAILED');

  assert.equal(sent.label, 'Sent (Pending Delivery)');
  assert.equal(sent.tone, 'sky');
  assert.equal(delivered.label, 'Delivered');
  assert.equal(delivered.tone, 'emerald');
  assert.equal(read.label, 'Read');
  assert.equal(failed.tone, 'red');
});

test('canRetryDeliveryRecord allows retry only for FAILED, RETRYING, or PENDING attempts', () => {
  const base: AlertDeliveryRecord = {
    id: 'del-1',
    alertId: 'nw-1',
    officerName: 'Arjun Nair',
    channel: 'whatsapp',
    routingBasis: 'night_watch_escalation_l0',
    status: 'FAILED',
    attemptNumber: 1,
    attemptedAt: '2026-06-01T23:30:05Z',
  };
  assert.equal(canRetryDeliveryRecord(base), true);
  assert.equal(canRetryDeliveryRecord({ ...base, status: 'RETRYING' }), true);
  assert.equal(canRetryDeliveryRecord({ ...base, status: 'SENT' }), false);
  assert.equal(canRetryDeliveryRecord({ ...base, status: 'DELIVERED' }), false);
  assert.equal(canRetryDeliveryRecord({ ...base, status: 'SKIPPED_NOT_CONFIGURED' }), false);
});

test('policy and schedule validators reject invalid inputs and accept valid configs', () => {
  assert.equal(
    validateEscalationPolicyInput({
      name: 'Maddur Critical Policy',
      ackTimeoutMinutes: 10,
      maxEscalationLevels: 3,
      channels: ['in_app', 'whatsapp'],
    }),
    null
  );
  assert.ok(
    validateEscalationPolicyInput({
      name: 'X',
      ackTimeoutMinutes: 10,
      maxEscalationLevels: 3,
      channels: ['in_app'],
    })
  );
  assert.ok(
    validateEscalationPolicyInput({
      name: 'Valid Name',
      ackTimeoutMinutes: 0,
      maxEscalationLevels: 3,
      channels: ['in_app'],
    })
  );
  assert.equal(
    validateScheduleInput({
      name: 'Default Night Watch',
      startTime: '23:00',
      endTime: '06:00',
      daysOfWeek: [0, 1, 2, 3, 4, 5, 6],
    }),
    null
  );
  assert.ok(
    validateScheduleInput({
      name: 'Bad Time',
      startTime: '25:00',
      endTime: '06:00',
      daysOfWeek: [1],
    })
  );
  assert.equal(formatEscalationLevel(0), 'L0 · Primary');
  assert.equal(formatEscalationLevel(1), 'L1 · Backup');
  assert.equal(formatEscalationLevel(2), 'L2 · Supervisor');
});
