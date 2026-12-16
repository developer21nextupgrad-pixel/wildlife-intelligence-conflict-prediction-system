import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AnimalIdentityDetail,
  AnimalIdentitySummary,
  AnimalSighting,
  DetectionSourceType,
  TaxonReferenceItem,
  UnifiedDetectionHistoryItem,
} from '../types';
import { ApiBridgeError, apiBridge } from '../services/apiBridge';
import { classifyApiError } from '../utils/requestCoordinator';
import { AuthenticatedUserProfile, canReviewReid } from '../utils/authStorage';
import {
  filterDetectionHistoryBySource,
  formatSourceBreakdown,
  getDetectionSourceMeta,
  getEligibleMergeTargets,
  validateMergeSelection,
} from '../utils/unifiedIdentityHelpers';
import {
  formatTaxonomicBreadcrumb,
  formatTaxonomicRankLabel,
} from '../utils/taxonomyHelpers';
import {
  canDeleteAnimalIdentityCard,
  formatAnimalHistoryClearMessage,
  formatAnimalHistoryDeleteMessage,
  formatAnimalIdentityDeleteMessage,
  pruneHistorySelection,
  resolveIdentityDeleteTarget,
  resolveNextSelectedAnimalId,
  toggleHistorySelection,
  toggleSelectAllHistory,
} from '../utils/mediaDeletionHelpers';
import { formatVideoTimestamp } from '../utils/videoDetectionHelpers';
import { AuthImage } from './AuthImage';
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  Clock,
  Fingerprint,
  GitMerge,
  History,
  Image as ImageIcon,
  Loader2,
  MapPin,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react';

interface AnimalRegistryTabProps {
  currentUser?: AuthenticatedUserProfile | null;
  selectedAnimalId?: string | null;
  onDataChanged?: () => void;
  onOpenMovementMap?: (animalId: string) => void;
}

function formatDt(val?: string | null): string {
  if (!val) return '—';
  const d = new Date(val);
  if (Number.isNaN(d.getTime())) return val;
  return d.toLocaleString('en-IN', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

export const AnimalRegistryTab: React.FC<AnimalRegistryTabProps> = ({
  currentUser = null,
  selectedAnimalId = null,
  onDataChanged,
  onOpenMovementMap,
}) => {
  const canMerge = canReviewReid(currentUser);

  const [animals, setAnimals] = useState<AnimalIdentitySummary[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState<string>('');
  const [speciesFilter, setSpeciesFilter] = useState<string>('All');
  const [sourceFilter, setSourceFilter] = useState<string>('All');
  const [verificationFilter, setVerificationFilter] = useState<string>('All');
  const [locationFilter, setLocationFilter] = useState<string>('');
  const [dateFrom, setDateFrom] = useState<string>('');
  const [dateTo, setDateTo] = useState<string>('');

  const [selectedId, setSelectedId] = useState<string | null>(selectedAnimalId);
  const [detail, setDetail] = useState<AnimalIdentityDetail | null>(null);
  const [sightings, setSightings] = useState<AnimalSighting[]>([]);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [historySourceFilter, setHistorySourceFilter] = useState<'all' | DetectionSourceType>('all');
  const [referenceTaxa, setReferenceTaxa] = useState<TaxonReferenceItem[]>([]);

  // Merge duplicate identity modal state
  const [isMergeOpen, setIsMergeOpen] = useState<boolean>(false);
  const [mergeCandidates, setMergeCandidates] = useState<AnimalIdentitySummary[]>([]);
  const [loadingMergeCandidates, setLoadingMergeCandidates] = useState<boolean>(false);
  const [mergeTargetId, setMergeTargetId] = useState<string>('');
  const [mergeReason, setMergeReason] = useState<string>('');
  const [isMerging, setIsMerging] = useState<boolean>(false);
  const [mergeError, setMergeError] = useState<string | null>(null);

  // Detection history deletion & clear-history state
  const [selectedHistoryIds, setSelectedHistoryIds] = useState<string[]>([]);
  const [singleHistoryDeleteTarget, setSingleHistoryDeleteTarget] =
    useState<UnifiedDetectionHistoryItem | null>(null);
  const [clearHistoryScope, setClearHistoryScope] = useState<'selected' | 'all' | null>(null);
  const [isDeletingHistory, setIsDeletingHistory] = useState<boolean>(false);

  // Permanent animal identity deletion state (registry card action)
  const [identityDeleteTarget, setIdentityDeleteTarget] =
    useState<AnimalIdentitySummary | null>(null);
  const [isDeletingIdentity, setIsDeletingIdentity] = useState<boolean>(false);
  const [deleteConflictBanner, setDeleteConflictBanner] = useState<string | null>(null);

  useEffect(() => {
    if (selectedAnimalId) {
      setSelectedId(selectedAnimalId);
    }
  }, [selectedAnimalId]);

  useEffect(() => {
    setSelectedHistoryIds([]);
    setSingleHistoryDeleteTarget(null);
    setClearHistoryScope(null);
  }, [selectedId]);

  // Keep any open identity delete modal strictly synchronized with the live registry list
  useEffect(() => {
    if (!identityDeleteTarget || isDeletingIdentity) return;
    const liveMatch = resolveIdentityDeleteTarget(
      animals,
      identityDeleteTarget.id,
      identityDeleteTarget.animalCode
    );
    if (!liveMatch) {
      setIdentityDeleteTarget(null);
    }
  }, [animals, identityDeleteTarget, isDeletingIdentity]);

  const [debouncedSearch, setDebouncedSearch] = useState<string>('');
  const [debouncedLocationFilter, setDebouncedLocationFilter] = useState<string>('');

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search);
      setDebouncedLocationFilter(locationFilter);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search, locationFilter]);

  const loadAnimals = useCallback(
    async (options?: {
      removedAnimalId?: string | null;
      forceRefresh?: boolean;
    }): Promise<AnimalIdentitySummary[] | null> => {
      setLoading(true);
      setError(null);
      try {
        const fetchList = () =>
          apiBridge.getAnimalIdentities({
            page: 1,
            pageSize: 50,
            species: speciesFilter,
            source: sourceFilter,
            verificationStatus: verificationFilter,
            location: debouncedLocationFilter,
            dateFrom,
            dateTo,
            search: debouncedSearch,
          });
        const res = options?.forceRefresh
          ? await apiBridge.withManualRefresh(fetchList)
          : await fetchList();
        setAnimals(res.items);
        setTotal(res.total);
        if (res.items.length === 0) {
          setSelectedId(null);
          setDetail(null);
          setSightings([]);
        } else {
          setSelectedId((prev) =>
            resolveNextSelectedAnimalId(prev, res.items, options?.removedAnimalId)
          );
        }
        return res.items;
      } catch (err) {
        setError(classifyApiError(err).userMessage);
        return null;
      } finally {
        setLoading(false);
      }
    },
    [
      debouncedSearch,
      speciesFilter,
      sourceFilter,
      verificationFilter,
      debouncedLocationFilter,
      dateFrom,
      dateTo,
    ]
  );

  useEffect(() => {
    void loadAnimals();
  }, [loadAnimals]);

  useEffect(() => {
    let cancelled = false;
    apiBridge
      .getReferenceTaxa()
      .then((res) => {
        if (!cancelled && Array.isArray(res.items)) {
          setReferenceTaxa(res.items);
        }
      })
      .catch(() => {
        // Fallback gracefully to observed animal species if reference endpoint is unreachable
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const dynamicSpeciesOptions = useMemo(() => {
    const names = new Set<string>();
    for (const t of referenceTaxa) {
      if (t.commonName && t.commonName.trim()) {
        names.add(t.commonName.trim());
      }
    }
    for (const a of animals) {
      if (a.species && a.species.trim()) {
        names.add(a.species.trim());
      }
    }
    if (speciesFilter && speciesFilter !== 'All') {
      names.add(speciesFilter);
    }
    return Array.from(names).sort((a, b) => a.localeCompare(b));
  }, [referenceTaxa, animals, speciesFilter]);

  const loadSelectedDetail = useCallback(async (id: string) => {
    setLoadingDetail(true);
    try {
      const [d, s] = await Promise.all([
        apiBridge.getAnimalIdentityDetail(id),
        apiBridge.getAnimalIdentitySightings(id),
      ]);
      setDetail(d);
      setSightings(s);
    } catch {
      setDetail(null);
      setSightings([]);
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    setHistorySourceFilter('all');
    if (!selectedId) {
      setDetail(null);
      setSightings([]);
      return;
    }
    let cancelled = false;
    setLoadingDetail(true);
    Promise.all([
      apiBridge.getAnimalIdentityDetail(selectedId),
      apiBridge.getAnimalIdentitySightings(selectedId),
    ])
      .then(([d, s]) => {
        if (!cancelled) {
          setDetail(d);
          setSightings(s);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setDetail(null);
          setSightings([]);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  const hasActiveFilters = Boolean(
    search.trim() ||
      speciesFilter !== 'All' ||
      sourceFilter !== 'All' ||
      verificationFilter !== 'All' ||
      locationFilter.trim() ||
      dateFrom ||
      dateTo
  );

  const resetFilters = () => {
    setSearch('');
    setSpeciesFilter('All');
    setSourceFilter('All');
    setVerificationFilter('All');
    setLocationFilter('');
    setDateFrom('');
    setDateTo('');
  };

  const filteredHistory = useMemo(() => {
    if (!detail) return [];
    return filterDetectionHistoryBySource(detail.detectionHistory, historySourceFilter);
  }, [detail, historySourceFilter]);

  const historyCounts = useMemo(() => {
    const counts = { all: 0, image: 0, video: 0, cctv: 0 };
    if (!detail) return counts;
    counts.all = detail.detectionHistory.length;
    for (const item of detail.detectionHistory) {
      if (item.sourceType === 'image') counts.image += 1;
      else if (item.sourceType === 'video') counts.video += 1;
      else if (item.sourceType === 'cctv') counts.cctv += 1;
    }
    return counts;
  }, [detail]);

  const openMergeModal = async () => {
    if (!detail || !canMerge) return;
    setIsMergeOpen(true);
    setMergeError(null);
    setMergeReason('');
    setMergeTargetId('');
    setLoadingMergeCandidates(true);
    try {
      const res = await apiBridge.getAnimalIdentities({
        page: 1,
        pageSize: 100,
        species: detail.species,
      });
      const eligible = getEligibleMergeTargets(detail, res.items);
      setMergeCandidates(eligible);
      if (eligible.length > 0) {
        setMergeTargetId(eligible[0].id);
      }
    } catch (err) {
      const fallbackEligible = getEligibleMergeTargets(detail, animals);
      setMergeCandidates(fallbackEligible);
      if (fallbackEligible.length > 0) {
        setMergeTargetId(fallbackEligible[0].id);
      } else {
        setMergeError(
          err instanceof Error ? err.message : 'Unable to load eligible merge targets.'
        );
      }
    } finally {
      setLoadingMergeCandidates(false);
    }
  };

  const handleConfirmMerge = async () => {
    if (!detail) return;
    const targetAnimal = mergeCandidates.find((c) => c.id === mergeTargetId) || null;
    const validation = validateMergeSelection(detail, targetAnimal);
    if (!validation.valid) {
      setMergeError(validation.error);
      return;
    }

    setIsMerging(true);
    setMergeError(null);
    try {
      const result = await apiBridge.mergeAnimalIdentities({
        sourceAnimalId: detail.id,
        targetAnimalId: targetAnimal!.id,
        reason: mergeReason.trim() || undefined,
      });
      setIsMergeOpen(false);
      setNotice(
        `Merged ${result.sourceAnimalCode} into canonical profile ${result.targetAnimalCode}. All historical detections, embeddings, and sightings have been preserved.`
      );
      setSelectedId(result.targetAnimalId);
      await loadAnimals();
      await loadSelectedDetail(result.targetAnimalId);
      onDataChanged?.();
    } catch (err) {
      setMergeError(err instanceof Error ? err.message : 'Failed to merge animal identities.');
    } finally {
      setIsMerging(false);
    }
  };

  const handleConfirmSingleHistoryDelete = async () => {
    if (!detail || !singleHistoryDeleteTarget) return;
    const targetAnimalId = detail.id;
    setIsDeletingHistory(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiBridge.deleteAnimalHistoryItem(
        targetAnimalId,
        singleHistoryDeleteTarget.id,
        'Permanently deleted detection history record from animal profile'
      );
      setSingleHistoryDeleteTarget(null);
      setSelectedHistoryIds((prev) =>
        prev.filter((id) => id !== singleHistoryDeleteTarget.id)
      );
      setNotice(formatAnimalHistoryDeleteMessage(res));
      const identityRemoved = Boolean(res.identityRemoved || !res.preservedIdentity);
      const refreshedItems = await loadAnimals({
        removedAnimalId: identityRemoved ? targetAnimalId : null,
      });
      const stillInRegistry =
        !identityRemoved &&
        (refreshedItems ? refreshedItems.some((item) => item.id === targetAnimalId) : true);
      if (stillInRegistry) {
        await loadSelectedDetail(targetAnimalId);
      } else if (!refreshedItems || refreshedItems.length === 0) {
        setDetail(null);
        setSightings([]);
      }
      onDataChanged?.();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Failed to delete detection history record.'
      );
      setSingleHistoryDeleteTarget(null);
    } finally {
      setIsDeletingHistory(false);
    }
  };

  const handleConfirmClearHistory = async () => {
    if (!detail || !clearHistoryScope) return;
    const targetAnimalId = detail.id;
    setIsDeletingHistory(true);
    setError(null);
    setNotice(null);
    try {
      const visibleIds = filteredHistory.map((item) => item.id);
      const effectiveSelected = pruneHistorySelection(selectedHistoryIds, visibleIds);
      const res = await apiBridge.clearAnimalIdentityHistory(targetAnimalId, {
        historyItemIds: clearHistoryScope === 'selected' ? effectiveSelected : [],
        clearAll: clearHistoryScope === 'all',
        sourceType:
          clearHistoryScope === 'all' && historySourceFilter !== 'all'
            ? historySourceFilter
            : undefined,
        reason:
          clearHistoryScope === 'selected'
            ? 'Permanently cleared selected detection history records from animal profile'
            : 'Permanently cleared detection history from animal profile',
      });
      setClearHistoryScope(null);
      setSelectedHistoryIds([]);
      setNotice(formatAnimalHistoryClearMessage(res));
      const identityRemoved = Boolean(res.identityRemoved || !res.preservedIdentity);
      const refreshedItems = await loadAnimals({
        removedAnimalId: identityRemoved ? targetAnimalId : null,
      });
      const stillInRegistry =
        !identityRemoved &&
        (refreshedItems ? refreshedItems.some((item) => item.id === targetAnimalId) : true);
      if (stillInRegistry) {
        await loadSelectedDetail(targetAnimalId);
      } else if (!refreshedItems || refreshedItems.length === 0) {
        setDetail(null);
        setSightings([]);
      }
      onDataChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to clear detection history.');
      setClearHistoryScope(null);
    } finally {
      setIsDeletingHistory(false);
    }
  };

  const handleConfirmDeleteIdentity = async () => {
    if (!identityDeleteTarget) return;
    const target = resolveIdentityDeleteTarget(
      animals,
      identityDeleteTarget.id,
      identityDeleteTarget.animalCode
    );
    if (!target) {
      setIdentityDeleteTarget(null);
      setError(
        `Unable to verify target ${identityDeleteTarget.animalCode} in the current registry list. Refresh and retry.`
      );
      return;
    }
    setIsDeletingIdentity(true);
    setError(null);
    setDeleteConflictBanner(null);
    setNotice(null);
    try {
      const res = await apiBridge.deleteAnimalIdentity(target.id, {
        reason: `Permanently deleted animal identity ${target.animalCode} from Unified Animal Registry`,
        expectedAnimalCode: target.animalCode,
      });
      setIdentityDeleteTarget(null);
      setNotice(formatAnimalIdentityDeleteMessage(res, target.animalCode));
      const refreshedItems = await loadAnimals({ removedAnimalId: target.id });
      if (!refreshedItems || refreshedItems.length === 0) {
        setDetail(null);
        setSightings([]);
      }
      onDataChanged?.();
    } catch (err) {
      setIdentityDeleteTarget(null);
      const errMsg =
        err instanceof Error
          ? err.message
          : `Failed to permanently delete animal identity ${target.animalCode}.`;
      if (err instanceof ApiBridgeError && err.status === 409) {
        setDeleteConflictBanner(errMsg);
      } else {
        setError(errMsg);
      }
    } finally {
      setIsDeletingIdentity(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Unified Multi-Source Filter Bar */}
      <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-4 space-y-3">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5 flex-1">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search ID (TIG-001, ELE-001) or species..."
                aria-label="Search animal registry"
                className="w-full bg-slate-950 border border-slate-700 rounded-xl pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
              />
            </div>
            <select
              value={speciesFilter}
              onChange={(e) => setSpeciesFilter(e.target.value)}
              aria-label="Filter registry by species"
              className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            >
              <option value="All">All Species ({dynamicSpeciesOptions.length})</option>
              {dynamicSpeciesOptions.map((sp) => (
                <option key={sp} value={sp}>
                  {sp}
                </option>
              ))}
            </select>
            <select
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value)}
              aria-label="Filter registry by detection source"
              className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            >
              <option value="All">All Sources</option>
              <option value="image">Photo Detection</option>
              <option value="video">Uploaded Video</option>
              <option value="cctv">Live CCTV</option>
            </select>
            <select
              value={verificationFilter}
              onChange={(e) => setVerificationFilter(e.target.value)}
              aria-label="Filter registry by verification status"
              className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            >
              <option value="All">All Verification States</option>
              <option value="provisional">Provisional (Auto)</option>
              <option value="confirmed">Human Confirmed</option>
            </select>
          </div>
          <button
            type="button"
            onClick={() => void loadAnimals({ forceRefresh: true })}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-slate-950 hover:bg-slate-800 border border-slate-700 rounded-xl text-xs font-semibold text-slate-200 transition self-start md:self-auto"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh ({total})</span>
          </button>
        </div>

        {/* Secondary Filters: Location & Date Range */}
        <div className="flex flex-wrap items-center gap-2.5 pt-2 border-t border-slate-800/80">
          <div className="relative flex-1 min-w-[180px] max-w-xs">
            <MapPin className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={locationFilter}
              onChange={(e) => setLocationFilter(e.target.value)}
              placeholder="Filter by location or camera..."
              aria-label="Filter registry by location"
              className="w-full bg-slate-950 border border-slate-700 rounded-xl pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
            />
          </div>
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <Calendar className="w-3.5 h-3.5 text-slate-500" />
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              aria-label="Filter last seen from date"
              className="bg-slate-950 border border-slate-700 rounded-xl px-2.5 py-1 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            />
            <span>to</span>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              aria-label="Filter last seen to date"
              className="bg-slate-950 border border-slate-700 rounded-xl px-2.5 py-1 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            />
          </div>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={resetFilters}
              className="px-2.5 py-1 rounded-xl bg-slate-800 hover:bg-slate-700 text-[11px] font-semibold text-slate-200 transition"
            >
              Reset Filters
            </button>
          )}
        </div>
      </div>

      {notice && (
        <div
          role="status"
          className="bg-emerald-950/60 border border-emerald-800 rounded-xl p-3 text-xs text-emerald-200 flex items-center justify-between gap-2"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
            <span>{notice}</span>
          </div>
          <button
            type="button"
            onClick={() => setNotice(null)}
            aria-label="Dismiss status notice"
            className="text-emerald-300 hover:text-white"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {deleteConflictBanner && (
        <div
          role="alert"
          data-testid="animal-identity-delete-conflict-banner"
          className="bg-amber-950/60 border border-amber-700/80 rounded-xl p-3 text-xs text-amber-100 flex items-start justify-between gap-3"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
            <div className="space-y-1">
              <div className="font-bold text-amber-200">
                Deletion Blocked — Protected Operational or Audit Record (HTTP 409)
              </div>
              <p className="text-amber-100/90 leading-relaxed">{deleteConflictBanner}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setDeleteConflictBanner(null)}
            className="text-amber-300 hover:text-white shrink-0"
            aria-label="Dismiss protection notice"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="bg-red-950/60 border border-red-800 rounded-xl p-3 text-xs text-red-200 flex items-start justify-between gap-3"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="text-red-300 hover:text-white shrink-0"
            aria-label="Dismiss error"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
        <div className="xl:col-span-5 bg-slate-900/80 border border-slate-800 rounded-2xl p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-bold text-white flex items-center gap-2">
              <Fingerprint className="w-4 h-4 text-sky-400" />
              <span>Unified Animal Registry ({total})</span>
            </h2>
            <span className="text-[10px] font-mono text-slate-400">
              Image · Video · CCTV
            </span>
          </div>

          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
              <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
              <span>Loading individual profiles...</span>
            </div>
          ) : animals.length === 0 ? (
            <div
              data-testid="animal-registry-empty-state"
              className="py-10 text-center bg-slate-950/50 rounded-xl border border-slate-800 px-4 space-y-1.5"
            >
              <div className="text-xs font-semibold text-slate-200">
                {hasActiveFilters
                  ? 'No animal records match the active filters.'
                  : 'No animal records available'}
              </div>
              <p className="text-[11px] text-slate-400">
                {hasActiveFilters
                  ? 'Adjust or reset your search filters to view registered wildlife profiles.'
                  : 'Upload an animal photo, analyze a video, or start a live CCTV camera to register individual wildlife profiles.'}
              </p>
            </div>
          ) : (
            <div className="space-y-2 max-h-[680px] overflow-y-auto pr-1" data-testid="animal-registry-list">
              {animals.map((a) => {
                const active = selectedId === a.id;
                const eventCount = Math.max(a.totalDetectionEvents || 0, a.totalSightings || 0);
                const allowDelete = canDeleteAnimalIdentityCard(a, canMerge);
                return (
                  <div
                    key={a.id}
                    data-testid={`animal-registry-card-${a.id}`}
                    className={`relative rounded-xl border transition ${
                      active
                        ? 'bg-emerald-950/40 border-emerald-500/70'
                        : 'bg-slate-950/60 border-slate-800 hover:border-slate-700'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedId(a.id);
                        setError(null);
                        setDeleteConflictBanner(null);
                        setNotice(null);
                        setIdentityDeleteTarget(null);
                      }}
                      aria-label={`View profile for ${a.animalCode} (${a.species})`}
                      className="w-full text-left p-3 rounded-xl flex items-center gap-3 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/70"
                    >
                      {a.primaryCropUrl ? (
                        <AuthImage
                          src={a.primaryCropUrl}
                          alt={a.animalCode}
                          className="w-14 h-14 rounded-lg object-cover border border-slate-800 bg-slate-900 shrink-0"
                        />
                      ) : (
                        <div className="w-14 h-14 rounded-lg border border-slate-800 bg-slate-900 flex items-center justify-center shrink-0">
                          <ImageIcon className="w-5 h-5 text-slate-600" />
                        </div>
                      )}
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-black font-mono text-sky-300 truncate">
                            {a.animalCode}
                          </span>
                          <span
                            className={`text-[10px] px-1.5 py-0.5 rounded font-mono border shrink-0 ${
                              a.verificationStatus === 'confirmed'
                                ? 'bg-emerald-950 text-emerald-300 border-emerald-700'
                                : 'bg-amber-950 text-amber-300 border-amber-700'
                            }`}
                          >
                            {a.verificationStatus}
                          </span>
                        </div>
                        <div className="text-xs font-semibold text-white truncate">
                          {a.species}
                          {a.scientificName && (
                            <span className="ml-1.5 font-normal italic text-slate-400 text-[11px]">
                              ({a.scientificName})
                            </span>
                          )}
                        </div>
                        {(a.taxonomicRank || a.speciesFamily) && (
                          <div className="text-[10px] font-mono text-slate-400 truncate">
                            {a.taxonomicRank ? formatTaxonomicRankLabel(a.taxonomicRank) : 'Taxon'}
                            {a.speciesFamily ? ` · family ${a.speciesFamily}` : ''}
                          </div>
                        )}
                        {a.detectionSources.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1">
                            {a.detectionSources.map((src) => {
                              const meta = getDetectionSourceMeta(src);
                              return (
                                <span
                                  key={src}
                                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[9px] font-mono ${meta.badgeClasses}`}
                                >
                                  <span className={`w-1.5 h-1.5 rounded-full ${meta.dotClasses}`} />
                                  {meta.shortLabel}
                                </span>
                              );
                            })}
                          </div>
                        )}
                        <div
                          className={`flex items-center justify-between text-[10px] font-mono text-slate-400 gap-2 min-h-[28px] ${
                            allowDelete ? 'pr-9' : ''
                          }`}
                        >
                          <span className="truncate min-w-0">
                            {eventCount} events • {a.referenceImageCount} refs
                            {a.lastLocation ? ` • ${a.lastLocation}` : ''}
                          </span>
                          <span className="shrink-0 whitespace-nowrap">{formatDt(a.lastSeenAt)}</span>
                        </div>
                      </div>
                    </button>
                    {allowDelete && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          const resolved = resolveIdentityDeleteTarget(
                            animals,
                            a.id,
                            a.animalCode
                          );
                          if (!resolved) return;
                          setError(null);
                          setDeleteConflictBanner(null);
                          setNotice(null);
                          setIdentityDeleteTarget({ ...resolved });
                        }}
                        disabled={isDeletingIdentity}
                        title={`Permanently delete ${a.animalCode} (${a.species})`}
                        aria-label={`Permanently delete animal profile ${a.animalCode} (${a.species})`}
                        data-testid={`delete-animal-identity-${a.id}`}
                        data-animal-id={a.id}
                        data-animal-code={a.animalCode}
                        className="absolute bottom-2.5 right-2.5 z-10 inline-flex items-center justify-center w-7 h-7 rounded-lg border border-red-500/25 bg-red-500/10 text-red-400 hover:bg-red-500/20 hover:border-red-500/50 hover:text-red-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-500/60 transition disabled:opacity-40"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="xl:col-span-7 bg-slate-900/80 border border-slate-800 rounded-2xl p-5">
          {loadingDetail ? (
            <div className="py-16 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
              <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
              <span>Loading individual profile...</span>
            </div>
          ) : !detail ? (
            <div className="py-16 text-center text-xs text-slate-400">
              {animals.length === 0 && !loading
                ? 'No animal records available'
                : 'Select an animal identity from the registry to inspect its unified cross-source history, reference crops, sightings, and review logs.'}
            </div>
          ) : (
            <div className="space-y-5" data-testid="animal-identity-detail">
              <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4 border-b border-slate-800 pb-4">
                <div className="space-y-1.5 min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-lg font-black font-mono text-sky-300">
                      {detail.animalCode}
                    </span>
                    <span
                      className={`text-[11px] px-2 py-0.5 rounded font-mono border ${
                        detail.verificationStatus === 'confirmed'
                          ? 'bg-emerald-950 text-emerald-300 border-emerald-700'
                          : 'bg-amber-950 text-amber-300 border-amber-700'
                      }`}
                    >
                      {detail.verificationStatus === 'confirmed'
                        ? 'Human Confirmed'
                        : 'Provisional (Probabilistic Match)'}
                    </span>
                    {detail.status === 'merged' && (
                      <span className="text-[11px] px-2 py-0.5 rounded font-mono border bg-slate-800 text-slate-300 border-slate-600">
                        Merged
                      </span>
                    )}
                  </div>
                  <div className="text-sm font-bold text-white">
                    {detail.species}
                    {detail.scientificName ? (
                      <span className="text-xs font-normal italic text-slate-400 ml-2">
                        ({detail.scientificName})
                      </span>
                    ) : null}
                  </div>
                  {(detail.taxonomicRank || detail.taxonomicHierarchy || detail.speciesFamily) && (
                    <div className="text-[11px] font-mono text-slate-400 flex flex-wrap items-center gap-x-1.5">
                      {detail.taxonomicRank && <span>{formatTaxonomicRankLabel(detail.taxonomicRank)}</span>}
                      {detail.speciesFamily && (
                        <>
                          {detail.taxonomicRank && <span className="text-slate-600">·</span>}
                          <span>Re-ID clade: {detail.speciesFamily}</span>
                        </>
                      )}
                      {formatTaxonomicBreadcrumb(detail.taxonomicHierarchy, detail.taxonomicRank) && (
                        <>
                          <span className="text-slate-600">·</span>
                          <span className="text-slate-500">
                            {formatTaxonomicBreadcrumb(detail.taxonomicHierarchy, detail.taxonomicRank)}
                          </span>
                        </>
                      )}
                    </div>
                  )}
                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    {detail.detectionSources.map((src) => {
                      const meta = getDetectionSourceMeta(src);
                      return (
                        <span
                          key={src}
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[10px] font-mono ${meta.badgeClasses}`}
                        >
                          <span className={`w-1.5 h-1.5 rounded-full ${meta.dotClasses}`} />
                          {meta.label}
                        </span>
                      );
                    })}
                    <span className="text-[10px] font-mono text-slate-400">
                      {formatSourceBreakdown(detail.sourceCounts)}
                    </span>
                  </div>
                  {detail.mergedFromCodes.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[10px] font-mono text-slate-400">
                      <GitMerge className="w-3 h-3 text-sky-400" />
                      <span>Consolidated duplicates:</span>
                      {detail.mergedFromCodes.map((code) => (
                        <span
                          key={code}
                          className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-300"
                        >
                          {code}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                <div className="flex flex-col items-start sm:items-end gap-2 shrink-0">
                  <div className="text-left sm:text-right text-[11px] font-mono text-slate-400 space-y-0.5">
                    <div>First Seen: {formatDt(detail.firstSeenAt)}</div>
                    <div>Last Seen: {formatDt(detail.lastSeenAt)}</div>
                    {detail.lastLocation && (
                      <div className="text-slate-300">Last Location: {detail.lastLocation}</div>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {onOpenMovementMap && (
                      <button
                        type="button"
                        onClick={() => onOpenMovementMap(detail.id)}
                        data-testid="open-animal-movement-map-btn"
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-950/70 hover:bg-emerald-900/80 border border-emerald-700/80 text-xs font-semibold text-emerald-300 transition"
                      >
                        <MapPin className="w-3.5 h-3.5" />
                        <span>Movement Map</span>
                      </button>
                    )}
                    {canMerge && detail.status !== 'merged' && (
                      <button
                        type="button"
                        onClick={openMergeModal}
                        data-testid="open-merge-modal-btn"
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-950 hover:bg-sky-950/60 border border-slate-700 hover:border-sky-600 text-xs font-semibold text-sky-300 transition"
                      >
                        <GitMerge className="w-3.5 h-3.5" />
                        <span>Merge Duplicate</span>
                      </button>
                    )}
                  </div>
                </div>
              </div>

              {/* Metrics */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-mono text-slate-400 uppercase">Total Detections</div>
                  <div className="text-lg font-black text-white font-mono mt-0.5">
                    {Math.max(detail.totalDetectionEvents || 0, detail.detectionHistory.length)}
                  </div>
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-mono text-slate-400 uppercase">GIS Sightings</div>
                  <div className="text-lg font-black text-emerald-300 font-mono mt-0.5">
                    {detail.totalSightings}
                  </div>
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-mono text-slate-400 uppercase">Reference Crops</div>
                  <div className="text-lg font-black text-sky-300 font-mono mt-0.5">
                    {detail.referenceImageCount}
                  </div>
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                  <div className="text-[10px] font-mono text-slate-400 uppercase">Audit Reviews</div>
                  <div className="text-lg font-black text-amber-300 font-mono mt-0.5">
                    {detail.reviewLogs.length}
                  </div>
                </div>
              </div>

              {/* Unified Chronological Detection History (Image + Video + CCTV) */}
              <div className="space-y-2.5" data-testid="unified-detection-history">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400 font-mono flex items-center gap-1.5">
                    <History className="w-3.5 h-3.5 text-sky-400" />
                    <span>Unified Detection History ({filteredHistory.length})</span>
                  </h3>
                  <div className="flex flex-wrap items-center gap-1">
                    {(['all', 'image', 'video', 'cctv'] as const).map((src) => {
                      const active = historySourceFilter === src;
                      const label =
                        src === 'all'
                          ? `All (${historyCounts.all})`
                          : `${getDetectionSourceMeta(src).shortLabel} (${historyCounts[src]})`;
                      return (
                        <button
                          key={src}
                          type="button"
                          onClick={() => {
                            setHistorySourceFilter(src);
                            setSelectedHistoryIds([]);
                          }}
                          className={`px-2 py-0.5 rounded-lg text-[10px] font-mono border transition ${
                            active
                              ? 'bg-emerald-950/70 border-emerald-600 text-emerald-200 font-bold'
                              : 'bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {filteredHistory.length > 0 && (() => {
                  const visibleIds = filteredHistory.map((h) => h.id);
                  const activeSelection = pruneHistorySelection(selectedHistoryIds, visibleIds);
                  const allVisibleSelected =
                    visibleIds.length > 0 && activeSelection.length === visibleIds.length;
                  return (
                    <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-950/70 border border-slate-800 rounded-xl px-3 py-2 text-[11px]">
                      <label className="inline-flex items-center gap-2 text-slate-300 cursor-pointer select-none">
                        <input
                          type="checkbox"
                          checked={allVisibleSelected}
                          onChange={() =>
                            setSelectedHistoryIds((prev) =>
                              toggleSelectAllHistory(prev, visibleIds)
                            )
                          }
                          aria-label="Select all visible detection history records"
                          data-testid="select-all-history-checkbox"
                          className="rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-emerald-500"
                        />
                        <span>
                          {activeSelection.length > 0
                            ? `${activeSelection.length} of ${visibleIds.length} selected`
                            : 'Select records to remove'}
                        </span>
                      </label>
                      <div className="flex items-center gap-2">
                        {activeSelection.length > 0 && (
                          <button
                            type="button"
                            onClick={() => setClearHistoryScope('selected')}
                            disabled={isDeletingHistory}
                            data-testid="clear-selected-history-btn"
                            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-red-950/70 hover:bg-red-900/70 border border-red-800/70 text-red-200 font-semibold transition disabled:opacity-50"
                          >
                            <Trash2 className="w-3 h-3" />
                            <span>Clear Selected ({activeSelection.length})</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setClearHistoryScope('all')}
                          disabled={isDeletingHistory}
                          data-testid="clear-all-animal-history-btn"
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-red-950/70 border border-slate-700 hover:border-red-800/70 text-slate-300 hover:text-red-200 font-semibold transition disabled:opacity-50"
                        >
                          <Trash2 className="w-3 h-3" />
                          <span>Clear History</span>
                        </button>
                      </div>
                    </div>
                  );
                })()}

                {filteredHistory.length === 0 ? (
                  <div className="text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-xl p-3">
                    No observations recorded for this source filter yet.
                  </div>
                ) : (
                  <div className="space-y-2 max-h-[340px] overflow-y-auto pr-1">
                    {filteredHistory.map((item) => {
                      const meta = getDetectionSourceMeta(item.sourceType);
                      const thumbUrl = item.cropImageUrl || item.thumbnailUrl;
                      const isChecked = selectedHistoryIds.includes(item.id);
                      return (
                        <div
                          key={item.id}
                          className={`bg-slate-950 border rounded-xl p-3 flex items-start gap-3 text-xs transition ${
                            isChecked ? 'border-red-700/70 bg-red-950/10' : 'border-slate-800'
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={isChecked}
                            onChange={() =>
                              setSelectedHistoryIds((prev) =>
                                toggleHistorySelection(prev, item.id)
                              )
                            }
                            aria-label={`Select ${meta.shortLabel} observation from ${formatDt(item.observedAt)}`}
                            data-testid={`select-history-item-${item.id}`}
                            className="mt-1 rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-emerald-500 shrink-0"
                          />
                          {thumbUrl ? (
                            <AuthImage
                              src={thumbUrl}
                              alt={`${detail.animalCode} ${meta.shortLabel} observation`}
                              className="w-14 h-12 rounded-lg object-cover border border-slate-800 bg-slate-900 shrink-0"
                            />
                          ) : (
                            <div className="w-14 h-12 rounded-lg border border-slate-800 bg-slate-900 flex items-center justify-center shrink-0">
                              <ImageIcon className="w-4 h-4 text-slate-600" />
                            </div>
                          )}

                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span
                                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-mono ${meta.badgeClasses}`}
                                >
                                  <span className={`w-1.5 h-1.5 rounded-full ${meta.dotClasses}`} />
                                  {meta.label}
                                </span>
                                {item.trackId != null && (
                                  <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-[10px] font-mono text-slate-300">
                                    Track #{item.trackId}
                                  </span>
                                )}
                                {item.videoTimestampSeconds != null && (
                                  <span className="text-[10px] font-mono text-violet-300">
                                    @ {formatVideoTimestamp(item.videoTimestampSeconds)}
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-2">
                                <span className="text-[10px] font-mono text-slate-400 flex items-center gap-1">
                                  <Clock className="w-3 h-3" />
                                  {formatDt(item.observedAt)}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => setSingleHistoryDeleteTarget(item)}
                                  disabled={isDeletingHistory}
                                  title="Delete this detection history record"
                                  aria-label={`Delete detection history record ${item.id}`}
                                  data-testid={`delete-history-item-${item.id}`}
                                  className="p-1 rounded-lg bg-slate-900 hover:bg-red-950 border border-slate-800 hover:border-red-700 text-slate-400 hover:text-red-300 transition disabled:opacity-40"
                                >
                                  <Trash2 className="w-3 h-3" />
                                </button>
                              </div>
                            </div>

                            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-300">
                              {item.cameraName && <span>Camera: {item.cameraName}</span>}
                              {item.videoFilename && (
                                <span className="truncate max-w-[240px]" title={item.videoFilename}>
                                  Video: {item.videoFilename}
                                </span>
                              )}
                              {item.locationName && (
                                <span className="inline-flex items-center gap-1 text-slate-400">
                                  <MapPin className="w-3 h-3 text-emerald-400" />
                                  {item.locationName}
                                </span>
                              )}
                            </div>

                            <div className="flex flex-wrap items-center gap-3 text-[10px] font-mono text-slate-400">
                              {item.confidence != null && (
                                <span>
                                  Species Conf:{' '}
                                  <strong className="text-emerald-300">
                                    {Math.round(item.confidence * 100)}%
                                  </strong>
                                </span>
                              )}
                              {item.reidDecision && (
                                <span>
                                  Re-ID: <strong className="text-sky-300">{item.reidDecision}</strong>
                                </span>
                              )}
                              {item.similarityScore != null && (
                                <span>
                                  Sim:{' '}
                                  <strong className="text-sky-300">
                                    {(item.similarityScore * 100).toFixed(1)}%
                                  </strong>
                                </span>
                              )}
                              {item.latitude != null && item.longitude != null && (
                                <span>
                                  GPS ({item.latitude.toFixed(4)}, {item.longitude.toFixed(4)})
                                </span>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Crop Gallery */}
              <div className="space-y-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400 font-mono">
                  Reference Crop Gallery ({detail.images.length})
                </h3>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                  {detail.images.map((img) => {
                    const srcMeta = getDetectionSourceMeta(img.sourceType);
                    return (
                      <div
                        key={img.id}
                        className="bg-slate-950 border border-slate-800 rounded-xl p-2 space-y-1.5"
                      >
                        <AuthImage
                          src={img.cropImageUrl}
                          alt={`${detail.animalCode} crop ${img.detectionItemIndex}`}
                          className="w-full h-28 object-cover rounded-lg border border-slate-800"
                        />
                        <div className="text-[10px] font-mono text-slate-300 flex items-center justify-between gap-1">
                          <span className={`px-1.5 py-0.5 rounded border text-[9px] ${srcMeta.badgeClasses}`}>
                            {srcMeta.shortLabel}
                          </span>
                          <span className={img.isReference ? 'text-emerald-400' : 'text-slate-500'}>
                            {img.isReference ? 'Ref Vec' : 'Non-Ref'}
                          </span>
                        </div>
                        <div className="text-[10px] text-slate-400 font-mono truncate">
                          {img.cropWidth}×{img.cropHeight}px • Blur {img.blurScore.toFixed(1)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Linked Sightings Timeline */}
              <div className="space-y-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400 font-mono flex items-center gap-1.5">
                  <MapPin className="w-3.5 h-3.5 text-emerald-400" />
                  <span>Linked Geospatial Sightings ({sightings.length})</span>
                </h3>
                {sightings.length === 0 ? (
                  <div className="text-xs text-slate-400 bg-slate-950/60 border border-slate-800 rounded-xl p-3">
                    No geospatial Sightings linked yet (detections uploaded without Camera/Village/GPS do not fabricate map sightings).
                  </div>
                ) : (
                  <div className="space-y-2">
                    {sightings.map((s) => (
                      <div
                        key={s.id}
                        className="bg-slate-950 border border-slate-800 rounded-xl p-3 text-xs flex flex-wrap justify-between gap-2"
                      >
                        <div>
                          <div className="font-bold text-white">
                            {s.sightingCode} — {s.locationName}
                          </div>
                          <div className="text-[11px] text-slate-400 mt-0.5">
                            {s.forestRange} • GPS ({s.latitude.toFixed(4)}, {s.longitude.toFixed(4)})
                          </div>
                        </div>
                        <div className="text-[11px] font-mono text-slate-400 flex items-center gap-1">
                          <Clock className="w-3 h-3" />
                          <span>{formatDt(s.timestamp)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Human Review Audit History */}
              {detail.reviewLogs.length > 0 && (
                <div className="space-y-2">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400 font-mono flex items-center gap-1.5">
                    <ShieldCheck className="w-3.5 h-3.5 text-sky-400" />
                    <span>Identity Verification Audit Log ({detail.reviewLogs.length})</span>
                  </h3>
                  <div className="space-y-1.5">
                    {detail.reviewLogs.map((log) => (
                      <div
                        key={log.id}
                        className="bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-[11px] flex flex-wrap justify-between gap-2"
                      >
                        <div className="flex items-center gap-2">
                          {log.action === 'merge' ? (
                            <GitMerge className="w-3.5 h-3.5 text-sky-400 shrink-0" />
                          ) : (
                            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                          )}
                          <span className="font-mono font-bold text-white uppercase">{log.action}</span>
                          <span className="text-slate-300">by {log.reviewedBy}</span>
                          {log.reason && <span className="text-slate-400">— {log.reason}</span>}
                        </div>
                        <span className="font-mono text-slate-500">{formatDt(log.reviewedAt)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Authorized Merge Duplicate Identity Modal */}
      {isMergeOpen && detail && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="merge-identity-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 backdrop-blur-sm p-4"
        >
          <div className="w-full max-w-lg bg-slate-900 border border-slate-700 rounded-2xl p-5 space-y-4 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <div className="w-9 h-9 rounded-xl bg-sky-950/80 border border-sky-700/70 flex items-center justify-center text-sky-400 shrink-0">
                  <GitMerge className="w-4 h-4" />
                </div>
                <div>
                  <h3 id="merge-identity-title" className="text-sm font-bold text-white">
                    Merge Duplicate Profile {detail.animalCode}
                  </h3>
                  <p className="text-xs text-slate-400 mt-1">
                    Reassigns all image, uploaded video, live CCTV detections, reference embeddings, and sightings from{' '}
                    <strong className="text-sky-300">{detail.animalCode}</strong> into a canonical same-species profile. No historical detections are deleted.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setIsMergeOpen(false)}
                aria-label="Close merge dialog"
                className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {mergeError && (
              <div role="alert" className="bg-red-950/60 border border-red-800 rounded-xl p-2.5 text-xs text-red-200 flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
                <span>{mergeError}</span>
              </div>
            )}

            <div className="space-y-3">
              <div>
                <label
                  htmlFor="merge-target-select"
                  className="block text-[11px] font-mono text-slate-400 mb-1"
                >
                  Target Canonical Animal ID ({detail.species})
                </label>
                {loadingMergeCandidates ? (
                  <div className="text-xs text-slate-400 py-2 flex items-center gap-2">
                    <Loader2 className="w-3.5 h-3.5 animate-spin text-emerald-400" />
                    <span>Loading eligible same-species profiles...</span>
                  </div>
                ) : mergeCandidates.length === 0 ? (
                  <div className="text-xs text-amber-200 bg-amber-950/50 border border-amber-800/70 rounded-xl p-2.5">
                    No other active {detail.species} profiles are available to merge into.
                  </div>
                ) : (
                  <select
                    id="merge-target-select"
                    value={mergeTargetId}
                    onChange={(e) => setMergeTargetId(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-sky-500"
                  >
                    {mergeCandidates.map((cand) => (
                      <option key={cand.id} value={cand.id}>
                        {cand.animalCode} — {cand.species} ({Math.max(cand.totalDetectionEvents, cand.totalSightings)} events, {cand.verificationStatus})
                      </option>
                    ))}
                  </select>
                )}
              </div>

              <div>
                <label
                  htmlFor="merge-reason-input"
                  className="block text-[11px] font-mono text-slate-400 mb-1"
                >
                  Audit Reason (Recommended)
                </label>
                <input
                  id="merge-reason-input"
                  type="text"
                  value={mergeReason}
                  onChange={(e) => setMergeReason(e.target.value)}
                  placeholder="e.g., Confirmed same left-flank stripe pattern across CCTV and trail video"
                  className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-sky-500"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-800">
              <button
                type="button"
                disabled={isMerging}
                onClick={() => setIsMergeOpen(false)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isMerging || loadingMergeCandidates || mergeCandidates.length === 0 || !mergeTargetId}
                onClick={handleConfirmMerge}
                data-testid="confirm-merge-btn"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-xs font-bold text-white transition"
              >
                {isMerging && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Confirm Merge</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Single Detection History Delete Confirmation Modal */}
      {singleHistoryDeleteTarget && detail && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-history-item-modal-title"
          data-testid="delete-history-item-modal"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <div className="w-9 h-9 rounded-xl bg-red-950 border border-red-800 flex items-center justify-center text-red-400 shrink-0">
                  <Trash2 className="w-4 h-4" />
                </div>
                <div>
                  <h3 id="delete-history-item-modal-title" className="text-sm font-black text-white">
                    Delete Detection History Record?
                  </h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Permanently removes this {getDetectionSourceMeta(singleHistoryDeleteTarget.sourceType).label.toLowerCase()} record from{' '}
                    <strong className="text-slate-200">{detail.animalCode}</strong> and cleans any unused crop file.
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={isDeletingHistory}
                onClick={() => setSingleHistoryDeleteTarget(null)}
                aria-label="Close history delete dialog"
                className="text-slate-400 hover:text-white p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="bg-emerald-950/30 border border-emerald-800/50 rounded-xl p-3 text-xs text-emerald-200/90 leading-relaxed">
              Confirmed identities, linked sightings, alerts, CCTV events, compliance audit logs, and shared media assets remain preserved. If{' '}
              <strong className="font-mono text-emerald-100">{detail.animalCode}</strong> is an unreferenced provisional profile with no remaining detections, its empty card is removed from the registry.
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={isDeletingHistory}
                onClick={() => setSingleHistoryDeleteTarget(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeletingHistory}
                onClick={handleConfirmSingleHistoryDelete}
                data-testid="confirm-delete-history-item-btn"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-xs font-bold text-white"
              >
                {isDeletingHistory && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Delete Permanently</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Clear Selected / All Detection History Confirmation Modal */}
      {clearHistoryScope && detail && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="clear-animal-history-modal-title"
          data-testid="clear-animal-history-modal"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <div className="w-9 h-9 rounded-xl bg-red-950 border border-red-800 flex items-center justify-center text-red-400 shrink-0">
                  <AlertTriangle className="w-4 h-4" />
                </div>
                <div>
                  <h3 id="clear-animal-history-modal-title" className="text-sm font-black text-white">
                    {clearHistoryScope === 'selected'
                      ? 'Clear Selected Detection History?'
                      : `Clear Detection History for ${detail.animalCode}?`}
                  </h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    {clearHistoryScope === 'selected'
                      ? `Permanently deletes ${pruneHistorySelection(
                          selectedHistoryIds,
                          filteredHistory.map((h) => h.id)
                        ).length} selected detection history record(s) and unused crop files.`
                      : `Permanently deletes ${filteredHistory.length} ${
                          historySourceFilter === 'all'
                            ? ''
                            : `${getDetectionSourceMeta(historySourceFilter).shortLabel} `
                        }detection history record(s) and unused crop files.`}
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={isDeletingHistory}
                onClick={() => setClearHistoryScope(null)}
                aria-label="Close clear history dialog"
                className="text-slate-400 hover:text-white p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="bg-emerald-950/30 border border-emerald-800/50 rounded-xl p-3 text-xs text-emerald-200/90 leading-relaxed">
              Confirmed identities, unrelated animals, sightings, alerts, CCTV events, compliance audit logs, and shared media files remain intact. If{' '}
              <strong className="font-mono text-emerald-100">{detail.animalCode}</strong> is a provisional profile left with zero valid detections and no remaining references, its empty card is removed from the registry.
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={isDeletingHistory}
                onClick={() => setClearHistoryScope(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeletingHistory}
                onClick={handleConfirmClearHistory}
                data-testid="confirm-clear-animal-history-btn"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-xs font-bold text-white"
              >
                {isDeletingHistory && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>
                  {clearHistoryScope === 'selected' ? 'Delete Selected' : 'Clear History'}
                </span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Permanent Animal Identity Delete Confirmation Modal */}
      {identityDeleteTarget && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-animal-identity-modal-title"
          data-testid="delete-animal-identity-modal"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <div className="w-9 h-9 rounded-xl bg-red-950 border border-red-800 flex items-center justify-center text-red-400 shrink-0">
                  <Trash2 className="w-4 h-4" />
                </div>
                <div>
                  <h3
                    id="delete-animal-identity-modal-title"
                    className="text-sm font-black text-white"
                  >
                    Permanently Delete Animal Identity?
                  </h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Target:{' '}
                    <strong className="font-mono text-sky-300">
                      {identityDeleteTarget.animalCode}
                    </strong>{' '}
                    — <strong className="text-slate-200">{identityDeleteTarget.species}</strong> (
                    {identityDeleteTarget.verificationStatus} ·{' '}
                    {Math.max(
                      identityDeleteTarget.totalDetectionEvents || 0,
                      identityDeleteTarget.totalSightings || 0
                    )}{' '}
                    events · {identityDeleteTarget.referenceImageCount} refs)
                  </p>
                  <p className="text-[10px] font-mono text-slate-500 mt-0.5 break-all">
                    Record UUID: {identityDeleteTarget.id}
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={isDeletingIdentity}
                onClick={() => setIdentityDeleteTarget(null)}
                aria-label="Close animal identity delete dialog"
                className="text-slate-400 hover:text-white p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {identityDeleteTarget.verificationStatus === 'confirmed' && (
              <div className="bg-amber-950/50 border border-amber-800/70 rounded-xl p-3 text-xs text-amber-200 leading-relaxed flex items-start gap-2">
                <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                <span>
                  This profile is <strong className="text-amber-100">Human Confirmed</strong>.
                  Deletion will be blocked by the server if valid operational, detection, or audit
                  references exist.
                </span>
              </div>
            )}

            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3 text-xs text-slate-300 leading-relaxed space-y-1.5">
              <p>
                Permanently removes <strong className="font-mono text-white">{identityDeleteTarget.animalCode}</strong>,
                its exclusive Re-ID embeddings and matches, exclusively owned unlinked image
                detections, and unused crops/thumbnails from database and storage.
              </p>
              <p className="text-emerald-300/90">
                Protected operational records (GIS sightings, conflict alerts, live CCTV/IoT events,
                confirmed profiles with active evidence, shared media, video files, and audit review
                logs) are never deleted. If protected dependencies exist, deletion is safely blocked.
              </p>
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={isDeletingIdentity}
                onClick={() => setIdentityDeleteTarget(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeletingIdentity}
                onClick={handleConfirmDeleteIdentity}
                data-testid="confirm-delete-animal-identity-btn"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-xs font-bold text-white"
              >
                {isDeletingIdentity && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Delete Permanently</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

