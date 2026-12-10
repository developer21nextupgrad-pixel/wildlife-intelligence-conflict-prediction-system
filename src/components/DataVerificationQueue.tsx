import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  MapPin,
  Search,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import type { VerificationQueueItem } from '../types';
import { apiBridge } from '../services/apiBridge';
import { canReviewOrRollback, getVerificationStatusMeta } from '../utils/dataReadinessHelpers';

interface DataVerificationQueueProps {
  userRoles?: string[];
  onVerificationChanged: () => void;
}

export const DataVerificationQueue: React.FC<DataVerificationQueueProps> = ({
  userRoles,
  onVerificationChanged,
}) => {
  const [recordType, setRecordType] = useState<'All' | 'incident' | 'sighting'>('All');
  const [statusFilter, setStatusFilter] = useState<'PENDING' | 'VERIFIED' | 'REJECTED' | 'All'>(
    'PENDING'
  );
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<VerificationQueueItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectionReason, setRejectionReason] = useState('');
  const [submittingId, setSubmittingId] = useState<string | null>(null);

  const isReviewer = canReviewOrRollback(userRoles);

  const fetchQueue = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiBridge.listVerificationQueue({
        recordType,
        verificationStatus: statusFilter,
        search,
        page: 1,
        pageSize: 50,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load verification queue.');
    } finally {
      setLoading(false);
    }
  }, [recordType, statusFilter, search]);

  useEffect(() => {
    void fetchQueue();
  }, [fetchQueue]);

  const handleDecision = async (
    item: VerificationQueueItem,
    decision: 'VERIFIED' | 'REJECTED',
    reason?: string
  ) => {
    if (!isReviewer) return;
    if (decision === 'REJECTED' && (!reason || reason.trim().length < 3)) {
      setError('Please enter a clear rejection reason (at least 3 characters).');
      return;
    }
    setError(null);
    setActionNotice(null);
    setSubmittingId(item.recordId);
    try {
      const result = await apiBridge.decideVerification(item.recordType, item.recordId, {
        decision,
        reason,
      });
      setActionNotice(
        `${result.recordCode} transitioned ${result.previousStatus} → ${result.newStatus} by ${result.verifiedBy}.`
      );
      setRejectingId(null);
      setRejectionReason('');
      await fetchQueue();
      onVerificationChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Verification update failed.');
    } finally {
      setSubmittingId(null);
    }
  };

  return (
    <div className="space-y-4">
      {!isReviewer && (
        <div className="bg-amber-950/45 border border-amber-700/70 rounded-2xl p-4 flex items-start gap-3 text-xs text-amber-200">
          <ShieldAlert className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
          <div>
            <p className="font-bold text-amber-100">Reviewer Authorization Required</p>
            <p className="text-amber-200/90 mt-0.5">
              Your account role can submit and inspect datasets, but transitioning records from
              PENDING to VERIFIED or REJECTED is restricted to authorized Forest Department
              reviewers and admins.
            </p>
          </div>
        </div>
      )}

      {/* Filter Bar */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter record type"
            value={recordType}
            onChange={(e) => setRecordType(e.target.value as 'All' | 'incident' | 'sighting')}
            className="px-3 py-2 text-xs font-semibold bg-slate-950 border border-slate-700 rounded-lg text-slate-200 focus:outline-hidden focus:ring-1 focus:ring-emerald-500"
          >
            <option value="All">All Record Types</option>
            <option value="incident">Incidents Only</option>
            <option value="sighting">Sightings Only</option>
          </select>

          <select
            aria-label="Filter verification status"
            value={statusFilter}
            onChange={(e) =>
              setStatusFilter(e.target.value as 'PENDING' | 'VERIFIED' | 'REJECTED' | 'All')
            }
            className="px-3 py-2 text-xs font-semibold bg-slate-950 border border-slate-700 rounded-lg text-slate-200 focus:outline-hidden focus:ring-1 focus:ring-emerald-500"
          >
            <option value="PENDING">Pending Review</option>
            <option value="VERIFIED">Verified Real Data</option>
            <option value="REJECTED">Rejected Records</option>
            <option value="All">All Real-World Records</option>
          </select>

          <span className="text-xs text-slate-400 font-mono tabular-nums px-2">
            {total} real-world record(s) (synthetic demo records excluded)
          </span>
        </div>

        <div className="relative w-full lg:w-72">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search code, species, site, source..."
            className="w-full pl-9 pr-3 py-2 text-xs bg-slate-950 border border-slate-700 rounded-lg text-slate-100 placeholder-slate-500 focus:outline-hidden focus:ring-1 focus:ring-emerald-500"
          />
        </div>
      </div>

      {actionNotice && (
        <div
          role="status"
          data-testid="verification-action-notice"
          className="p-3.5 bg-emerald-950/50 border border-emerald-700/70 rounded-xl text-xs text-emerald-200 flex items-center gap-2"
        >
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>{actionNotice}</span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="p-3.5 bg-red-950/50 border border-red-700/70 rounded-xl text-xs text-red-200 flex items-center gap-2"
        >
          <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Records List */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
        {loading ? (
          <div className="py-12 flex items-center justify-center gap-2 text-sm text-slate-400">
            <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
            <span>Loading verification queue...</span>
          </div>
        ) : items.length === 0 ? (
          <div className="py-12 px-6 text-center space-y-1.5">
            <p className="text-sm font-bold text-white">
              No real-world records in &ldquo;{statusFilter}&rdquo; state
            </p>
            <p className="text-xs text-slate-400">
              Use the Bulk Data Import tab or submit manual incidents/sightings to populate the
              verification queue.
            </p>
          </div>
        ) : (
          <div className="divide-y divide-slate-800/80">
            {items.map((item) => {
              const statusMeta = getVerificationStatusMeta(item.verificationStatus);
              const isExpanded = expandedId === item.recordId;
              const isRejectOpen = rejectingId === item.recordId;
              const isBusy = submittingId === item.recordId;

              return (
                <div key={`${item.recordType}-${item.recordId}`} className="p-4 space-y-3">
                  <div className="flex flex-col md:flex-row md:items-start justify-between gap-3">
                    <div className="space-y-1.5 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-mono font-bold text-white">
                          {item.recordCode}
                        </span>
                        <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded border border-slate-700 bg-slate-950 text-slate-300 uppercase">
                          {item.recordType}
                        </span>
                        <span
                          className={`text-[10px] font-mono font-bold px-2 py-0.5 rounded border ${statusMeta.toneClass}`}
                        >
                          {statusMeta.label}
                        </span>
                        {!item.gpsValid && (
                          <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded border border-red-700/60 bg-red-950/70 text-red-300">
                            Invalid GPS — Cannot Verify
                          </span>
                        )}
                      </div>

                      <p className="text-sm font-semibold text-white">
                        {item.species} • {item.locationLabel} ({item.district} / {item.forestRange})
                      </p>
                      <p className="text-xs text-slate-300">{item.summaryText}</p>

                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-400">
                        <span className="inline-flex items-center gap-1 font-mono tabular-nums text-slate-300">
                          <MapPin className="w-3 h-3 text-emerald-400" />
                          {item.latitude.toFixed(4)}, {item.longitude.toFixed(4)}
                        </span>
                        <span>Source: {item.originalSource}</span>
                        <span>Submitted by: {item.submittedBy || 'Unknown'}</span>
                        <span>Event: {new Date(item.eventTimestamp).toLocaleString()}</span>
                      </div>

                      {item.validationIssues.length > 0 && (
                        <div className="text-xs text-amber-200 bg-amber-950/50 border border-amber-700/60 rounded-lg px-2.5 py-1.5">
                          Validation flags: {item.validationIssues.join(' • ')}
                        </div>
                      )}

                      {item.verifiedBy && (
                        <div className="text-xs text-slate-400">
                          Reviewed by{' '}
                          <span className="font-semibold text-slate-200">{item.verifiedBy}</span>
                          {item.verifiedAt
                            ? ` on ${new Date(item.verifiedAt).toLocaleString()}`
                            : ''}
                          {item.rejectionReason ? ` — Reason: ${item.rejectionReason}` : ''}
                        </div>
                      )}
                    </div>

                    {/* Actions */}
                    <div className="flex items-center gap-2 shrink-0">
                      {item.verificationStatus === 'PENDING' && isReviewer && (
                        <>
                          <button
                            type="button"
                            data-testid={`verify-btn-${item.recordCode}`}
                            disabled={isBusy || !item.gpsValid}
                            onClick={() => handleDecision(item, 'VERIFIED')}
                            title={
                              item.gpsValid
                                ? 'Approve record as verified real-world data'
                                : 'Records with invalid GPS cannot be verified'
                            }
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-white bg-emerald-600 rounded-lg hover:bg-emerald-500 border border-emerald-400/30 disabled:opacity-50 disabled:cursor-not-allowed transition"
                          >
                            {isBusy ? (
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                            ) : (
                              <CheckCircle2 className="w-3.5 h-3.5" />
                            )}
                            <span>Verify</span>
                          </button>
                          <button
                            type="button"
                            data-testid={`reject-btn-${item.recordCode}`}
                            disabled={isBusy}
                            onClick={() => {
                              setRejectingId(isRejectOpen ? null : item.recordId);
                              setRejectionReason('');
                            }}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-red-300 bg-red-950/50 border border-red-700/60 rounded-lg hover:bg-red-900/50 disabled:opacity-50 transition"
                          >
                            <XCircle className="w-3.5 h-3.5" />
                            <span>Reject</span>
                          </button>
                        </>
                      )}

                      {item.rawRecord && (
                        <button
                          type="button"
                          onClick={() => setExpandedId(isExpanded ? null : item.recordId)}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-semibold text-slate-300 bg-slate-950 border border-slate-700 rounded-lg hover:bg-slate-800 transition"
                        >
                          <span>Raw Source</span>
                          {isExpanded ? (
                            <ChevronUp className="w-3.5 h-3.5" />
                          ) : (
                            <ChevronDown className="w-3.5 h-3.5" />
                          )}
                        </button>
                      )}
                    </div>
                  </div>

                  {isRejectOpen && (
                    <div className="bg-red-950/40 border border-red-700/60 rounded-xl p-3 flex flex-col sm:flex-row gap-2">
                      <input
                        type="text"
                        data-testid={`reject-reason-input-${item.recordCode}`}
                        value={rejectionReason}
                        onChange={(e) => setRejectionReason(e.target.value)}
                        placeholder="Mandatory rejection reason (e.g., Unconfirmed rumor, invalid GPS coordinates)"
                        className="flex-1 px-3 py-1.5 text-xs bg-slate-950 border border-red-700/60 rounded-lg text-slate-100 placeholder-slate-500 focus:outline-hidden focus:ring-1 focus:ring-red-500"
                      />
                      <button
                        type="button"
                        data-testid={`confirm-reject-btn-${item.recordCode}`}
                        disabled={isBusy}
                        onClick={() => handleDecision(item, 'REJECTED', rejectionReason)}
                        className="px-3.5 py-1.5 text-xs font-semibold text-white bg-red-700 rounded-lg hover:bg-red-600 disabled:opacity-50 shrink-0 transition"
                      >
                        Confirm Rejection
                      </button>
                    </div>
                  )}

                  {isExpanded && item.rawRecord && (
                    <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                      <div className="text-[11px] font-semibold text-emerald-400 font-mono mb-1.5">
                        Preserved Original Source Payload (Unmodified)
                      </div>
                      <pre className="text-[11px] font-mono text-slate-300 overflow-x-auto whitespace-pre-wrap">
                        {JSON.stringify(item.rawRecord, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
