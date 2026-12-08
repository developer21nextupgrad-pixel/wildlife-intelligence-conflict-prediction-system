import assert from 'node:assert/strict';
import test from 'node:test';

import {
  formatAnimalHistoryClearMessage,
  formatAnimalHistoryDeleteMessage,
  formatImageDeleteSuccessMessage,
  formatVideoDeleteSuccessMessage,
  getVideoJobDeleteDisabledReason,
  isVideoJobDeletable,
  pruneHistorySelection,
  toggleHistorySelection,
  toggleSelectAllHistory,
} from './mediaDeletionHelpers';

test('isVideoJobDeletable blocks queued and processing jobs and enforces canDelete', () => {
  assert.equal(isVideoJobDeletable({ status: 'completed', canDelete: true }), true);
  assert.equal(isVideoJobDeletable({ status: 'failed', canDelete: true }), true);
  assert.equal(isVideoJobDeletable({ status: 'queued', canDelete: true }), false);
  assert.equal(isVideoJobDeletable({ status: 'processing', canDelete: true }), false);
  assert.equal(isVideoJobDeletable({ status: 'completed', canDelete: false }), false);

  assert.match(
    getVideoJobDeleteDisabledReason({ status: 'processing', canDelete: true }) ?? '',
    /currently processing/i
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

  const clearHistoryMsg = formatAnimalHistoryClearMessage({
    status: 'cleared',
    animalId: 'a1',
    animalCode: 'TIG-001',
    clearedCount: 3,
    skippedUnauthorizedCount: 1,
    preservedIdentity: true,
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
});
