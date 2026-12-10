import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Database,
  History,
  Loader2,
  Lock,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Upload,
  XCircle,
} from 'lucide-react';
import type {
  DataReadinessSummary,
  ImportBatchSummary,
  ImportDatasetType,
  VerificationAuditLogItem,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { canReviewOrRollback, getReadinessTone } from '../utils/dataReadinessHelpers';
import { DataImportWizard } from './DataImportWizard';
import { DataVerificationQueue } from './DataVerificationQueue';

export type DataReadinessSubTab = 'dashboard' | 'import' | 'verification' | 'history';

interface DataReadinessViewProps {
  initialTab?: DataReadinessSubTab;
  initialImportDataset?: ImportDatasetType;
  userRoles?: string[];
  onDataMutated?: () => void;
}

export const DataReadinessView: React.FC<DataReadinessViewProps> = ({
  initialTab = 'dashboard',
  initialImportDataset = 'incidents',
  userRoles,
  onDataMutated,
}) => {
  const [activeTab, setActiveTab] = useState<DataReadinessSubTab>(initialTab);
  const [summary, setSummary] = useState<DataReadinessSummary | null>(null);
  const [batches, setBatches] = useState<ImportBatchSummary[]>([]);
  const [auditLogs, setAuditLogs] = useState<VerificationAuditLogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [rollbackBatchId, setRollbackBatchId] = useState<string | null>(null);
  const [rollbackReason, setRollbackReason] = useState('');
  const [rollingBack, setRollingBack] = useState(false);
  const [historyNotice, setHistoryNotice] = useState<string | null>(null);

  const canRollback = canReviewOrRollback(userRoles);

  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sum, batchRes, auditRes] = await Promise.all([
        apiBridge.getDataReadinessSummary(),
        apiBridge.listImportBatches({ page: 1, pageSize: 25 }),
        apiBridge.listVerificationAuditLogs({ page: 1, pageSize: 50 }),
      ]);
      setSummary(sum);
      setBatches(batchRes.items);
      setAuditLogs(auditRes.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load Data Readiness summary.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleDataChanged = () => {
    void loadAll();
    onDataMutated?.();
  };

  const handleRollback = async (batchId: string) => {
    if (rollbackReason.trim().length < 3) {
      setError('Enter a rollback reason (at least 3 characters).');
      return;
    }
    setError(null);
    setHistoryNotice(null);
    setRollingBack(true);
    try {
      const res = await apiBridge.rollbackImportBatch(batchId, rollbackReason.trim());
      setHistoryNotice(res.message);
      setRollbackBatchId(null);
      setRollbackReason('');
      handleDataChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Batch rollback failed.');
    } finally {
      setRollingBack(false);
    }
  };

  const tone = summary
    ? getReadinessTone(summary.readinessStatus)
    : getReadinessTone('INSUFFICIENT DATA');

  const pendingTotal = summary ? summary.pendingIncidents + summary.pendingSightings : 0;
  const gpsTotal = summary ? summary.validGpsObservations + summary.invalidGpsObservations : 0;
  const gpsValidPct = gpsTotal > 0 && summary ? (summary.validGpsObservations / gpsTotal) * 100 : 0;

  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-6 max-w-7xl mx-auto">
      {/* Page Header & Tab Bar */}
      <div className="space-y-4 border-b border-slate-800 pb-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-emerald-400 font-bold uppercase tracking-wider">
              <Database className="w-4 h-4" />
              <span>Forest Department Data Governance • Phase 4</span>
            </div>
            <h1 className="text-xl sm:text-2xl font-extrabold text-white tracking-tight mt-0.5">
              Data Readiness &amp; Ingestion Pipeline
            </h1>
            <p className="text-xs sm:text-sm text-slate-400 mt-0.5">
              Verify authentic Uttar Pradesh Forest Department datasets, audit provenance, and gate
              production conflict predictions.
            </p>
          </div>

          <button
            type="button"
            onClick={() => void loadAll()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold text-slate-200 bg-slate-900 border border-slate-700 rounded-xl hover:bg-slate-800 transition-colors disabled:opacity-50 self-start sm:self-auto shrink-0"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 bg-slate-900 p-1 rounded-xl border border-slate-800 w-fit">
          {[
            { id: 'dashboard', label: 'Readiness Dashboard', icon: Database },
            { id: 'import', label: 'Bulk Import (CSV/XLSX)', icon: Upload },
            {
              id: 'verification',
              label:
                pendingTotal > 0 ? `Verification Queue (${pendingTotal})` : 'Verification Queue',
              icon: ClipboardCheck,
            },
            { id: 'history', label: 'History & Audit', icon: History },
          ].map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                data-testid={`dr-tab-${tab.id}`}
                onClick={() => setActiveTab(tab.id as DataReadinessSubTab)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg whitespace-nowrap transition-colors ${
                  isActive
                    ? 'bg-emerald-600 text-white shadow-xs'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="p-3.5 bg-red-950/50 border border-red-700/70 rounded-xl flex items-start gap-2.5 text-xs text-red-200"
        >
          <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0 text-red-400" />
          <span>{error}</span>
        </div>
      )}

      {/* TAB 1: READINESS DASHBOARD */}
      {activeTab === 'dashboard' && (
        <>
          {loading && !summary ? (
            <div className="bg-slate-900 border border-slate-800 rounded-2xl py-16 flex items-center justify-center gap-2 text-sm text-slate-400">
              <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
              <span>Evaluating real-world dataset readiness...</span>
            </div>
          ) : summary ? (
            <div className="space-y-6">
              {/* Authoritative Readiness Status Banner */}
              <div className={`border rounded-2xl p-5 ${tone.bannerBg} ${tone.bannerBorder}`}>
                <div className="flex flex-col lg:flex-row lg:items-start justify-between gap-4">
                  <div className="space-y-2.5 max-w-3xl">
                    <div className="flex flex-wrap items-center gap-2.5">
                      <span
                        data-testid="readiness-status-badge"
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-bold font-mono rounded-md border tracking-wide ${tone.badgeBg} ${tone.badgeText}`}
                      >
                        {summary.isReadyForProductionAnalysis ? (
                          <CheckCircle2 className="w-3.5 h-3.5" />
                        ) : (
                          <AlertTriangle className="w-3.5 h-3.5" />
                        )}
                        {summary.readinessStatus}
                      </span>
                      <span className="text-xs text-slate-300 tabular-nums">
                        Data Quality Score:{' '}
                        <strong className="text-white font-mono">
                          {summary.dataQualityScore.toFixed(1)} / 100
                        </strong>
                      </span>
                      <span className="text-xs text-slate-300">
                        Latest Real Update:{' '}
                        <strong className="text-white font-mono">
                          {summary.latestDataUpdate
                            ? new Date(summary.latestDataUpdate).toLocaleString()
                            : 'No real-world records yet'}
                        </strong>
                      </span>
                    </div>

                    <p className="text-sm text-slate-100 leading-relaxed">
                      {summary.statusExplanation}
                    </p>

                    {summary.blockingReasons.length > 0 && (
                      <ul className="space-y-1 pt-1">
                        {summary.blockingReasons.map((reason, idx) => (
                          <li key={idx} className="text-xs text-slate-300 flex items-start gap-2">
                            <span className="text-slate-500 select-none">•</span>
                            <span>{reason}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => setActiveTab('import')}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-white bg-emerald-600 rounded-lg hover:bg-emerald-500 border border-emerald-400/30 transition"
                    >
                      <Upload className="w-3.5 h-3.5" />
                      <span>Import CSV / Excel</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setActiveTab('verification')}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-slate-200 bg-slate-900 border border-slate-700 rounded-lg hover:bg-slate-800 transition"
                    >
                      <ClipboardCheck className="w-3.5 h-3.5" />
                      <span>Review Queue ({pendingTotal})</span>
                    </button>
                  </div>
                </div>
              </div>

              {/* Core Real-World Metrics Grid */}
              <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
                <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-2">
                  <div className="text-[11px] font-mono uppercase tracking-wider font-bold text-slate-400">
                    Real Conflict Incidents
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-2xl font-extrabold text-white font-mono tabular-nums">
                      {summary.totalIncidents}
                    </span>
                    <span className="text-xs text-emerald-400 font-semibold font-mono tabular-nums">
                      {summary.verifiedIncidents} verified
                    </span>
                  </div>
                  <div className="text-xs text-slate-400 font-mono tabular-nums">
                    {summary.pendingIncidents} pending • {summary.rejectedIncidents} rejected
                  </div>
                </div>

                <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-2">
                  <div className="text-[11px] font-mono uppercase tracking-wider font-bold text-slate-400">
                    Real Wildlife Sightings
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-2xl font-extrabold text-white font-mono tabular-nums">
                      {summary.totalSightings}
                    </span>
                    <span className="text-xs text-emerald-400 font-semibold font-mono tabular-nums">
                      {summary.verifiedSightings} verified
                    </span>
                  </div>
                  <div className="text-xs text-slate-400 font-mono tabular-nums">
                    {summary.pendingSightings} pending • {summary.rejectedSightings} rejected
                  </div>
                </div>

                <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-2">
                  <div className="text-[11px] font-mono uppercase tracking-wider font-bold text-slate-400">
                    GPS Coordinate Integrity
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-2xl font-extrabold text-white font-mono tabular-nums">
                      {gpsTotal > 0 ? `${gpsValidPct.toFixed(1)}%` : '0.0%'}
                    </span>
                    <span className="text-xs text-sky-400 font-semibold font-mono tabular-nums">
                      {summary.validGpsObservations} valid
                    </span>
                  </div>
                  <div className="text-xs text-slate-400 font-mono tabular-nums">
                    {summary.invalidGpsObservations} invalid • {summary.gpsAnomalyFlaggedCount}{' '}
                    flagged
                  </div>
                </div>

                <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-2">
                  <div className="text-[11px] font-mono uppercase tracking-wider font-bold text-slate-400">
                    Data Quality Score
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="text-2xl font-extrabold text-white font-mono tabular-nums">
                      {summary.dataQualityScore.toFixed(1)}
                      <span className="text-sm font-normal text-slate-500"> / 100</span>
                    </span>
                    <span className="text-xs text-slate-400 font-mono tabular-nums">
                      {summary.divisionsCovered.length} div • {summary.speciesCovered.length} sp
                    </span>
                  </div>
                  <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-emerald-500 rounded-full transition-all"
                      style={{
                        width: `${Math.min(100, Math.max(0, summary.dataQualityScore))}%`,
                      }}
                    />
                  </div>
                </div>
              </div>

              {/* Requirements Checklist + Transparent Data Quality Breakdown */}
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
                <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
                  <div className="px-5 py-4 border-b border-slate-800 bg-slate-950/60">
                    <h2 className="text-sm font-bold text-white">
                      Production Readiness Gate Checklist
                    </h2>
                    <p className="text-xs text-slate-400 mt-0.5">
                      All thresholds must pass before WICPS transitions to READY FOR ANALYSIS.
                    </p>
                  </div>
                  <div className="divide-y divide-slate-800/80">
                    {summary.requirements.map((req) => (
                      <div
                        key={req.key}
                        className="px-5 py-3.5 flex items-start justify-between gap-4"
                      >
                        <div className="flex items-start gap-2.5">
                          {req.met ? (
                            <CheckCircle2 className="w-4 h-4 text-emerald-400 mt-0.5 shrink-0" />
                          ) : (
                            <XCircle className="w-4 h-4 text-red-400 mt-0.5 shrink-0" />
                          )}
                          <div>
                            <p className="text-xs font-semibold text-white">{req.label}</p>
                            <p className="text-xs text-slate-400 mt-0.5">{req.explanation}</p>
                          </div>
                        </div>
                        <div className="text-right shrink-0 font-mono tabular-nums">
                          <div
                            className={`text-xs font-bold ${
                              req.met ? 'text-emerald-400' : 'text-red-400'
                            }`}
                          >
                            {req.currentValue}
                          </div>
                          <div className="text-[11px] text-slate-500">Req: {req.requiredValue}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
                  <div className="px-5 py-4 border-b border-slate-800 bg-slate-950/60">
                    <h2 className="text-sm font-bold text-white">
                      Transparent Data Quality Methodology
                    </h2>
                    <p className="text-xs text-slate-400 mt-0.5">{summary.dataQualityMethodology}</p>
                  </div>
                  <div className="p-5 space-y-4">
                    {summary.qualityFactors.map((factor) => (
                      <div key={factor.key} className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold text-slate-200">
                            {factor.label}{' '}
                            <span className="text-slate-500 font-normal">
                              ({Math.round(factor.weight * 100)}% weight)
                            </span>
                          </span>
                          <span className="font-bold text-white font-mono tabular-nums">
                            {factor.score.toFixed(1)}/100 ({factor.weightedPoints.toFixed(1)} pts)
                          </span>
                        </div>
                        <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
                          <div
                            className="h-full bg-emerald-500 rounded-full"
                            style={{ width: `${Math.min(100, Math.max(0, factor.score))}%` }}
                          />
                        </div>
                        <p className="text-[11px] text-slate-400">{factor.detail}</p>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Source Coverage & Synthetic Data Isolation Panel */}
              <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
                <div className="xl:col-span-2 bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
                  <div className="px-5 py-4 border-b border-slate-800 bg-slate-950/60">
                    <h2 className="text-sm font-bold text-white">
                      Real-World Data Source Coverage
                    </h2>
                    <p className="text-xs text-slate-400 mt-0.5">
                      Breakdown of submitted non-demo Forest Department records by original
                      provenance source.
                    </p>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="min-w-full text-left text-xs">
                      <thead className="bg-slate-950 border-b border-slate-800 text-slate-400 uppercase tracking-wider font-mono text-[10px]">
                        <tr>
                          <th className="py-2.5 px-4 font-bold">Original Source</th>
                          <th className="py-2.5 px-4 font-bold">Dataset</th>
                          <th className="py-2.5 px-4 font-bold text-right">Total</th>
                          <th className="py-2.5 px-4 font-bold text-right">Verified</th>
                          <th className="py-2.5 px-4 font-bold text-right">Pending</th>
                          <th className="py-2.5 px-4 font-bold text-right">Rejected</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/80">
                        {summary.sourceCoverage.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="py-8 text-center text-slate-400">
                              No authentic Forest Department sources ingested yet.
                            </td>
                          </tr>
                        ) : (
                          summary.sourceCoverage.map((src, i) => (
                            <tr
                              key={`${src.sourceName}-${src.recordType}-${i}`}
                              className="hover:bg-slate-800/40"
                            >
                              <td className="py-2.5 px-4 font-semibold text-white">
                                {src.sourceName}
                              </td>
                              <td className="py-2.5 px-4 capitalize text-slate-300">
                                {src.recordType}
                              </td>
                              <td className="py-2.5 px-4 text-right font-mono tabular-nums text-white">
                                {src.totalRecords}
                              </td>
                              <td className="py-2.5 px-4 text-right font-mono tabular-nums text-emerald-400 font-semibold">
                                {src.verifiedRecords}
                              </td>
                              <td className="py-2.5 px-4 text-right font-mono tabular-nums text-amber-400">
                                {src.pendingRecords}
                              </td>
                              <td className="py-2.5 px-4 text-right font-mono tabular-nums text-red-400">
                                {src.rejectedRecords}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Synthetic / Demo Isolation Panel */}
                <div
                  data-testid="synthetic-isolation-panel"
                  className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4"
                >
                  <div className="flex items-start gap-2.5">
                    <Lock className="w-4 h-4 text-emerald-400 mt-0.5 shrink-0" />
                    <div>
                      <h2 className="text-sm font-bold text-white">
                        Synthetic / Demo Data Isolation
                      </h2>
                      <p className="text-xs text-slate-400 mt-1 leading-relaxed">
                        {summary.syntheticIsolation.isolationPolicy}
                      </p>
                    </div>
                  </div>

                  <div className="border border-slate-800 rounded-xl divide-y divide-slate-800/80 text-xs bg-slate-950/60 overflow-hidden">
                    <div className="px-3.5 py-2.5 flex justify-between">
                      <span className="text-slate-400">Quarantined Demo Incidents</span>
                      <span className="font-bold text-amber-300 font-mono tabular-nums">
                        {summary.syntheticIsolation.demoIncidentsCount}
                      </span>
                    </div>
                    <div className="px-3.5 py-2.5 flex justify-between">
                      <span className="text-slate-400">Quarantined Demo Sightings</span>
                      <span className="font-bold text-amber-300 font-mono tabular-nums">
                        {summary.syntheticIsolation.demoSightingsCount}
                      </span>
                    </div>
                    <div className="px-3.5 py-2.5 flex justify-between">
                      <span className="text-slate-400">Quarantined Demo Alerts</span>
                      <span className="font-bold text-amber-300 font-mono tabular-nums">
                        {summary.syntheticIsolation.demoAlertsCount}
                      </span>
                    </div>
                    <div className="px-3.5 py-2.5 flex justify-between bg-emerald-950/40">
                      <span className="text-emerald-300 font-semibold">Mixed into Production</span>
                      <span className="font-bold font-mono text-emerald-300">
                        {summary.syntheticIsolation.demoMixedInProduction
                          ? 'WARNING'
                          : '0 (Strictly Isolated)'}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          ) : null}
        </>
      )}

      {/* TAB 2: BULK IMPORT WIZARD */}
      {activeTab === 'import' && (
        <DataImportWizard
          initialDataset={initialImportDataset}
          onImportCommitted={handleDataChanged}
          onOpenVerificationQueue={() => setActiveTab('verification')}
        />
      )}

      {/* TAB 3: VERIFICATION QUEUE */}
      {activeTab === 'verification' && (
        <DataVerificationQueue
          userRoles={userRoles}
          onVerificationChanged={handleDataChanged}
        />
      )}

      {/* TAB 4: IMPORT HISTORY & AUDIT LOG */}
      {activeTab === 'history' && (
        <div className="space-y-6">
          {historyNotice && (
            <div className="p-3.5 bg-emerald-950/50 border border-emerald-700/70 rounded-xl text-xs text-emerald-200 flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
              <span>{historyNotice}</span>
            </div>
          )}

          {/* Import Batches Table */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 bg-slate-950/60">
              <h2 className="text-sm font-bold text-white">Import Batch History</h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Every CSV/Excel upload is tracked with file SHA-256 fingerprint, row counts, and
                reviewer rollback controls.
              </p>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full text-left text-xs">
                <thead className="bg-slate-950 border-b border-slate-800 text-slate-400 uppercase tracking-wider font-mono text-[10px]">
                  <tr>
                    <th className="py-2.5 px-4 font-bold">Batch Code</th>
                    <th className="py-2.5 px-4 font-bold">Dataset &amp; File</th>
                    <th className="py-2.5 px-4 font-bold">Status</th>
                    <th className="py-2.5 px-4 font-bold text-right">Rows (Imp / Inv / Dup)</th>
                    <th className="py-2.5 px-4 font-bold">Submitted By</th>
                    <th className="py-2.5 px-4 font-bold text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80">
                  {batches.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-slate-400">
                        No import batches recorded yet.
                      </td>
                    </tr>
                  ) : (
                    batches.map((b) => (
                      <React.Fragment key={b.id}>
                        <tr className="hover:bg-slate-800/40">
                          <td className="py-3 px-4 font-mono font-bold text-white">
                            {b.batchCode}
                          </td>
                          <td className="py-3 px-4">
                            <div className="font-semibold text-slate-100">{b.originalFilename}</div>
                            <div className="text-[11px] text-slate-400 capitalize">
                              {b.datasetType} • {b.originalSource}
                            </div>
                          </td>
                          <td className="py-3 px-4">
                            <span className="px-2 py-0.5 rounded border border-slate-700 bg-slate-950 text-slate-200 font-mono font-semibold uppercase text-[10px]">
                              {b.status}
                            </span>
                          </td>
                          <td className="py-3 px-4 text-right font-mono tabular-nums text-slate-300">
                            {b.totalRows} ({b.importedRows} / {b.invalidRows} / {b.duplicateRows})
                          </td>
                          <td className="py-3 px-4 text-slate-300">
                            <div>{b.submittedBy}</div>
                            <div className="text-[11px] text-slate-500 font-mono">
                              {new Date(b.createdAt).toLocaleString()}
                            </div>
                          </td>
                          <td className="py-3 px-4 text-right">
                            {b.status === 'committed' && canRollback ? (
                              <button
                                type="button"
                                onClick={() => {
                                  setRollbackBatchId(rollbackBatchId === b.id ? null : b.id);
                                  setRollbackReason('');
                                }}
                                className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-semibold text-red-300 bg-red-950/50 border border-red-700/60 rounded-md hover:bg-red-900/50 transition"
                              >
                                <RotateCcw className="w-3 h-3" />
                                <span>Rollback</span>
                              </button>
                            ) : (
                              <span className="text-slate-600">—</span>
                            )}
                          </td>
                        </tr>
                        {rollbackBatchId === b.id && (
                          <tr className="bg-red-950/35">
                            <td colSpan={6} className="px-4 py-3">
                              <div className="flex flex-col sm:flex-row gap-2 items-center">
                                <input
                                  type="text"
                                  value={rollbackReason}
                                  onChange={(e) => setRollbackReason(e.target.value)}
                                  placeholder="Mandatory rollback reason (unverified records removed; verified records preserved)"
                                  className="flex-1 w-full px-3 py-1.5 text-xs bg-slate-950 border border-red-700/60 rounded-lg text-slate-100 placeholder-slate-500 focus:outline-hidden focus:ring-1 focus:ring-red-500"
                                />
                                <button
                                  type="button"
                                  disabled={rollingBack}
                                  onClick={() => void handleRollback(b.id)}
                                  className="px-3.5 py-1.5 text-xs font-semibold text-white bg-red-700 rounded-lg hover:bg-red-600 disabled:opacity-50 shrink-0"
                                >
                                  {rollingBack ? 'Rolling Back...' : 'Confirm Batch Rollback'}
                                </button>
                              </div>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Immutable Verification Audit Trail */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 bg-slate-950/60">
              <h2 className="text-sm font-bold text-white">
                Verification &amp; Ingestion Audit Trail
              </h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Immutable history of bulk uploads, commits, rollbacks, and reviewer verification
                decisions.
              </p>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full text-left text-xs">
                <thead className="bg-slate-950 border-b border-slate-800 text-slate-400 uppercase tracking-wider font-mono text-[10px]">
                  <tr>
                    <th className="py-2.5 px-4 font-bold">Timestamp</th>
                    <th className="py-2.5 px-4 font-bold">Action</th>
                    <th className="py-2.5 px-4 font-bold">Record</th>
                    <th className="py-2.5 px-4 font-bold">Transition</th>
                    <th className="py-2.5 px-4 font-bold">Actor</th>
                    <th className="py-2.5 px-4 font-bold">Reason / Notes</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80">
                  {auditLogs.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-slate-400">
                        No verification or import audit events recorded yet.
                      </td>
                    </tr>
                  ) : (
                    auditLogs.map((log) => (
                      <tr key={log.id} className="hover:bg-slate-800/40">
                        <td className="py-2.5 px-4 text-slate-400 font-mono tabular-nums whitespace-nowrap">
                          {new Date(log.createdAt).toLocaleString()}
                        </td>
                        <td className="py-2.5 px-4 font-semibold text-white">{log.action}</td>
                        <td className="py-2.5 px-4 font-mono text-emerald-300">
                          {log.recordCode || log.recordId.slice(0, 8)}
                        </td>
                        <td className="py-2.5 px-4 text-slate-400 font-mono">
                          {log.previousStatus ? `${log.previousStatus} → ` : ''}
                          <span className="font-semibold text-slate-100">
                            {log.newStatus || '—'}
                          </span>
                        </td>
                        <td className="py-2.5 px-4 text-slate-300">
                          {log.actorName}
                          {log.actorRole ? (
                            <span className="text-slate-500"> ({log.actorRole})</span>
                          ) : null}
                        </td>
                        <td className="py-2.5 px-4 text-slate-300">{log.reason || '—'}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
