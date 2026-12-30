import assert from 'node:assert/strict';
import test from 'node:test';

import {
  canAccessOfficeSecuritySubTab,
  formatBytes,
  formatOfficeModeLabel,
  formatOfficeSecurityEventType,
  isValidHhmmTime,
  normalizeOfficeSecurityTabId,
  rectanglePointsToPolygon,
  validateOfficeCameraForm,
  validateOfficeScheduleForm,
  validateZonePolygon,
} from './officeSecurityHelpers.ts';
import type { AuthenticatedUserProfile } from './authStorage.ts';

function makeUser(role: 'operator' | 'reviewer' | 'admin'): AuthenticatedUserProfile {
  const effectiveRoles =
    role === 'admin'
      ? ['admin', 'reviewer', 'operator']
      : role === 'reviewer'
      ? ['reviewer', 'operator']
      : ['operator'];
  return {
    id: `user-${role}`,
    subject: `${role}@example.org`,
    displayName: role,
    email: `${role}@example.org`,
    role,
    roles: [role],
    effectiveRoles,
    authMethod: 'local_jwt',
  };
}

test('Office Security RBAC enforces sub-tab access boundaries', () => {
  const op = makeUser('operator');
  const rev = makeUser('reviewer');
  const admin = makeUser('admin');

  assert.equal(canAccessOfficeSecuritySubTab(op, 'overview'), true);
  assert.equal(canAccessOfficeSecuritySubTab(op, 'events'), true);
  assert.equal(canAccessOfficeSecuritySubTab(op, 'evidence'), false);
  assert.equal(canAccessOfficeSecuritySubTab(op, 'settings'), false);

  assert.equal(canAccessOfficeSecuritySubTab(rev, 'evidence'), true);
  assert.equal(canAccessOfficeSecuritySubTab(rev, 'settings'), false);

  assert.equal(canAccessOfficeSecuritySubTab(admin, 'settings'), true);
  assert.equal(canAccessOfficeSecuritySubTab(null, 'overview'), false);
});

test('Office Security formatters and tab normalization behave consistently', () => {
  assert.equal(formatOfficeSecurityEventType('possible_laptop_removal'), 'Possible Laptop Removal');
  assert.equal(formatOfficeSecurityEventType('loitering_detected'), 'Loitering Detected');
  assert.equal(
    formatOfficeModeLabel({
      effectiveMode: 'armed_restricted',
      monitoringActive: true,
      isRestrictedHours: true,
      isOfficeOpen: false,
      isHoliday: false,
      isWorkingDay: true,
      timezoneName: 'Asia/Kolkata',
      localTimestampIso: '2026-12-28T23:00:00+05:30',
      reason: 'Restricted',
    }).tone,
    'red'
  );
  assert.equal(normalizeOfficeSecurityTabId('office_security'), 'office-security');
  assert.equal(normalizeOfficeSecurityTabId('night-watch'), null);
  assert.equal(formatBytes(0), '0 B');
  assert.equal(formatBytes(2048), '2.0 KB');
  assert.equal(formatBytes(2 * 1024 * 1024), '2.00 MB');
});

test('Office Security form and polygon validators enforce constraints', () => {
  assert.equal(isValidHhmmTime('10:00'), true);
  assert.equal(isValidHhmmTime('23:59'), true);
  assert.equal(isValidHhmmTime('24:00'), false);

  assert.equal(
    validateOfficeCameraForm({
      cameraCode: 'OFF-01',
      name: 'Main Door',
      officeLocation: 'HQ Floor 2',
      streamUrl: 'rtsp://192.168.1.5:554/ch1',
      isCreate: true,
    }),
    null
  );
  assert.notEqual(
    validateOfficeCameraForm({
      cameraCode: 'OFF-01',
      name: 'Main Door',
      officeLocation: 'HQ Floor 2',
      streamUrl: 'http://insecure.example.com/feed',
      isCreate: true,
    }),
    null
  );

  assert.equal(
    validateOfficeScheduleForm({
      name: 'HQ Default',
      openingTime: '10:00',
      closingTime: '22:00',
      restrictedStartTime: '22:00',
      restrictedEndTime: '06:00',
      timezoneName: 'Asia/Kolkata',
      workingDays: [0, 1, 2, 3, 4, 5],
    }),
    null
  );
  assert.notEqual(
    validateOfficeScheduleForm({
      name: 'HQ Default',
      openingTime: '10:00',
      closingTime: '22:00',
      restrictedStartTime: '22:00',
      restrictedEndTime: '06:00',
      timezoneName: 'Asia/Kolkata',
      workingDays: [],
    }),
    null
  );

  const rect = rectanglePointsToPolygon([0.2, 0.2], [0.8, 0.7]);
  assert.equal(rect.length, 4);
  assert.equal(validateZonePolygon(rect), null);
  assert.notEqual(validateZonePolygon([[0.1, 0.1], [0.2, 0.2]]), null);
});
