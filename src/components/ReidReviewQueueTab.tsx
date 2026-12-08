import React, { useCallback, useEffect, useState } from 'react';
import { AnimalIdentitySummary, ReidMatchRecord } from '../types';
import { apiBridge } from '../services/apiBridge';
import { classifyApiError } from '../utils/requestCoordinator';
import { formatReidDecisionBadge } from '../utils/animalIntelligence';
import { getDetectionSourceMeta } from '../utils/unifiedIdentityHelpers';
import { AuthenticatedUserProfile, canReviewReid } from '../utils/authStorage';
import {
  canDeleteReidMatchCard,
  formatReidMatchDeleteMessage,
  resolveNextSelectedAnimalId,
} from '../utils/mediaDeletionHelpers';
import { AuthImage } from './AuthImage';
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Image as ImageIcon,
  Loader2,
  MapPin,
  RefreshCw,
  ShieldAlert,
  Trash2,
  UserCheck,
  X,
} from 'lucide-react';

interface ReidReviewQueueTabProps {
  currentUser: AuthenticatedUserProfile | null;
  onReviewCompleted?: () => void;
  onOpenAnimalProfile?: (animalId: string) => void;
}

export const ReidReviewQueueTab: React.FC<ReidReviewQueueTabProps> = ({
  currentUser,
  onReviewCompleted,
  onOpenAnimalProfile,
}) => {
  const [matches, setMatches] = useState<ReidMatchRecord[]>([]);
  const [identities, setIdentities] = useState<AnimalIdentitySummary[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [needsReviewOnly, setNeedsReviewOnly] = useState<boolean>(false);
  const [decisionFilter, setDecisionFilter] = useState<string>('All');
  const [sourceFilter, setSourceFilter] = useState<string>('All');
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(null);

  const canReview = canReviewReid(currentUser);
  const [reason, setReason] = useState<string>('');
  const [targetIdentityId, setTargetIdentityId] = useState<string>('');
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [deleteTarget, setDeleteTarget] = useState<ReidMatchRecord | null>(null);
  const [isDeletingMatch, setIsDeletingMatch] = useState<boolean>(false);

  const loadIdentities = useCallback(async (forceRefresh = false) => {
    try {
      const fetchIds = () => apiBridge.getAnimalIdentities({ page: 1, pageSize: 100 });
      const idRes = forceRefresh ? await apiBridge.withManualRefresh(fetchIds) : await fetchIds();
      setIdentities(idRes.items);
    } catch {
      // Keep existing identity dropdown options on transient error
    }
  }, []);

  const loadData = useCallback(
    async (options?: {
      removedMatchId?: string | null;
      forceRefresh?: boolean;
      reloadIdentities?: boolean;
    }) => {
      setLoading(true);
      setError(null);
      try {
        const fetchMatches = () =>
          apiBridge.getReidMatches({
            page: 1,
            pageSize: 50,
            decision: decisionFilter,
            sourceType: sourceFilter,
            needsReviewOnly,
          });
        const matchRes = options?.forceRefresh
          ? await apiBridge.withManualRefresh(fetchMatches)
          : await fetchMatches();
        setMatches(matchRes.items);
        setTotal(matchRes.total);
        setSelectedMatchId((prev) =>
          resolveNextSelectedAnimalId(prev, matchRes.items, options?.removedMatchId)
        );
        if (options?.reloadIdentities || options?.forceRefresh) {
          await loadIdentities(Boolean(options?.forceRefresh));
        }
      } catch (err) {
        setError(classifyApiError(err).userMessage);
      } finally {
        setLoading(false);
      }
    },
    [decisionFilter, sourceFilter, needsReviewOnly, loadIdentities]
  );

  useEffect(() => {
    void loadIdentities();
  }, [loadIdentities]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const activeMatch = matches.find((m) => m.id === selectedMatchId) || null;

  useEffect(() => {
    if (activeMatch) {
      setTargetIdentityId(
        activeMatch.matchedAnimalId ||
          activeMatch.suggestedAnimalId ||
          activeMatch.topCandidates[0]?.animalIdentityId ||
          ''
      );
    }
  }, [activeMatch]);

  const handleAction = async (
    action: 'confirm' | 'reject' | 'mark_needs_review' | 'reassign',
    createNewIdentity = false
  ) => {
    if (!activeMatch) return;
    if (!canReview) {
      setError('Reviewer or Admin role is required to submit Re-ID verification decisions.');
      return;
    }
    if (action === 'reassign' && !targetIdentityId) {
      setError('Select a Target Individual Identity for reassignment.');
      return;
    }

    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await apiBridge.reviewReidMatch(activeMatch.id, {
        action,
        reason: reason.trim() || undefined,
        targetAnimalIdentityId:
          action === 'confirm' || action === 'reassign'
            ? targetIdentityId || undefined
            : undefined,
        createNewIdentity,
      });
      setNotice(
        `Match ${updated.id.slice(0, 8)} updated (${updated.reviewStatus})${
          updated.matchedAnimalCode ? ` -> ${updated.matchedAnimalCode}` : ''
        }.`
      );
      setReason('');
      await loadData({ reloadIdentities: true });
      onReviewCompleted?.();
    } catch (err) {
      setError(classifyApiError(err).userMessage);
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmDeleteMatch = async () => {
    if (!deleteTarget) return;
    const target = deleteTarget;
    const label = target.matchedAnimalCode
      ? `${target.species} (${target.matchedAnimalCode})`
      : target.suggestedAnimalCode
      ? `${target.species} (${target.suggestedAnimalCode})`
      : target.species;
    setIsDeletingMatch(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiBridge.deleteReidMatch(
        target.id,
        'Permanently deleted detection review record'
      );
      setDeleteTarget(null);
      setNotice(formatReidMatchDeleteMessage(res, label));
      await loadData({ removedMatchId: target.id, reloadIdentities: true });
      onReviewCompleted?.();
    } catch (err) {
      setError(classifyApiError(err).userMessage);
      setDeleteTarget(null);
    } finally {
      setIsDeletingMatch(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <label className="inline-flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
            <input
              type="checkbox"
              checked={needsReviewOnly}
              onChange={(e) => setNeedsReviewOnly(e.target.checked)}
              className="rounded border-slate-700 bg-slate-950 text-emerald-500"
            />
            <span>Pending Human Review Only</span>
          </label>
          <select
            value={sourceFilter}
            onChange={(e) => setSourceFilter(e.target.value)}
            aria-label="Filter Re-ID matches by source"
            className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
          >
            <option value="All">All Sources</option>
            <option value="image">Photo Detection</option>
            <option value="video">Uploaded Video</option>
            <option value="cctv">Live CCTV</option>
          </select>
          <select
            value={decisionFilter}
            onChange={(e) => setDecisionFilter(e.target.value)}
            aria-label="Filter Re-ID matches by decision"
            className="bg-slate-950 border border-slate-700 rounded-xl px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
          >
            <option value="All">All Decisions</option>
            <option value="needs_review">Needs Review</option>
            <option value="matched_existing">Matched Existing</option>
            <option value="new_individual">New Individual</option>
            <option value="rejected">Rejected</option>
            <option value="reassigned">Reassigned</option>
          </select>
        </div>

        <button
          type="button"
          onClick={() => void loadData({ forceRefresh: true, reloadIdentities: true })}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-slate-950 hover:bg-slate-800 border border-slate-700 rounded-xl text-xs font-semibold text-slate-200 transition"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh Queue ({total})</span>
        </button>
      </div>

      {error && (
        <div role="alert" className="bg-red-950/60 border border-red-800 rounded-xl p-3 text-xs text-red-200 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {notice && (
        <div role="status" className="bg-emerald-950/60 border border-emerald-800 rounded-xl p-3 text-xs text-emerald-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
        <div className="xl:col-span-5 bg-slate-900/80 border border-slate-800 rounded-2xl p-4 space-y-3">
          <h2 className="text-sm font-bold text-white flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-400" />
            <span>Re-ID Match Queue ({total})</span>
          </h2>

          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
              <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
              <span>Loading Re-ID matches...</span>
            </div>
          ) : matches.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400 bg-slate-950/50 border border-slate-800 rounded-xl px-4">
              No Re-ID match records match the current filter.
            </div>
          ) : (
            <div className="space-y-2 max-h-[600px] overflow-y-auto pr-1" data-testid="reid-match-list">
              {matches.map((m) => {
                const badge = formatReidDecisionBadge({
                  decision: m.decision,
                  reviewStatus: m.reviewStatus,
                  animalCode: m.matchedAnimalCode || m.suggestedAnimalCode,
                  similarityScore: m.similarityScore,
                });
                const isSelected = m.id === selectedMatchId;
                const srcMeta = getDetectionSourceMeta(m.sourceType);
                const canRemove = canDeleteReidMatchCard(m, canReview);
                const recordLabel = `${m.species}${
                  m.matchedAnimalCode || m.suggestedAnimalCode
                    ? ` (${m.matchedAnimalCode || m.suggestedAnimalCode})`
                    : ''
                }`;
                return (
                  <div
                    key={m.id}
                    data-testid={`reid-match-card-${m.id}`}
                    className={`relative w-full rounded-xl border transition ${
                      isSelected
                        ? 'bg-emerald-950/40 border-emerald-500/70'
                        : 'bg-slate-950/60 border-slate-800 hover:border-slate-700'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedMatchId(m.id)}
                      aria-label={`Review match ${m.species} ${m.matchedAnimalCode || m.suggestedAnimalCode || m.id.slice(0, 6)}`}
                      className="w-full text-left p-3 rounded-xl flex items-start gap-3 focus:outline-none focus:ring-1 focus:ring-emerald-500"
                    >
                      <AuthImage
                        src={m.cropImageUrl}
                        alt={`${m.species} crop`}
                        className="w-14 h-14 rounded-lg object-cover border border-slate-800 shrink-0"
                      />
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-bold text-white truncate">{m.species}</span>
                          <span
                            className={`px-1.5 py-0.5 rounded border text-[9px] font-mono shrink-0 ${srcMeta.badgeClasses}`}
                          >
                            {srcMeta.shortLabel}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 text-[10px] font-mono">
                          <span className="text-emerald-300 truncate">{badge.label}</span>
                          {badge.similarityText ? (
                            <span className="text-sky-300 shrink-0">{badge.similarityText}</span>
                          ) : (
                            <span className="text-slate-400 shrink-0">{m.reviewStatus}</span>
                          )}
                        </div>
                        <div className="min-h-[22px] flex items-center pr-9 text-[10px] text-slate-400 font-mono truncate">
                          {m.trackId != null || m.locationName ? (
                            <span className="truncate">
                              {m.trackId != null ? `Track #${m.trackId}` : ''}
                              {m.trackId != null && m.locationName ? ' • ' : ''}
                              {m.locationName || ''}
                            </span>
                          ) : (
                            <span className="text-slate-500 truncate">
                              ID {m.id.slice(0, 8)}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>

                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        setError(null);
                        setDeleteTarget(m);
                      }}
                      disabled={!canRemove || isDeletingMatch || submitting}
                      aria-label={`Delete ${recordLabel}`}
                      title={
                        canRemove
                          ? `Permanently delete ${recordLabel}`
                          : 'Only the uploader, a reviewer, or an administrator can delete this record'
                      }
                      data-testid={`delete-reid-match-${m.id}`}
                      className="absolute bottom-2 right-2 p-1.5 rounded-lg text-red-400/80 hover:text-red-200 bg-red-950/25 hover:bg-red-950/80 border border-red-900/40 hover:border-red-700/80 disabled:opacity-30 disabled:pointer-events-none transition"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="xl:col-span-7 bg-slate-900/80 border border-slate-800 rounded-2xl p-5">
          {!activeMatch ? (
            <div className="py-16 text-center text-xs text-slate-400">
              Select a Re-ID match record to compare crops and verify or reassign individual identity.
            </div>
          ) : (
            <div className="space-y-5" data-testid="reid-review-workbench">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono text-slate-400">
                    <span>MATCH RECORD • {activeMatch.id.slice(0, 8)} • {activeMatch.modelVersion}</span>
                    {(() => {
                      const activeSrcMeta = getDetectionSourceMeta(activeMatch.sourceType);
                      return (
                        <span className={`px-1.5 py-0.5 rounded border text-[10px] ${activeSrcMeta.badgeClasses}`}>
                          {activeSrcMeta.label}
                        </span>
                      );
                    })()}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-bold text-white">{activeMatch.species}</h3>
                    {activeMatch.trackId != null && (
                      <span className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-700 text-[10px] font-mono text-slate-300">
                        Track #{activeMatch.trackId}
                      </span>
                    )}
                    {activeMatch.locationName && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                        <MapPin className="w-3 h-3 text-emerald-400" />
                        {activeMatch.locationName}
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {(activeMatch.matchedAnimalId || activeMatch.suggestedAnimalId) && onOpenAnimalProfile && (
                    <button
                      type="button"
                      onClick={() =>
                        onOpenAnimalProfile(
                          (activeMatch.matchedAnimalId || activeMatch.suggestedAnimalId)!
                        )
                      }
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-sky-950/70 hover:bg-sky-900 border border-sky-700/70 text-xs font-semibold text-sky-200 transition"
                    >
                      <ExternalLink className="w-3 h-3" />
                      <span>
                        {activeMatch.matchedAnimalCode || activeMatch.suggestedAnimalCode || 'Profile'}
                      </span>
                    </button>
                  )}
                  <span className="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-700 text-xs font-mono text-amber-300">
                    {activeMatch.reviewStatus}
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-3 space-y-2">
                  <div className="text-[11px] font-mono text-slate-400 uppercase">Query Crop</div>
                  <AuthImage
                    src={activeMatch.cropImageUrl}
                    alt="Query animal crop"
                    className="w-full h-44 object-contain bg-slate-900 rounded-lg"
                  />
                </div>
                <div className="bg-slate-950 border border-slate-800 rounded-xl p-3 space-y-2">
                  <div className="text-[11px] font-mono text-slate-400 uppercase">Source Frame</div>
                  {activeMatch.sourceImageUrl ? (
                    <AuthImage
                      src={activeMatch.sourceImageUrl}
                      alt="Source frame"
                      className="w-full h-44 object-contain bg-slate-900 rounded-lg"
                    />
                  ) : (
                    <div className="w-full h-44 bg-slate-900 rounded-lg border border-slate-800 flex flex-col items-center justify-center text-center px-4 gap-2 text-xs text-slate-500">
                      <ImageIcon className="w-6 h-6 text-slate-600" />
                      <span>
                        Source frame preview not stored separately for this{' '}
                        {getDetectionSourceMeta(activeMatch.sourceType).shortLabel} detection.
                      </span>
                    </div>
                  )}
                </div>
              </div>

              {activeMatch.reviewReason && (
                <div className="bg-slate-950/70 border border-slate-800 rounded-xl p-3 text-xs text-slate-300">
                  <span className="font-bold text-white">Pipeline Assessment: </span>
                  {activeMatch.reviewReason}
                </div>
              )}

              {/* Candidate Comparison */}
              {activeMatch.topCandidates.length > 0 && (
                <div className="space-y-2">
                  <div className="text-xs font-bold uppercase tracking-wider text-slate-400 font-mono">
                    Top Reference Candidates (Cosine Similarity)
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                    {activeMatch.topCandidates.slice(0, 3).map((cand) => (
                      <div
                        key={cand.animalIdentityId}
                        className="bg-slate-950 border border-slate-800 rounded-xl p-2.5 space-y-1.5"
                      >
                        {cand.cropImageUrl && (
                          <AuthImage
                            src={cand.cropImageUrl}
                            alt={cand.animalCode}
                            className="w-full h-24 object-cover rounded-lg border border-slate-800"
                          />
                        )}
                        <div className="flex items-center justify-between text-xs font-mono">
                          <span className="font-bold text-sky-300">{cand.animalCode}</span>
                          <span className="text-emerald-300">
                            {(cand.similarityScore * 100).toFixed(1)}%
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Human Review Controls */}
              <div className="bg-slate-950/70 border border-slate-800 rounded-xl p-4 space-y-3">
                <div className="flex items-center gap-2 text-xs font-bold text-white">
                  <UserCheck className="w-4 h-4 text-emerald-400" />
                  <span>Human Verification & Audit Decision</span>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <div className="block text-[11px] font-mono text-slate-400 mb-1">
                      Authenticated Reviewer (Derived from JWT)
                    </div>
                    <div
                      data-testid="authenticated-reviewer-label"
                      className="w-full bg-slate-900/90 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-emerald-300 font-mono truncate"
                    >
                      {currentUser
                        ? `${currentUser.displayName} (${currentUser.role})`
                        : 'Unauthenticated'}
                    </div>
                  </div>
                  <div>
                    <label
                      htmlFor="reid-target-identity"
                      className="block text-[11px] font-mono text-slate-400 mb-1"
                    >
                      Target Identity (for Confirm / Reassign)
                    </label>
                    <select
                      id="reid-target-identity"
                      value={targetIdentityId}
                      disabled={!canReview || submitting}
                      onChange={(e) => setTargetIdentityId(e.target.value)}
                      className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-slate-100 disabled:opacity-50"
                    >
                      <option value="">-- Use suggested / select individual --</option>
                      {identities.map((id) => (
                        <option key={id.id} value={id.id}>
                          {id.animalCode} — {id.species} ({id.totalSightings} sightings)
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="reid-review-reason"
                    className="block text-[11px] font-mono text-slate-400 mb-1"
                  >
                    Verification Reason / Field Note
                  </label>
                  <input
                    id="reid-review-reason"
                    type="text"
                    value={reason}
                    disabled={!canReview || submitting}
                    onChange={(e) => setReason(e.target.value)}
                    placeholder="e.g., Ear notch & tusk silhouette verified against ELE-001"
                    className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-slate-100 disabled:opacity-50"
                  />
                </div>

                {!canReview && (
                  <div className="bg-amber-950/50 border border-amber-800/70 rounded-lg px-3 py-2 text-[11px] text-amber-200">
                    Reviewer or Admin role is required to submit Re-ID verification actions.
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={submitting || !canReview}
                    onClick={() => handleAction('confirm')}
                    className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-white rounded-lg text-xs font-bold transition"
                  >
                    Confirm Match
                  </button>
                  <button
                    type="button"
                    disabled={submitting || !canReview}
                    onClick={() => handleAction('reject', true)}
                    className="px-3 py-1.5 bg-rose-700 hover:bg-rose-600 disabled:bg-slate-800 disabled:text-slate-500 text-white rounded-lg text-xs font-bold transition"
                  >
                    Reject & Allocate New ID
                  </button>
                  <button
                    type="button"
                    disabled={submitting || !canReview}
                    onClick={() => handleAction('reassign')}
                    className="px-3 py-1.5 bg-sky-700 hover:bg-sky-600 disabled:bg-slate-800 disabled:text-slate-500 text-white rounded-lg text-xs font-bold transition"
                  >
                    Reassign Selected ID
                  </button>
                  <button
                    type="button"
                    disabled={submitting || !canReview}
                    onClick={() => handleAction('mark_needs_review')}
                    className="px-3 py-1.5 bg-amber-700 hover:bg-amber-600 disabled:bg-slate-800 disabled:text-slate-500 text-white rounded-lg text-xs font-bold transition"
                  >
                    Mark Needs Review
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
      {/* Permanent Delete Match / Detection Confirmation Modal */}
      {deleteTarget && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-reid-match-modal-title"
          data-testid="delete-reid-match-modal"
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <div className="w-9 h-9 rounded-xl bg-red-950 border border-red-800 flex items-center justify-center text-red-400 shrink-0">
                  <Trash2 className="w-4 h-4" />
                </div>
                <div>
                  <h3 id="delete-reid-match-modal-title" className="text-sm font-black text-white">
                    Permanently Delete Detection Record?
                  </h3>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Target:{' '}
                    <strong className="text-slate-100">{deleteTarget.species}</strong>
                    {deleteTarget.matchedAnimalCode || deleteTarget.suggestedAnimalCode ? (
                      <span className="ml-1 font-mono text-sky-300">
                        ({deleteTarget.matchedAnimalCode || deleteTarget.suggestedAnimalCode})
                      </span>
                    ) : null}{' '}
                    •{' '}
                    <span className="font-mono text-slate-300">
                      {getDetectionSourceMeta(deleteTarget.sourceType).label}
                    </span>
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={isDeletingMatch}
                onClick={() => setDeleteTarget(null)}
                aria-label="Close delete record dialog"
                className="text-slate-400 hover:text-white p-1"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="bg-slate-950/70 border border-slate-800 rounded-xl p-3 text-xs text-slate-300 leading-relaxed space-y-1.5">
              {deleteTarget.sourceType === 'video' ? (
                <p>
                  Permanently removes this video-derived review match, its unused embedding, and
                  exclusively owned crop file from the database and storage. The original uploaded
                  video and other video tracks remain intact.
                </p>
              ) : deleteTarget.sourceType === 'cctv' ? (
                <p>
                  Permanently removes this CCTV Re-ID review match and its unused crop file while
                  preserving the live CCTV event and camera snapshot.
                </p>
              ) : (
                <p>
                  Permanently removes this uploaded image detection, its Re-ID match, unused
                  embedding, exclusively owned uploaded image, and reference crop from the database
                  and storage.
                </p>
              )}
              <p className="text-emerald-300/90">
                Shared media, confirmed animal identities, linked GIS sightings, alerts, and
                compliance review logs remain protected. Empty unreferenced provisional profiles are
                cleaned up automatically.
              </p>
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={isDeletingMatch}
                onClick={() => setDeleteTarget(null)}
                className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200 transition"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeletingMatch}
                onClick={handleConfirmDeleteMatch}
                data-testid="confirm-delete-reid-match-btn"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-xs font-bold text-white transition"
              >
                {isDeletingMatch && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Delete Permanently</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
