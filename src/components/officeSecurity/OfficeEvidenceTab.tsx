import React, { useCallback, useEffect, useState } from 'react';
import { Download, Eye, FileArchive, RefreshCw, Trash2, X } from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  OfficeSecurityCamera,
  OfficeSecurityEvidenceItem,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import {
  canManageOfficeSecurityConfig,
  formatBytes,
} from '../../utils/officeSecurityHelpers';
import { AuthImage } from '../AuthImage';
import { AuthVideo } from '../AuthVideo';

interface OfficeEvidenceTabProps {
  currentUser: AuthenticatedUserProfile;
}

export const OfficeEvidenceTab: React.FC<OfficeEvidenceTabProps> = ({ currentUser }) => {
  const isAdmin = canManageOfficeSecurityConfig(currentUser);
  const [items, setItems] = useState<OfficeSecurityEvidenceItem[]>([]);
  const [total, setTotal] = useState(0);
  const [cameras, setCameras] = useState<OfficeSecurityCamera[]>([]);
  const [cameraFilter, setCameraFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [cleaning, setCleaning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [previewItem, setPreviewItem] = useState<OfficeSecurityEvidenceItem | null>(null);

  const loadEvidence = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [res, camList] = await Promise.all([
        apiBridge.listOfficeSecurityEvidence({
          cameraId: cameraFilter || undefined,
          evidenceType: typeFilter || undefined,
          limit: 60,
        }),
        apiBridge.listOfficeSecurityCameras(),
      ]);
      setItems(res.items);
      setTotal(res.total);
      setCameras(camList);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load evidence catalog.');
    } finally {
      setLoading(false);
    }
  }, [cameraFilter, typeFilter]);

  useEffect(() => {
    void loadEvidence();
  }, [loadEvidence]);

  const handleDownload = async (item: OfficeSecurityEvidenceItem) => {
    setBusyId(item.id);
    setError(null);
    try {
      const ext = item.contentType.includes('mp4') ? 'mp4' : 'jpg';
      await apiBridge.downloadOfficeSecurityEvidence(
        item.id,
        `wicps-offsec-${item.evidenceType}-${item.id.slice(0, 8)}.${ext}`
      );
      await loadEvidence();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to download evidence file.');
    } finally {
      setBusyId(null);
    }
  };

  const handleCleanup = async () => {
    setCleaning(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiBridge.cleanupExpiredOfficeSecurityEvidence();
      setNotice(
        `Retention cleanup completed: ${res.deletedRecords} expired record(s) removed, ${res.deletedBlobs} blob(s) deleted (${res.storageErrors} storage warning(s)).`
      );
      await loadEvidence();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Retention cleanup failed.');
    } finally {
      setCleaning(false);
    }
  };

  const getCamLabel = (id?: string | null) => {
    if (!id) return '—';
    const c = cameras.find((x) => x.id === id);
    return c ? c.cameraCode : id.slice(0, 8);
  };

  return (
    <div className="space-y-5">
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={cameraFilter}
            onChange={(e) => setCameraFilter(e.target.value)}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
          >
            <option value="">All cameras</option>
            {cameras.map((c) => (
              <option key={c.id} value={c.id}>
                {c.cameraCode} — {c.name}
              </option>
            ))}
          </select>
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
          >
            <option value="">All evidence types</option>
            <option value="snapshot">Snapshots</option>
            <option value="video_clip">Video Clips</option>
            <option value="baseline">Baselines</option>
          </select>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadEvidence()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh ({total})
          </button>
          {isAdmin && (
            <button
              type="button"
              disabled={cleaning}
              onClick={() => void handleCleanup()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-900/70 hover:bg-amber-800 border border-amber-700 text-xs font-medium text-amber-100 disabled:opacity-50"
            >
              <Trash2 className="w-3.5 h-3.5" />
              {cleaning ? 'Cleaning...' : 'Cleanup Expired'}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="bg-red-950/60 border border-red-800 rounded-xl p-3 text-xs text-red-200">
          {error}
        </div>
      )}
      {notice && (
        <div className="bg-emerald-950/60 border border-emerald-800 rounded-xl p-3 text-xs text-emerald-200">
          {notice}
        </div>
      )}

      {items.length === 0 ? (
        <div className="bg-slate-900 border border-dashed border-slate-700 rounded-2xl p-10 text-center space-y-2">
          <FileArchive className="w-6 h-6 text-slate-500 mx-auto" />
          <div className="text-sm font-semibold text-white">No Evidence Files Yet</div>
          <p className="text-xs text-slate-400">
            Event snapshots, MP4 clips, and workstation baseline captures will appear here with
            Bearer-authenticated viewing, checksums, and retention tracking.
          </p>
        </div>
      ) : (
        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-[11px] uppercase font-mono text-slate-400">
              <tr>
                <th className="px-4 py-3">Captured</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Camera</th>
                <th className="px-4 py-3">Size / SHA-256</th>
                <th className="px-4 py-3">Retention Expires</th>
                <th className="px-4 py-3">Downloads</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {items.map((item) => (
                <tr key={item.id} className="hover:bg-slate-800/40">
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                    {new Date(item.capturedAt).toLocaleString()}
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-sky-300 capitalize">
                    {item.evidenceType.replace(/_/g, ' ')}
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-300">
                    {getCamLabel(item.cameraId)}
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-400">
                    <div>{formatBytes(item.sizeBytes)}</div>
                    {item.sha256Checksum && (
                      <div className="text-[10px] text-slate-500">
                        {item.sha256Checksum.slice(0, 12)}…
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-400 whitespace-nowrap">
                    {item.retentionExpiresAt
                      ? new Date(item.retentionExpiresAt).toLocaleDateString()
                      : '—'}
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-300">
                    {item.downloadCount}
                    {item.lastDownloadedBy ? (
                      <div className="text-[10px] text-slate-500">{item.lastDownloadedBy}</div>
                    ) : null}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setPreviewItem(item)}
                        className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200"
                        title="Preview"
                      >
                        <Eye className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        disabled={busyId === item.id}
                        onClick={() => void handleDownload(item)}
                        className="p-1.5 rounded-lg bg-emerald-950/80 hover:bg-emerald-900 border border-emerald-700 text-emerald-200 disabled:opacity-50"
                        title="Download"
                      >
                        <Download className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Preview Modal */}
      {previewItem && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-2xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div className="text-sm font-semibold text-white capitalize">
                {previewItem.evidenceType.replace(/_/g, ' ')} —{' '}
                {new Date(previewItem.capturedAt).toLocaleString()}
              </div>
              <button
                type="button"
                onClick={() => setPreviewItem(null)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            {previewItem.contentType.includes('mp4') ? (
              <AuthVideo
                src={apiBridge.getOfficeSecurityEvidenceFileUrl(previewItem.id)}
                className="aspect-video"
              />
            ) : (
              <AuthImage
                src={apiBridge.getOfficeSecurityEvidenceFileUrl(previewItem.id)}
                alt="Evidence preview"
                className="w-full max-h-[60vh] object-contain rounded-xl bg-slate-950 border border-slate-800"
              />
            )}
            <div className="flex items-center justify-between text-[11px] font-mono text-slate-400">
              <span>{formatBytes(previewItem.sizeBytes)}</span>
              <button
                type="button"
                onClick={() => void handleDownload(previewItem)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-sans font-semibold"
              >
                <Download className="w-3.5 h-3.5" />
                Download File
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
