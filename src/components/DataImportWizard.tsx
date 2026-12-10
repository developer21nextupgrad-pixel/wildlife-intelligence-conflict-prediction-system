import React, { useRef, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import type {
  ImportCommitResult,
  ImportDatasetType,
  ImportPreviewResult,
  ImportRowStatus,
} from '../types';
import { apiBridge } from '../services/apiBridge';

interface DataImportWizardProps {
  initialDataset?: ImportDatasetType;
  onImportCommitted: () => void;
  onOpenVerificationQueue: () => void;
}

const ROW_STATUS_LABELS: Record<ImportRowStatus, { label: string; className: string }> = {
  valid: {
    label: 'Valid',
    className: 'text-emerald-300 bg-emerald-950/70 border-emerald-700/60',
  },
  warning: {
    label: 'Warning',
    className: 'text-amber-300 bg-amber-950/70 border-amber-700/60',
  },
  invalid: {
    label: 'Invalid',
    className: 'text-red-300 bg-red-950/70 border-red-700/60',
  },
  duplicate: {
    label: 'Duplicate',
    className: 'text-slate-300 bg-slate-800 border-slate-600',
  },
  imported: {
    label: 'Imported (PENDING)',
    className: 'text-sky-300 bg-sky-950/70 border-sky-700/60',
  },
  rolled_back: {
    label: 'Rolled Back',
    className: 'text-slate-400 bg-slate-900 border-slate-700',
  },
};

export const DataImportWizard: React.FC<DataImportWizardProps> = ({
  initialDataset = 'incidents',
  onImportCommitted,
  onOpenVerificationQueue,
}) => {
  const [datasetType, setDatasetType] = useState<ImportDatasetType>(initialDataset);
  const [originalSource, setOriginalSource] = useState('UP Forest Dept Division Register');
  const [notes, setNotes] = useState('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [includeWarningRows, setIncludeWarningRows] = useState(true);
  const [rowFilter, setRowFilter] = useState<'all' | 'issues' | 'valid'>('all');

  const [previewing, setPreviewing] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [commitResult, setCommitResult] = useState<ImportCommitResult | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const handleFilePick = (file: File | null) => {
    setError(null);
    setCommitResult(null);
    setPreview(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const lower = file.name.toLowerCase();
    if (!lower.endsWith('.csv') && !lower.endsWith('.xlsx')) {
      setError('Unsupported file format. Please upload a .csv or .xlsx workbook.');
      setSelectedFile(null);
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setError('File exceeds the 10 MB safety limit for bulk ingestion.');
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
  };

  const handlePreview = async () => {
    if (!selectedFile) {
      setError('Select a CSV or Excel (.xlsx) file to validate before importing.');
      return;
    }
    setError(null);
    setCommitResult(null);
    setPreviewing(true);
    try {
      const result = await apiBridge.previewBulkImport({
        file: selectedFile,
        datasetType,
        originalSource,
        notes,
      });
      setPreview(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to validate uploaded file.');
    } finally {
      setPreviewing(false);
    }
  };

  const handleCommit = async () => {
    if (!preview || !preview.canCommit) return;
    setError(null);
    setCommitting(true);
    try {
      const result = await apiBridge.commitImportBatch(preview.batch.id, {
        includeWarningRows,
        notes,
      });
      setCommitResult(result);
      onImportCommitted();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Batch commit failed and was rolled back.');
    } finally {
      setCommitting(false);
    }
  };

  const handleReset = () => {
    setSelectedFile(null);
    setPreview(null);
    setCommitResult(null);
    setError(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const filteredRows = (preview?.rows || []).filter((row) => {
    if (rowFilter === 'issues') {
      return (
        row.rowStatus === 'invalid' ||
        row.rowStatus === 'warning' ||
        row.rowStatus === 'duplicate'
      );
    }
    if (rowFilter === 'valid') {
      return row.rowStatus === 'valid' || row.rowStatus === 'imported';
    }
    return true;
  });

  const eligibleToCommitCount = preview
    ? includeWarningRows
      ? preview.batch.validRows + preview.batch.warningRows
      : preview.batch.validRows
    : 0;

  return (
    <div className="space-y-6">
      {/* Step 1: Configuration & Upload */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 space-y-5">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h2 className="text-base font-bold text-white">
              Bulk Dataset Upload &amp; Validation Preview
            </h2>
            <p className="text-xs sm:text-sm text-slate-400 mt-1">
              Upload Forest Department CSV or Excel (.xlsx) files. Every row is validated for
              schema, GPS integrity, formula safety, and duplicates before anything is saved.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={async () => {
                setError(null);
                try {
                  await apiBridge.downloadImportTemplate('incidents');
                } catch (err) {
                  setError(
                    err instanceof Error
                      ? err.message
                      : 'Unable to download incidents CSV template.'
                  );
                }
              }}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold text-slate-200 bg-slate-950 border border-slate-700 rounded-lg hover:bg-slate-800 transition-colors"
            >
              <Download className="w-3.5 h-3.5 text-emerald-400" />
              <span>Incidents CSV Template</span>
            </button>
            <button
              type="button"
              onClick={async () => {
                setError(null);
                try {
                  await apiBridge.downloadImportTemplate('sightings');
                } catch (err) {
                  setError(
                    err instanceof Error
                      ? err.message
                      : 'Unable to download sightings CSV template.'
                  );
                }
              }}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold text-slate-200 bg-slate-950 border border-slate-700 rounded-lg hover:bg-slate-800 transition-colors"
            >
              <Download className="w-3.5 h-3.5 text-sky-400" />
              <span>Sightings CSV Template</span>
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div>
            <label
              htmlFor="wicps-import-dataset"
              className="block text-xs font-semibold text-slate-300 mb-1.5"
            >
              Target Dataset
            </label>
            <select
              id="wicps-import-dataset"
              value={datasetType}
              onChange={(e) => {
                setDatasetType(e.target.value as ImportDatasetType);
                setPreview(null);
                setCommitResult(null);
              }}
              className="w-full px-3 py-2 text-xs sm:text-sm bg-slate-950 border border-slate-700 rounded-lg text-slate-100 focus:outline-hidden focus:ring-1 focus:ring-emerald-500"
            >
              <option value="incidents">Human-Wildlife Conflict Incidents</option>
              <option value="sightings">Wildlife Sightings &amp; GPS Observations</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="wicps-import-source"
              className="block text-xs font-semibold text-slate-300 mb-1.5"
            >
              Original Data Source (Provenance)
            </label>
            <input
              id="wicps-import-source"
              type="text"
              value={originalSource}
              onChange={(e) => setOriginalSource(e.target.value)}
              placeholder="e.g., Dudhwa Division Control Room Register"
              className="w-full px-3 py-2 text-xs sm:text-sm bg-slate-950 border border-slate-700 rounded-lg text-slate-100 placeholder-slate-500 focus:outline-hidden focus:ring-1 focus:ring-emerald-500"
            />
          </div>

          <div>
            <label
              htmlFor="wicps-import-notes"
              className="block text-xs font-semibold text-slate-300 mb-1.5"
            >
              Batch Notes (Optional)
            </label>
            <input
              id="wicps-import-notes"
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="e.g., Q1 2026 range register export"
              className="w-full px-3 py-2 text-xs sm:text-sm bg-slate-950 border border-slate-700 rounded-lg text-slate-100 placeholder-slate-500 focus:outline-hidden focus:ring-1 focus:ring-emerald-500"
            />
          </div>
        </div>

        {/* File Dropzone */}
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            const f = e.dataTransfer.files?.[0] || null;
            handleFilePick(f);
          }}
          className="border border-dashed border-slate-700 rounded-xl p-5 bg-slate-950/70 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4"
        >
          <div className="flex items-start gap-3">
            <div className="p-2.5 bg-slate-900 border border-slate-700 rounded-lg text-emerald-400">
              <FileSpreadsheet className="w-5 h-5" />
            </div>
            <div>
              <p className="text-sm font-semibold text-white">
                {selectedFile ? selectedFile.name : 'Select or drop a CSV / Excel (.xlsx) file'}
              </p>
              <p className="text-xs text-slate-400 mt-0.5">
                {selectedFile
                  ? `${(selectedFile.size / 1024).toFixed(1)} KB • Ready for dry-run validation preview`
                  : 'Maximum 10 MB and 5,000 rows per upload. Original source values are preserved intact.'}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <input
              ref={fileInputRef}
              id="wicps-bulk-file-input"
              data-testid="bulk-file-input"
              type="file"
              accept=".csv,.xlsx"
              onChange={(e) => handleFilePick(e.target.files?.[0] || null)}
              className="sr-only"
            />
            <label
              htmlFor="wicps-bulk-file-input"
              className="cursor-pointer inline-flex items-center gap-1.5 px-3.5 py-2 text-xs sm:text-sm font-semibold text-slate-200 bg-slate-900 border border-slate-700 rounded-lg hover:bg-slate-800 transition"
            >
              <Upload className="w-4 h-4" />
              <span>Choose File</span>
            </label>
            <button
              type="button"
              data-testid="run-validation-preview-btn"
              onClick={handlePreview}
              disabled={!selectedFile || previewing}
              className="inline-flex items-center gap-1.5 px-4 py-2 text-xs sm:text-sm font-semibold text-white bg-emerald-600 rounded-lg hover:bg-emerald-500 border border-emerald-400/30 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            >
              {previewing ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <ShieldCheck className="w-4 h-4" />
              )}
              <span>{previewing ? 'Validating...' : 'Run Validation Preview'}</span>
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2 text-xs text-slate-300 bg-slate-950/70 border border-slate-800 rounded-xl px-3.5 py-2.5">
          <AlertCircle className="w-4 h-4 text-amber-400 shrink-0" />
          <span>
            Governance safeguard: All imported records are saved strictly with{' '}
            <strong className="text-amber-300 font-mono">verification_status = PENDING</strong> and
            excluded from production forecasting until an authorized reviewer approves them.
          </span>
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
      </div>

      {/* Step 2: Commit Confirmation Banner */}
      {commitResult && (
        <div
          data-testid="import-commit-banner"
          className="bg-emerald-950/40 border border-emerald-700/70 rounded-2xl p-5 flex flex-col md:flex-row md:items-center justify-between gap-4"
        >
          <div className="flex items-start gap-3">
            <CheckCircle2 className="w-5 h-5 text-emerald-400 mt-0.5 shrink-0" />
            <div>
              <h3 className="text-sm font-bold text-emerald-200">
                Batch {commitResult.batch.batchCode} Committed as PENDING Verification
              </h3>
              <p className="text-xs sm:text-sm text-emerald-100/90 mt-0.5">
                {commitResult.message}
              </p>
              <p className="text-xs text-emerald-300 font-mono mt-1 tabular-nums">
                Imported: {commitResult.importedCount} • Skipped Invalid:{' '}
                {commitResult.skippedInvalidCount} • Skipped Duplicates:{' '}
                {commitResult.skippedDuplicateCount}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={onOpenVerificationQueue}
              className="px-3.5 py-2 text-xs sm:text-sm font-semibold text-white bg-emerald-600 rounded-lg hover:bg-emerald-500 transition"
            >
              Open Verification Queue
            </button>
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs sm:text-sm font-semibold text-emerald-200 bg-slate-900 border border-emerald-700/60 rounded-lg hover:bg-slate-800 transition"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              <span>New Import</span>
            </button>
          </div>
        </div>
      )}

      {/* Step 3: Preview Summary & Row Validation Report */}
      {preview && !commitResult && (
        <div
          data-testid="import-preview-panel"
          className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden"
        >
          <div className="p-5 border-b border-slate-800 space-y-4">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-base font-bold text-white">
                    Validation Preview: {preview.batch.batchCode}
                  </h3>
                  <span className="text-[11px] font-mono font-bold px-2 py-0.5 rounded border border-slate-700 bg-slate-950 text-emerald-300 uppercase">
                    {preview.batch.fileFormat}
                  </span>
                </div>
                <p className="text-xs text-slate-400 mt-1">
                  File:{' '}
                  <span className="font-semibold text-slate-200">
                    {preview.batch.originalFilename}
                  </span>{' '}
                  • Source:{' '}
                  <span className="font-semibold text-slate-200">
                    {preview.batch.originalSource}
                  </span>{' '}
                  • SHA-256:{' '}
                  <span className="font-mono text-slate-300">
                    {preview.batch.fileSha256.slice(0, 12)}...
                  </span>
                </p>
              </div>
              <button
                type="button"
                onClick={handleReset}
                className="text-xs font-semibold text-slate-400 hover:text-white underline self-start md:self-auto"
              >
                Discard &amp; Choose Another File
              </button>
            </div>

            {/* Summary KPI Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
              <div className="border border-slate-800 rounded-xl p-3 bg-slate-950/70">
                <div className="text-[11px] font-mono text-slate-400">Total Rows</div>
                <div className="text-lg font-extrabold text-white font-mono tabular-nums mt-0.5">
                  {preview.batch.totalRows}
                </div>
              </div>
              <div className="border border-emerald-800/60 rounded-xl p-3 bg-emerald-950/35">
                <div className="text-[11px] font-mono text-emerald-400">Clean Valid</div>
                <div className="text-lg font-extrabold text-emerald-300 font-mono tabular-nums mt-0.5">
                  {preview.batch.validRows}
                </div>
              </div>
              <div className="border border-amber-800/60 rounded-xl p-3 bg-amber-950/35">
                <div className="text-[11px] font-mono text-amber-400">Warnings</div>
                <div className="text-lg font-extrabold text-amber-300 font-mono tabular-nums mt-0.5">
                  {preview.batch.warningRows}
                </div>
              </div>
              <div className="border border-red-800/60 rounded-xl p-3 bg-red-950/35">
                <div className="text-[11px] font-mono text-red-400">Invalid Rows</div>
                <div className="text-lg font-extrabold text-red-300 font-mono tabular-nums mt-0.5">
                  {preview.batch.invalidRows}
                </div>
              </div>
              <div className="border border-slate-800 rounded-xl p-3 bg-slate-950/70">
                <div className="text-[11px] font-mono text-slate-400">Duplicates</div>
                <div className="text-lg font-extrabold text-slate-200 font-mono tabular-nums mt-0.5">
                  {preview.batch.duplicateRows}
                </div>
              </div>
              <div className="border border-slate-800 rounded-xl p-3 bg-slate-950/70">
                <div className="text-[11px] font-mono text-slate-400">Invalid GPS</div>
                <div className="text-lg font-extrabold text-slate-200 font-mono tabular-nums mt-0.5">
                  {preview.batch.invalidGpsRows}
                </div>
              </div>
            </div>

            {/* Duplicate File or Readiness Notice */}
            <div
              className={`p-3.5 rounded-xl border text-xs sm:text-sm flex flex-col md:flex-row md:items-center justify-between gap-3 ${
                preview.duplicateBatchDetected
                  ? 'bg-red-950/45 border-red-700/70 text-red-200'
                  : preview.canCommit
                    ? 'bg-slate-950/70 border-slate-700 text-slate-200'
                    : 'bg-amber-950/45 border-amber-700/70 text-amber-200'
              }`}
            >
              <div className="space-y-1">
                <p className="font-semibold">{preview.commitNotice}</p>
                {preview.canCommit && preview.batch.warningRows > 0 && (
                  <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={includeWarningRows}
                      onChange={(e) => setIncludeWarningRows(e.target.checked)}
                      className="rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-emerald-500"
                    />
                    <span>
                      Include {preview.batch.warningRows} row(s) with non-fatal warnings for officer
                      review
                    </span>
                  </label>
                )}
              </div>

              <button
                type="button"
                data-testid="commit-import-btn"
                onClick={handleCommit}
                disabled={!preview.canCommit || eligibleToCommitCount === 0 || committing}
                className="inline-flex items-center justify-center gap-2 px-4 py-2 text-xs sm:text-sm font-semibold text-white bg-emerald-600 rounded-lg hover:bg-emerald-500 border border-emerald-400/30 disabled:opacity-50 disabled:cursor-not-allowed shrink-0 transition"
              >
                {committing && <Loader2 className="w-4 h-4 animate-spin" />}
                <span>
                  {committing
                    ? 'Committing Transaction...'
                    : `Commit ${eligibleToCommitCount} Row(s) as PENDING`}
                </span>
              </button>
            </div>
          </div>

          {/* Row Filter Bar */}
          <div className="px-5 py-3 bg-slate-950/80 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
            <span className="text-xs font-semibold text-slate-300">
              Row-Level Validation &amp; GPS Integrity Report ({filteredRows.length} shown
              {preview.rowsTruncated ? ', first 250 loaded' : ''})
            </span>
            <div className="flex items-center gap-1.5">
              {(['all', 'issues', 'valid'] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setRowFilter(tab)}
                  className={`px-2.5 py-1 text-xs font-semibold rounded-md border transition-colors ${
                    rowFilter === tab
                      ? 'bg-emerald-600 text-white border-emerald-500'
                      : 'bg-slate-900 text-slate-300 border-slate-700 hover:bg-slate-800'
                  }`}
                >
                  {tab === 'all'
                    ? 'All Rows'
                    : tab === 'issues'
                      ? 'Errors / Warnings / Dups'
                      : 'Clean Valid'}
                </button>
              ))}
            </div>
          </div>

          {/* Row Table */}
          <div className="overflow-x-auto max-h-[420px]">
            <table className="min-w-full text-left text-xs border-collapse">
              <thead className="bg-slate-950 sticky top-0 border-b border-slate-800 text-slate-400 uppercase tracking-wider font-mono text-[10px]">
                <tr>
                  <th className="py-2.5 px-4 font-bold">Row</th>
                  <th className="py-2.5 px-4 font-bold">Status</th>
                  <th className="py-2.5 px-4 font-bold">GPS</th>
                  <th className="py-2.5 px-4 font-bold">Species &amp; Site (Raw)</th>
                  <th className="py-2.5 px-4 font-bold">Validation Findings</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {filteredRows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-8 text-center text-slate-400">
                      No rows match the active filter.
                    </td>
                  </tr>
                ) : (
                  filteredRows.map((row) => {
                    const meta = ROW_STATUS_LABELS[row.rowStatus] || ROW_STATUS_LABELS.valid;
                    const raw = row.rawPayload || {};
                    const speciesVal = String(raw.species || raw.Species || raw.animal || '—');
                    const locVal = String(
                      raw.village || raw.location_name || raw.location || raw.Village || '—'
                    );
                    const latVal = String(raw.latitude || raw.lat || '—');
                    const lngVal = String(raw.longitude || raw.lng || raw.lon || '—');
                    return (
                      <tr key={row.id} className="hover:bg-slate-800/40 align-top">
                        <td className="py-2.5 px-4 font-mono text-slate-400 tabular-nums">
                          #{row.rowNumber}
                        </td>
                        <td className="py-2.5 px-4">
                          <span
                            className={`inline-block px-2 py-0.5 text-[10px] font-mono font-bold rounded border ${meta.className}`}
                          >
                            {meta.label}
                          </span>
                        </td>
                        <td className="py-2.5 px-4">
                          <div
                            className={
                              row.gpsValid
                                ? 'text-emerald-400 font-semibold'
                                : 'text-red-400 font-semibold'
                            }
                          >
                            {row.gpsValid ? 'Valid' : 'Flagged'}
                          </div>
                          <div className="text-[11px] text-slate-400 font-mono tabular-nums">
                            {latVal}, {lngVal}
                          </div>
                        </td>
                        <td className="py-2.5 px-4">
                          <div className="font-semibold text-white">{speciesVal}</div>
                          <div className="text-slate-400">{locVal}</div>
                        </td>
                        <td className="py-2.5 px-4 space-y-1">
                          {row.errors.map((e, i) => (
                            <div key={`e-${i}`} className="text-red-300">
                              Error: {e}
                            </div>
                          ))}
                          {row.warnings.map((w, i) => (
                            <div key={`w-${i}`} className="text-amber-300">
                              Warning: {w}
                            </div>
                          ))}
                          {row.gpsFlags.length > 0 && (
                            <div className="text-[11px] text-slate-400 font-mono">
                              GPS Flags: {row.gpsFlags.join(', ')}
                            </div>
                          )}
                          {row.errors.length === 0 && row.warnings.length === 0 && (
                            <span className="text-emerald-400">
                              Passed schema, GPS, and duplicate checks.
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
