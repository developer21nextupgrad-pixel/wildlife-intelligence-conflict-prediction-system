import {
  AnimalHistoryClearResult,
  AnimalHistoryDeleteResult,
  AnimalIdentityDeleteResult,
  AnimalIdentitySummary,
  ReidMatchDeleteResult,
  ReidMatchRecord,
  VideoDetectionJob,
  VideoDetectionJobStatus,
} from '../types';

const ACTIVE_VIDEO_STATUSES = new Set<VideoDetectionJobStatus>([
  'queued',
  'processing',
  'cancel_requested',
]);

export function isVideoJobDeletable(job: Pick<VideoDetectionJob, 'status' | 'canDelete'>): boolean {
  if (!job.canDelete) return false;
  return !ACTIVE_VIDEO_STATUSES.has(job.status);
}

export function getVideoJobDeleteDisabledReason(
  job: Pick<VideoDetectionJob, 'status' | 'canDelete'>
): string | null {
  if (!job.canDelete) {
    return 'Only the uploader, a reviewer, or an administrator can delete this video.';
  }
  if (ACTIVE_VIDEO_STATUSES.has(job.status)) {
    return 'Cannot delete a video while it is queued, currently processing, or cancelling.';
  }
  return null;
}

export function toggleHistorySelection(selectedIds: string[], itemId: string): string[] {
  if (selectedIds.includes(itemId)) {
    return selectedIds.filter((id) => id !== itemId);
  }
  return [...selectedIds, itemId];
}

export function pruneHistorySelection(selectedIds: string[], visibleIds: string[]): string[] {
  const visibleSet = new Set(visibleIds);
  return selectedIds.filter((id) => visibleSet.has(id));
}

export function toggleSelectAllHistory(selectedIds: string[], visibleIds: string[]): string[] {
  if (visibleIds.length === 0) return [];
  const allSelected = visibleIds.every((id) => selectedIds.includes(id));
  return allSelected ? [] : [...visibleIds];
}

export function formatImageDeleteSuccessMessage(
  label: string,
  res: {
    status: string;
    storageCleaned: boolean;
    storageObjectsCleaned?: number;
    storagePreservedReason: string | null;
    storageCleanupFailed?: number;
  }
): string {
  const verb = res.status === 'deleted' ? 'Permanently deleted' : 'Removed';
  const parts: string[] = [`${verb} "${label}" from photo detections.`];
  if (res.storagePreservedReason) {
    parts.push('Shared or linked wildlife evidence was preserved.');
  } else if (res.storageCleaned || (res.storageObjectsCleaned ?? 0) > 0) {
    const cleanedCount = res.storageObjectsCleaned ?? 1;
    parts.push(
      `Cleaned ${cleanedCount} unused media file${cleanedCount === 1 ? '' : 's'} from storage.`
    );
  }
  if ((res.storageCleanupFailed ?? 0) > 0) {
    parts.push(
      `${res.storageCleanupFailed} storage cleanup operation(s) failed and were queued for retry.`
    );
  }
  return parts.join(' ');
}

export function formatVideoDeleteSuccessMessage(
  filename: string,
  res: {
    status: string;
    eventsDeleted?: number;
    storageObjectsCleaned: number;
    storageObjectsPreserved?: number;
    storageCleanupFailed?: number;
  }
): string {
  const verb = res.status === 'deleted' ? 'Permanently deleted' : 'Archived';
  const parts: string[] = [`${verb} video "${filename}".`];
  if ((res.eventsDeleted ?? 0) > 0) {
    parts.push(`Removed ${res.eventsDeleted} detection event${res.eventsDeleted === 1 ? '' : 's'}.`);
  }
  if (res.storageObjectsCleaned > 0) {
    parts.push(
      `Cleaned ${res.storageObjectsCleaned} unused media file${res.storageObjectsCleaned === 1 ? '' : 's'}.`
    );
  }
  if ((res.storageObjectsPreserved ?? 0) > 0) {
    parts.push(
      `Preserved ${res.storageObjectsPreserved} shared media asset${res.storageObjectsPreserved === 1 ? '' : 's'}.`
    );
  }
  if ((res.storageCleanupFailed ?? 0) > 0) {
    parts.push(
      `${res.storageCleanupFailed} storage deletion(s) were queued for retry.`
    );
  }
  return parts.join(' ');
}

export function resolveNextSelectedAnimalId(
  currentSelectedId: string | null,
  refreshedItems: ReadonlyArray<{ id: string }>,
  removedAnimalId?: string | null
): string | null {
  const candidates = removedAnimalId
    ? refreshedItems.filter((item) => item.id !== removedAnimalId)
    : refreshedItems;
  if (candidates.length === 0) return null;
  if (currentSelectedId && candidates.some((item) => item.id === currentSelectedId)) {
    return currentSelectedId;
  }
  return candidates[0].id;
}

export function formatAnimalHistoryDeleteMessage(res: AnimalHistoryDeleteResult): string {
  const identityRemoved = Boolean(res.identityRemoved || !res.preservedIdentity);
  const parts: string[] = [
    identityRemoved
      ? `Permanently deleted the last detection record from ${res.animalCode} and removed the empty provisional profile from the registry.`
      : `Permanently deleted 1 detection history record from ${res.animalCode} (animal identity preserved).`,
  ];
  if (res.storageObjectsCleaned > 0) {
    parts.push(
      `Cleaned ${res.storageObjectsCleaned} unused crop file${res.storageObjectsCleaned === 1 ? '' : 's'}.`
    );
  }
  if (res.storageObjectsPreserved > 0) {
    parts.push(
      `Preserved ${res.storageObjectsPreserved} shared media asset${res.storageObjectsPreserved === 1 ? '' : 's'}.`
    );
  }
  if (res.storageCleanupFailed > 0) {
    parts.push(`${res.storageCleanupFailed} storage cleanup(s) queued for retry.`);
  }
  return parts.join(' ');
}

export function formatAnimalHistoryClearMessage(res: AnimalHistoryClearResult): string {
  const identityRemoved = Boolean(res.identityRemoved || !res.preservedIdentity);
  if (res.clearedCount === 0) {
    if (identityRemoved) {
      return `Removed empty provisional profile ${res.animalCode} from the Unified Animal Registry.`;
    }
    if (res.skippedUnauthorizedCount > 0) {
      return `No records were cleared: ${res.skippedUnauthorizedCount} record(s) require reviewer or admin permissions.`;
    }
    return `No detection history records matched for ${res.animalCode}.`;
  }
  const parts: string[] = [
    identityRemoved
      ? `Cleared ${res.clearedCount} detection history record${res.clearedCount === 1 ? '' : 's'} from ${res.animalCode} and removed the empty provisional profile from the registry.`
      : `Cleared ${res.clearedCount} detection history record${res.clearedCount === 1 ? '' : 's'} from ${res.animalCode} (animal identity preserved).`,
  ];
  if (res.storageObjectsCleaned > 0) {
    parts.push(
      `Cleaned ${res.storageObjectsCleaned} unused media file${res.storageObjectsCleaned === 1 ? '' : 's'}.`
    );
  }
  if (res.storageObjectsPreserved > 0) {
    parts.push(
      `Preserved ${res.storageObjectsPreserved} shared media asset${res.storageObjectsPreserved === 1 ? '' : 's'}.`
    );
  }
  if (res.skippedUnauthorizedCount > 0) {
    parts.push(
      `Skipped ${res.skippedUnauthorizedCount} record(s) requiring elevated permissions.`
    );
  }
  if (res.storageCleanupFailed > 0) {
    parts.push(`${res.storageCleanupFailed} storage cleanup(s) queued for retry.`);
  }
  return parts.join(' ');
}

export function canDeleteReidMatchCard(
  match: Pick<ReidMatchRecord, 'canDelete'>,
  isReviewerOrAdmin: boolean
): boolean {
  return Boolean(match.canDelete || isReviewerOrAdmin);
}

export function formatReidMatchDeleteMessage(
  res: ReidMatchDeleteResult,
  fallbackLabel?: string
): string {
  const label = (res.species || fallbackLabel || 'detection record').trim();
  if (res.status === 'already_deleted') {
    return `Record "${label}" was already deleted. Queue refreshed.`;
  }
  const parts: string[] = [
    res.deletedSourceDetection
      ? `Permanently deleted image detection "${label}" and its Re-ID review record.`
      : `Permanently deleted ${res.sourceType} detection record "${label}".`,
  ];
  if (res.identityRemoved) {
    const count = Math.max(1, res.removedIdentityIds.length);
    parts.push(
      `Removed ${count} empty provisional profile${count === 1 ? '' : 's'} with no remaining references.`
    );
  }
  if (res.storageObjectsCleaned > 0) {
    parts.push(
      `Cleaned ${res.storageObjectsCleaned} unused media file${res.storageObjectsCleaned === 1 ? '' : 's'} from storage.`
    );
  }
  if (res.storageObjectsPreserved > 0 || res.storagePreservedReason) {
    parts.push('Shared or linked wildlife evidence was preserved.');
  }
  if (res.storageCleanupFailed > 0) {
    parts.push(`${res.storageCleanupFailed} storage cleanup(s) queued for retry.`);
  }
  return parts.join(' ');
}

export function canDeleteAnimalIdentityCard(
  identity: Pick<AnimalIdentitySummary, 'canDelete'>,
  isReviewerOrAdmin: boolean
): boolean {
  return Boolean(identity.canDelete || isReviewerOrAdmin);
}

export function resolveIdentityDeleteTarget<T extends Pick<AnimalIdentitySummary, 'id' | 'animalCode'>>(
  animals: ReadonlyArray<T>,
  targetId: string | null | undefined,
  expectedAnimalCode?: string | null
): T | null {
  const cleanId = (targetId || '').trim();
  if (!cleanId) return null;
  const matched = animals.find((item) => item.id === cleanId);
  if (!matched) return null;
  const cleanExpectedCode = (expectedAnimalCode || '').trim().toUpperCase();
  if (
    cleanExpectedCode &&
    (matched.animalCode || '').trim().toUpperCase() !== cleanExpectedCode
  ) {
    return null;
  }
  return matched;
}

export function formatAnimalIdentityDeleteMessage(
  res: AnimalIdentityDeleteResult,
  fallbackCode?: string
): string {
  const code = (res.animalCode || fallbackCode || 'animal profile').trim();
  if (res.status === 'already_deleted') {
    return `Animal identity "${code}" was already deleted. Registry refreshed.`;
  }
  const speciesSuffix = res.species ? ` (${res.species})` : '';
  const parts: string[] = [
    `Permanently deleted animal identity ${code}${speciesSuffix} from the Unified Animal Registry.`,
  ];
  if (res.reidRecordsDeleted > 0) {
    parts.push(
      `Removed ${res.reidRecordsDeleted} exclusive Re-ID record${res.reidRecordsDeleted === 1 ? '' : 's'}.`
    );
  }
  if (res.sourceDetectionsDeleted > 0) {
    parts.push(
      `Removed ${res.sourceDetectionsDeleted} exclusive image detection${res.sourceDetectionsDeleted === 1 ? '' : 's'}.`
    );
  }
  if (res.storageObjectsCleaned > 0) {
    parts.push(
      `Cleaned ${res.storageObjectsCleaned} unused media file${res.storageObjectsCleaned === 1 ? '' : 's'} from storage.`
    );
  }
  if (res.storageObjectsPreserved > 0 || res.storagePreservedReason) {
    parts.push('Shared or linked wildlife evidence was preserved.');
  }
  if (res.storageCleanupFailed > 0) {
    parts.push(`${res.storageCleanupFailed} storage cleanup(s) queued for retry.`);
  }
  return parts.join(' ');
}
