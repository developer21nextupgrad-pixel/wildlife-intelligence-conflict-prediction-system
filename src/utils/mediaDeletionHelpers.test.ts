import assert from 'node:assert/strict';
import test from 'node:test';

import {
  canDeleteAnimalIdentityCard,
  canDeleteReidMatchCard,
  formatAnimalHistoryClearMessage,
  formatAnimalHistoryDeleteMessage,
  formatAnimalIdentityDeleteMessage,
  formatImageDeleteSuccessMessage,
  formatReidMatchDeleteMessage,
  formatVideoDeleteSuccessMessage,
  getVideoJobDeleteDisabledReason,
  isVideoJobDeletable,
  pruneHistorySelection,
  resolveIdentityDeleteTarget,
  resolveNextSelectedAnimalId,
  toggleHistorySelection,
  toggleSelectAllHistory,
} from './mediaDeletionHelpers';

test('isVideoJobDeletable blocks queued, processing, and cancel_requested jobs and enforces canDelete', () => {
  assert.equal(isVideoJobDeletable({ status: 'completed', canDelete: true }), true);
  assert.equal(isVideoJobDeletable({ status: 'failed', canDelete: true }), true);
  assert.equal(isVideoJobDeletable({ status: 'cancelled', canDelete: true }), true);
  assert.equal(isVideoJobDeletable({ status: 'queued', canDelete: true }), false);
  assert.equal(isVideoJobDeletable({ status: 'processing', canDelete: true }), false);
  assert.equal(isVideoJobDeletable({ status: 'cancel_requested', canDelete: true }), false);
  assert.equal(isVideoJobDeletable({ status: 'completed', canDelete: false }), false);

  assert.match(
    getVideoJobDeleteDisabledReason({ status: 'processing', canDelete: true }) ?? '',
    /currently processing/i
  );
  assert.match(
    getVideoJobDeleteDisabledReason({ status: 'cancel_requested', canDelete: true }) ?? '',
    /cancelling/i
  );
  assert.match(
    getVideoJobDeleteDisabledReason({ status: 'completed', canDelete: false }) ?? '',
    /uploader/i
  );
  assert.equal(getVideoJobDeleteDisabledReason({ status: 'completed', canDelete: true }), null);
});

test('history selection helpers toggle, select-all, and prune safely', () => {
  let selected: string[] = [];
  selected = toggleHistorySelection(selected, 'h1');
  assert.deepEqual(selected, ['h1']);
  selected = toggleHistorySelection(selected, 'h2');
  assert.deepEqual(selected, ['h1', 'h2']);
  selected = toggleHistorySelection(selected, 'h1');
  assert.deepEqual(selected, ['h2']);

  assert.deepEqual(toggleSelectAllHistory(['h2'], ['h1', 'h2', 'h3']), ['h1', 'h2', 'h3']);
  assert.deepEqual(toggleSelectAllHistory(['h1', 'h2', 'h3'], ['h1', 'h2', 'h3']), []);
  assert.deepEqual(toggleSelectAllHistory(['h1'], []), []);

  assert.deepEqual(pruneHistorySelection(['h1', 'h2', 'stale'], ['h2', 'h3']), ['h2']);
});

test('resolveNextSelectedAnimalId drops removed empty cards and falls back cleanly', () => {
  assert.equal(resolveNextSelectedAnimalId('a1', [{ id: 'a1' }, { id: 'a2' }]), 'a1');
  assert.equal(resolveNextSelectedAnimalId('a1', [{ id: 'a2' }]), 'a2');
  assert.equal(resolveNextSelectedAnimalId('a1', [{ id: 'a1' }, { id: 'a2' }], 'a1'), 'a2');
  assert.equal(resolveNextSelectedAnimalId('a1', []), null);
  assert.equal(resolveNextSelectedAnimalId(null, [{ id: 'a2' }]), 'a2');
});

test('formatters accurately describe permanent deletion, preserved shared media, and retry queues', () => {
  const imgMsg = formatImageDeleteSuccessMessage('Bengal Tiger', {
    status: 'deleted',
    storageCleaned: true,
    storageObjectsCleaned: 2,
    storagePreservedReason: null,
    storageCleanupFailed: 0,
  });
  assert.match(imgMsg, /Permanently deleted "Bengal Tiger"/);
  assert.match(imgMsg, /Cleaned 2 unused media files/);

  const imgPreserved = formatImageDeleteSuccessMessage('Asian Elephant', {
    status: 'deleted',
    storageCleaned: false,
    storageObjectsCleaned: 0,
    storagePreservedReason: 'Referenced by linked sighting record(s).',
    storageCleanupFailed: 1,
  });
  assert.match(imgPreserved, /preserved/i);
  assert.match(imgPreserved, /queued for retry/i);

  const vidMsg = formatVideoDeleteSuccessMessage('trail_cam_01.mp4', {
    status: 'deleted',
    eventsDeleted: 14,
    storageObjectsCleaned: 3,
    storageObjectsPreserved: 1,
    storageCleanupFailed: 0,
  });
  assert.match(vidMsg, /Permanently deleted video "trail_cam_01.mp4"/);
  assert.match(vidMsg, /Removed 14 detection events/);
  assert.match(vidMsg, /Cleaned 3 unused media files/);
  assert.match(vidMsg, /Preserved 1 shared media asset/);

  const singleHistoryMsg = formatAnimalHistoryDeleteMessage({
    status: 'deleted',
    animalId: 'a1',
    animalCode: 'TIG-001',
    historyItemId: 'h1',
    preservedIdentity: true,
    identityRemoved: false,
    remainingHistoryCount: 2,
    updatedReferenceImageCount: 2,
    updatedTotalSightings: 2,
    storageObjectsCleaned: 1,
    storageObjectsPreserved: 0,
    storageCleanupFailed: 0,
    deletedAt: '2026-12-07T00:00:00Z',
    deletedBy: 'admin@wicps.local',
  });
  assert.match(singleHistoryMsg, /TIG-001/);
  assert.match(singleHistoryMsg, /animal identity preserved/i);

  const removedSingleMsg = formatAnimalHistoryDeleteMessage({
    status: 'deleted',
    animalId: 'a2',
    animalCode: 'TIG-002',
    historyItemId: 'h2',
    preservedIdentity: false,
    identityRemoved: true,
    remainingHistoryCount: 0,
    updatedReferenceImageCount: 0,
    updatedTotalSightings: 0,
    storageObjectsCleaned: 1,
    storageObjectsPreserved: 0,
    storageCleanupFailed: 0,
    deletedAt: '2026-12-07T00:00:00Z',
    deletedBy: 'admin@wicps.local',
  });
  assert.match(removedSingleMsg, /removed the empty provisional profile/i);

  const clearHistoryMsg = formatAnimalHistoryClearMessage({
    status: 'cleared',
    animalId: 'a1',
    animalCode: 'TIG-001',
    clearedCount: 3,
    skippedUnauthorizedCount: 1,
    preservedIdentity: true,
    identityRemoved: false,
    remainingHistoryCount: 1,
    updatedReferenceImageCount: 1,
    updatedTotalSightings: 1,
    storageObjectsCleaned: 2,
    storageObjectsPreserved: 1,
    storageCleanupFailed: 0,
    deletedAt: '2026-12-07T00:00:00Z',
    deletedBy: 'operator@wicps.local',
  });
  assert.match(clearHistoryMsg, /Cleared 3 detection history records from TIG-001/);
  assert.match(clearHistoryMsg, /animal identity preserved/i);
  assert.match(clearHistoryMsg, /Skipped 1 record/);

  const removedClearMsg = formatAnimalHistoryClearMessage({
    status: 'cleared',
    animalId: 'a3',
    animalCode: 'TIG-003',
    clearedCount: 2,
    skippedUnauthorizedCount: 0,
    preservedIdentity: false,
    identityRemoved: true,
    remainingHistoryCount: 0,
    updatedReferenceImageCount: 0,
    updatedTotalSightings: 0,
    storageObjectsCleaned: 2,
    storageObjectsPreserved: 0,
    storageCleanupFailed: 0,
    deletedAt: '2026-12-07T00:00:00Z',
    deletedBy: 'admin@wicps.local',
  });
  assert.match(removedClearMsg, /Cleared 2 detection history records from TIG-003/);
  assert.match(removedClearMsg, /removed the empty provisional profile/i);
});

test('canDeleteReidMatchCard honors server permission and reviewer/admin override', () => {
  assert.equal(canDeleteReidMatchCard({ canDelete: true }, false), true);
  assert.equal(canDeleteReidMatchCard({ canDelete: false }, false), false);
  assert.equal(canDeleteReidMatchCard({ canDelete: false }, true), true);
  assert.equal(canDeleteReidMatchCard({}, false), false);
  assert.equal(canDeleteReidMatchCard({}, true), true);
});

test('formatReidMatchDeleteMessage covers image deletion, video preservation, idempotency, and retry notices', () => {
  const imageDelMsg = formatReidMatchDeleteMessage({
    status: 'deleted',
    id: 'm1',
    sourceType: 'image',
    species: 'Asian Elephant',
    deletedSourceDetection: true,
    recordsDeleted: 1,
    reidRecordsDeleted: 2,
    affectedIdentityIds: ['id-1'],
    removedIdentityIds: ['id-1'],
    preservedIdentity: false,
    identityRemoved: true,
    storageObjectsCleaned: 2,
    storageObjectsPreserved: 0,
    storageCleanupFailed: 0,
    storagePreservedReason: null,
    deletedAt: '2026-12-08T00:00:00Z',
    deletedBy: 'admin@wicps.local',
  });
  assert.match(imageDelMsg, /Permanently deleted image detection "Asian Elephant"/);
  assert.match(imageDelMsg, /Removed 1 empty provisional profile/);
  assert.match(imageDelMsg, /Cleaned 2 unused media files/);

  const videoDelMsg = formatReidMatchDeleteMessage({
    status: 'deleted',
    id: 'm2',
    sourceType: 'video',
    species: 'Indian Leopard',
    deletedSourceDetection: false,
    recordsDeleted: 0,
    reidRecordsDeleted: 2,
    affectedIdentityIds: ['id-2'],
    removedIdentityIds: [],
    preservedIdentity: true,
    identityRemoved: false,
    storageObjectsCleaned: 1,
    storageObjectsPreserved: 1,
    storageCleanupFailed: 1,
    storagePreservedReason: 'Shared media preserved.',
    deletedAt: '2026-12-08T00:00:00Z',
    deletedBy: 'reviewer@wicps.local',
  });
  assert.match(videoDelMsg, /Permanently deleted video detection record "Indian Leopard"/);
  assert.match(videoDelMsg, /Cleaned 1 unused media file/);
  assert.match(videoDelMsg, /Shared or linked wildlife evidence was preserved/);
  assert.match(videoDelMsg, /1 storage cleanup\(s\) queued for retry/);

  const idempotentMsg = formatReidMatchDeleteMessage(
    {
      status: 'already_deleted',
      id: 'm3',
      sourceType: 'image',
      species: '',
      deletedSourceDetection: false,
      recordsDeleted: 0,
      reidRecordsDeleted: 0,
      affectedIdentityIds: [],
      removedIdentityIds: [],
      preservedIdentity: true,
      identityRemoved: false,
      storageObjectsCleaned: 0,
      storageObjectsPreserved: 0,
      storageCleanupFailed: 0,
      storagePreservedReason: null,
      deletedAt: '2026-12-08T00:00:00Z',
      deletedBy: 'admin@wicps.local',
    },
    'Equidae Family'
  );
  assert.match(idempotentMsg, /Record "Equidae Family" was already deleted/);
});

test('canDeleteAnimalIdentityCard honors server permission and reviewer/admin override', () => {
  assert.equal(canDeleteAnimalIdentityCard({ canDelete: true }, false), true);
  assert.equal(canDeleteAnimalIdentityCard({ canDelete: false }, false), false);
  assert.equal(canDeleteAnimalIdentityCard({ canDelete: false }, true), true);
  assert.equal(canDeleteAnimalIdentityCard({}, false), false);
  assert.equal(canDeleteAnimalIdentityCard({}, true), true);
});

test('formatAnimalIdentityDeleteMessage summarizes registry deletion, preserved media, retries, and idempotency', () => {
  const deletedMsg = formatAnimalIdentityDeleteMessage({
    status: 'deleted',
    id: 'ident-1',
    animalCode: 'ELE-004',
    species: 'Asian Elephant',
    recordsDeleted: 2,
    sourceDetectionsDeleted: 1,
    reidRecordsDeleted: 2,
    storageObjectsCleaned: 2,
    storageObjectsPreserved: 0,
    storageCleanupFailed: 0,
    storagePreservedReason: null,
    deletedAt: '2026-12-08T00:25:00Z',
    deletedBy: 'admin@wicps.local',
  });
  assert.match(deletedMsg, /Permanently deleted animal identity ELE-004 \(Asian Elephant\)/);
  assert.match(deletedMsg, /Removed 2 exclusive Re-ID records/);
  assert.match(deletedMsg, /Removed 1 exclusive image detection/);
  assert.match(deletedMsg, /Cleaned 2 unused media files/);

  const preservedMsg = formatAnimalIdentityDeleteMessage({
    status: 'deleted',
    id: 'ident-2',
    animalCode: 'CAN-002',
    species: 'Indian Leopard',
    recordsDeleted: 1,
    sourceDetectionsDeleted: 0,
    reidRecordsDeleted: 2,
    storageObjectsCleaned: 1,
    storageObjectsPreserved: 1,
    storageCleanupFailed: 1,
    storagePreservedReason: 'Shared asset preserved.',
    deletedAt: '2026-12-08T00:25:00Z',
    deletedBy: 'reviewer@wicps.local',
  });
  assert.match(preservedMsg, /Shared or linked wildlife evidence was preserved/);
  assert.match(preservedMsg, /1 storage cleanup\(s\) queued for retry/);

  const idempotentMsg = formatAnimalIdentityDeleteMessage(
    {
      status: 'already_deleted',
      id: 'ident-3',
      animalCode: '',
      species: '',
      recordsDeleted: 0,
      sourceDetectionsDeleted: 0,
      reidRecordsDeleted: 0,
      storageObjectsCleaned: 0,
      storageObjectsPreserved: 0,
      storageCleanupFailed: 0,
      storagePreservedReason: null,
      deletedAt: '2026-12-08T00:25:00Z',
      deletedBy: 'admin@wicps.local',
    },
    'TIG-009'
  );
  assert.match(idempotentMsg, /Animal identity "TIG-009" was already deleted/);
});

test('resolveIdentityDeleteTarget binds strictly to exact UUID and animalCode and never returns another card', () => {
  const registry = [
    { id: 'uuid-can-001', animalCode: 'CAN-001', species: 'Domestic Dog' },
    { id: 'uuid-leo-001', animalCode: 'LEO-001', species: 'Indian Leopard' },
  ];

  // Selecting LEO-001 resolves strictly to LEO-001's UUID even when CAN-001 is at index 0
  const leo = resolveIdentityDeleteTarget(registry, 'uuid-leo-001', 'LEO-001');
  assert.ok(leo);
  assert.equal(leo.id, 'uuid-leo-001');
  assert.equal(leo.animalCode, 'LEO-001');

  // Mismatched UUID + animalCode (e.g. CAN-001 UUID paired with LEO-001 label) is rejected
  assert.equal(resolveIdentityDeleteTarget(registry, 'uuid-can-001', 'LEO-001'), null);
  assert.equal(resolveIdentityDeleteTarget(registry, 'uuid-missing', 'LEO-001'), null);
  assert.equal(resolveIdentityDeleteTarget(registry, '', 'LEO-001'), null);
});



