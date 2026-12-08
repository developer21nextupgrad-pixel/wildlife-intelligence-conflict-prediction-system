import {
  AnimalHistoryClearResult,
  AnimalHistoryDeleteResult,
  VideoDetectionJob,
  VideoDetectionJobStatus,
} from '../types';

const ACTIVE_VIDEO_STATUSES = new Set<VideoDetectionJobStatus>(['queued', 'processing']);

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
    return 'Cannot delete a video while it is queued or currently processing.';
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

export function formatAnimalHistoryDeleteMessage(res: AnimalHistoryDeleteResult): string {
  const parts: string[] = [
    `Permanently deleted 1 detection history record from ${res.animalCode} (animal identity preserved).`,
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
  if (res.clearedCount === 0) {
    if (res.skippedUnauthorizedCount > 0) {
      return `No records were cleared: ${res.skippedUnauthorizedCount} record(s) require reviewer or admin permissions.`;
    }
    return `No detection history records matched for ${res.animalCode}.`;
  }
  const parts: string[] = [
    `Cleared ${res.clearedCount} detection history record${res.clearedCount === 1 ? '' : 's'} from ${res.animalCode} (animal identity preserved).`,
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
