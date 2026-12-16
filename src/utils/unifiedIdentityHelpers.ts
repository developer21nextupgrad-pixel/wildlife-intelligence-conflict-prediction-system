import {
  AnimalIdentitySummary,
  DetectionSourceType,
  UnifiedDetectionHistoryItem,
} from '../types';
import { normalizeUniversalTaxonFamilyKey } from './taxonomyHelpers';

export interface DetectionSourceMeta {
  key: DetectionSourceType;
  label: string;
  shortLabel: string;
  badgeClasses: string;
  dotClasses: string;
}

export function normalizeDetectionSource(raw?: string | null): DetectionSourceType {
  const clean = (raw || 'image').trim().toLowerCase();
  if (clean === 'video') return 'video';
  if (clean === 'cctv') return 'cctv';
  return 'image';
}

export function getDetectionSourceMeta(raw?: string | null): DetectionSourceMeta {
  const key = normalizeDetectionSource(raw);
  switch (key) {
    case 'video':
      return {
        key: 'video',
        label: 'Uploaded Video',
        shortLabel: 'Video',
        badgeClasses: 'bg-violet-950/70 text-violet-300 border-violet-700/70',
        dotClasses: 'bg-violet-400',
      };
    case 'cctv':
      return {
        key: 'cctv',
        label: 'Live CCTV',
        shortLabel: 'CCTV',
        badgeClasses: 'bg-rose-950/70 text-rose-300 border-rose-700/70',
        dotClasses: 'bg-rose-400',
      };
    case 'image':
    default:
      return {
        key: 'image',
        label: 'Photo Detection',
        shortLabel: 'Image',
        badgeClasses: 'bg-sky-950/70 text-sky-300 border-sky-700/70',
        dotClasses: 'bg-sky-400',
      };
  }
}

export function formatSourceBreakdown(sourceCounts?: Record<string, number> | null): string {
  if (!sourceCounts) return 'No recorded events';
  const order: Array<[DetectionSourceType, string]> = [
    ['image', 'Image'],
    ['video', 'Video'],
    ['cctv', 'CCTV'],
  ];
  const parts = order
    .map(([key, label]) => {
      const count = Number(sourceCounts[key] ?? 0);
      return count > 0 ? `${count} ${label}` : null;
    })
    .filter((p): p is string => Boolean(p));
  return parts.length > 0 ? parts.join(' · ') : 'No recorded events';
}

export function sortDetectionHistoryChronological(
  items: UnifiedDetectionHistoryItem[]
): UnifiedDetectionHistoryItem[] {
  return [...items].sort((a, b) => {
    const ta = Date.parse(a.observedAt);
    const tb = Date.parse(b.observedAt);
    const safeA = Number.isNaN(ta) ? 0 : ta;
    const safeB = Number.isNaN(tb) ? 0 : tb;
    if (safeB !== safeA) return safeB - safeA;
    return b.id.localeCompare(a.id);
  });
}

export function filterDetectionHistoryBySource(
  items: UnifiedDetectionHistoryItem[],
  sourceFilter: 'all' | DetectionSourceType
): UnifiedDetectionHistoryItem[] {
  if (sourceFilter === 'all') return sortDetectionHistoryChronological(items);
  return sortDetectionHistoryChronological(
    items.filter((item) => normalizeDetectionSource(item.sourceType) === sourceFilter)
  );
}

export function normalizeSpeciesFamilyKey(
  species: string,
  scientificName?: string | null,
  hierarchy?: Record<string, string | null> | null,
  speciesFamily?: string | null
): string {
  return normalizeUniversalTaxonFamilyKey(species, scientificName, hierarchy, speciesFamily);
}

export function getEligibleMergeTargets(
  sourceAnimal: AnimalIdentitySummary,
  candidates: AnimalIdentitySummary[]
): AnimalIdentitySummary[] {
  const srcFamily = normalizeSpeciesFamilyKey(
    sourceAnimal.species,
    sourceAnimal.scientificName,
    sourceAnimal.taxonomicHierarchy,
    sourceAnimal.speciesFamily
  );
  return candidates.filter((cand) => {
    if (cand.id === sourceAnimal.id) return false;
    if (cand.status === 'merged' || cand.status === 'retired') return false;
    return (
      normalizeSpeciesFamilyKey(
        cand.species,
        cand.scientificName,
        cand.taxonomicHierarchy,
        cand.speciesFamily
      ) === srcFamily
    );
  });
}

export function validateMergeSelection(
  sourceAnimal: AnimalIdentitySummary | null,
  targetAnimal: AnimalIdentitySummary | null
): { valid: true } | { valid: false; error: string } {
  if (!sourceAnimal) {
    return { valid: false, error: 'Source animal profile is required.' };
  }
  if (!targetAnimal) {
    return { valid: false, error: 'Select a target canonical Animal ID to merge into.' };
  }
  if (sourceAnimal.id === targetAnimal.id) {
    return { valid: false, error: 'Cannot merge an animal profile into itself.' };
  }
  if (sourceAnimal.status === 'merged') {
    return { valid: false, error: `${sourceAnimal.animalCode} has already been merged.` };
  }
  if (targetAnimal.status === 'merged' || targetAnimal.status === 'retired') {
    return {
      valid: false,
      error: `Cannot merge into ${targetAnimal.animalCode} because its status is ${targetAnimal.status}.`,
    };
  }
  if (
    normalizeSpeciesFamilyKey(
      sourceAnimal.species,
      sourceAnimal.scientificName,
      sourceAnimal.taxonomicHierarchy,
      sourceAnimal.speciesFamily
    ) !==
    normalizeSpeciesFamilyKey(
      targetAnimal.species,
      targetAnimal.scientificName,
      targetAnimal.taxonomicHierarchy,
      targetAnimal.speciesFamily
    )
  ) {
    return {
      valid: false,
      error: `Species mismatch: cannot merge ${sourceAnimal.species} into ${targetAnimal.species}.`,
    };
  }
  return { valid: true };
}

export interface AnimalRegistryFilterState {
  page?: number;
  pageSize?: number;
  species?: string;
  status?: string;
  verificationStatus?: string;
  source?: string;
  location?: string;
  dateFrom?: string;
  dateTo?: string;
  includeMerged?: boolean;
  search?: string;
}

export function buildAnimalRegistryQueryParams(
  filters: AnimalRegistryFilterState = {}
): URLSearchParams {
  const qs = new URLSearchParams();
  qs.set('page', String(filters.page ?? 1));
  qs.set('page_size', String(filters.pageSize ?? 50));
  if (filters.species && filters.species !== 'All') {
    qs.set('species', filters.species.trim());
  }
  if (filters.status && filters.status !== 'All') {
    qs.set('status', filters.status.trim());
  }
  if (filters.verificationStatus && filters.verificationStatus !== 'All') {
    qs.set('verification_status', filters.verificationStatus.trim());
  }
  if (filters.source && filters.source !== 'All') {
    qs.set('source', normalizeDetectionSource(filters.source));
  }
  if (filters.location && filters.location.trim()) {
    qs.set('location', filters.location.trim());
  }
  if (filters.dateFrom && filters.dateFrom.trim()) {
    const dt = new Date(filters.dateFrom.trim());
    if (!Number.isNaN(dt.getTime())) {
      qs.set('date_from', dt.toISOString());
    }
  }
  if (filters.dateTo && filters.dateTo.trim()) {
    const raw = filters.dateTo.trim();
    const dt = new Date(raw);
    if (!Number.isNaN(dt.getTime())) {
      if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
        dt.setUTCHours(23, 59, 59, 999);
      }
      qs.set('date_to', dt.toISOString());
    }
  }
  if (filters.includeMerged) {
    qs.set('include_merged', 'true');
  }
  if (filters.search && filters.search.trim()) {
    qs.set('search', filters.search.trim());
  }
  return qs;
}
