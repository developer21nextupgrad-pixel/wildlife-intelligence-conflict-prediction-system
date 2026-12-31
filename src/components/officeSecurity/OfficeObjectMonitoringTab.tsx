import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Camera, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  ObjectDetectorCatalogItem,
  OfficeSecurityCamera,
  OfficeSecurityObjectConfig,
  OfficeSecurityZone,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import { canManageOfficeSecurityConfig } from '../../utils/officeSecurityHelpers';

interface OfficeObjectMonitoringTabProps {
  currentUser: AuthenticatedUserProfile;
  onChanged?: () => void;
}

export const OfficeObjectMonitoringTab: React.FC<OfficeObjectMonitoringTabProps> = ({
  currentUser,
  onChanged,
}) => {
  const isAdmin = canManageOfficeSecurityConfig(currentUser);
  const [cameras, setCameras] = useState<OfficeSecurityCamera[]>([]);
  const [zones, setZones] = useState<OfficeSecurityZone[]>([]);
  const [detectors, setDetectors] = useState<ObjectDetectorCatalogItem[]>([]);
  const [configs, setConfigs] = useState<OfficeSecurityObjectConfig[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create form state
  const [cameraId, setCameraId] = useState('');
  const [zoneId, setZoneId] = useState('');
  const [label, setLabel] = useState('');
  const [objectType, setObjectType] = useState('laptop');
  const [expectedCount, setExpectedCount] = useState('1');
  const [detectorBackend, setDetectorBackend] = useState('baseline_diff_heuristic');
  const [threshold, setThreshold] = useState('0.72');
  const [confirmFrames, setConfirmFrames] = useState('3');
  const [confirmSeconds, setConfirmSeconds] = useState('15');
  const [saving, setSaving] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [cams, allZones, dets, cfgs] = await Promise.all([
        apiBridge.listOfficeSecurityCameras(),
        apiBridge.listOfficeSecurityZones(),
        apiBridge.listOfficeObjectDetectors(),
        apiBridge.listOfficeObjectConfigs(),
      ]);
      setCameras(cams);
      setZones(allZones);
      setDetectors(dets);
      setConfigs(cfgs);
      setCameraId((prev) => prev || (cams[0]?.id ?? ''));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load object monitoring settings.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const cameraZones = useMemo(
    () => zones.filter((z) => z.cameraId === cameraId),
    [zones, cameraId]
  );
  useEffect(() => {
    if (!cameraZones.some((z) => z.id === zoneId)) {
      setZoneId(cameraZones[0]?.id ?? '');
    }
  }, [cameraZones, zoneId]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cameraId || !zoneId) {
      setError('Select both a camera and a zone belonging to that camera.');
      return;
    }
    if (label.trim().length < 2) {
      setError('Label must be at least 2 characters.');
      return;
    }
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      await apiBridge.createOfficeObjectConfig({
        cameraId,
        zoneId,
        label: label.trim(),
        objectType: objectType.trim().toLowerCase() || 'laptop',
        expectedCount: Math.max(1, Number(expectedCount) || 1),
        detectorBackend,
        baselinePresentThreshold: Number(threshold) || 0.72,
        minBrightness: 25,
        minBlurScore: 15,
        confirmationFrames: Math.max(1, Number(confirmFrames) || 3),
        confirmationSeconds: Math.max(1, Number(confirmSeconds) || 15),
        enabled: true,
      });
      setLabel('');
      setNotice('Workstation object monitor created. Capture a baseline once the camera is live.');
      await loadData();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to create configuration.');
    } finally {
      setSaving(false);
    }
  };

  const handleCaptureBaseline = async (cfg: OfficeSecurityObjectConfig) => {
    setBusyId(cfg.id);
    setError(null);
    setNotice(null);
    try {
      const res = await apiBridge.captureOfficeObjectBaseline(cfg.id);
      if (res.captured) {
        setNotice(`${cfg.label}: ${res.message}`);
      } else {
        setError(`${cfg.label}: ${res.message}`);
      }
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Baseline capture failed.');
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (cfg: OfficeSecurityObjectConfig) => {
    setBusyId(cfg.id);
    setError(null);
    setNotice(null);
    try {
      await apiBridge.deleteOfficeObjectConfig(cfg.id);
      setNotice(`Removed monitor '${cfg.label}'.`);
      await loadData();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete configuration.');
    } finally {
      setBusyId(null);
    }
  };

  const getCamName = (id: string) => cameras.find((c) => c.id === id)?.name || id.slice(0, 8);
  const getZoneName = (id: string) => zones.find((z) => z.id === id)?.name || id.slice(0, 8);

  return (
    <div className="space-y-5">
      {/* Honest Capability Banner */}
      <div className="bg-amber-950/40 border border-amber-800/70 rounded-2xl p-4 flex items-start gap-3">
        <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
        <div className="space-y-1 text-xs">
          <div className="font-semibold text-amber-200">
            Heuristic Baseline Change Detection vs. Verified Laptop-Class ML Detection
          </div>
          <p className="text-amber-100/80">
            WICPS currently bundles MegaDetector v5a + Google SpeciesNet, which do{' '}
            <strong>not</strong> classify laptops. The built-in{' '}
            <code className="font-mono">baseline_diff_heuristic</code> analyzer detects sustained
            visual changes against a captured workstation baseline while suppressing false alarms
            during person occlusion, darkness, or blur. Alerts are always labeled{' '}
            <strong>possible laptop removal</strong> (never verified theft). External COCO/YOLO
            detectors can plug in via <code className="font-mono">register_object_detector()</code>.
          </p>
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

      {/* Detector Catalog */}
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-2.5">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-white">Registered Detector Backends</h3>
          <button
            type="button"
            onClick={() => void loadData()}
            className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          {detectors.map((d) => (
            <div
              key={d.backend}
              className="p-3 rounded-xl bg-slate-950 border border-slate-800 space-y-1 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono font-semibold text-white">{d.backend}</span>
                <span
                  className={`text-[10px] font-mono px-2 py-0.5 rounded border ${
                    d.classVerified
                      ? 'bg-emerald-950/80 text-emerald-300 border-emerald-700'
                      : 'bg-amber-950/80 text-amber-300 border-amber-700'
                  }`}
                >
                  {d.classVerified ? 'class verified' : 'heuristic'}
                </span>
              </div>
              <div className="text-[11px] text-slate-400">{d.description}</div>
            </div>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        {/* Create Form */}
        {isAdmin && (
          <form
            onSubmit={handleCreate}
            className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-3 text-xs h-fit"
          >
            <h3 className="text-sm font-semibold text-white">Add Workstation Monitor</h3>
            <label className="space-y-1 block">
              <span className="text-slate-400">Camera *</span>
              <select
                value={cameraId}
                onChange={(e) => setCameraId(e.target.value)}
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
              >
                <option value="">Select camera...</option>
                {cameras.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.cameraCode} — {c.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 block">
              <span className="text-slate-400">Zone *</span>
              <select
                value={zoneId}
                onChange={(e) => setZoneId(e.target.value)}
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
              >
                <option value="">Select zone...</option>
                {cameraZones.map((z) => (
                  <option key={z.id} value={z.id}>
                    {z.name} ({z.zoneType})
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 block">
              <span className="text-slate-400">Monitor Label *</span>
              <input
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="Desk 1–6 Laptops"
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1 block">
                <span className="text-slate-400">Object Type</span>
                <input
                  value={objectType}
                  onChange={(e) => setObjectType(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-2 text-white"
                />
              </label>
              <label className="space-y-1 block">
                <span className="text-slate-400">Expected Count</span>
                <input
                  type="number"
                  min="1"
                  max="50"
                  value={expectedCount}
                  onChange={(e) => setExpectedCount(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-2 text-white font-mono"
                />
              </label>
            </div>
            <label className="space-y-1 block">
              <span className="text-slate-400">Detector Backend</span>
              <select
                value={detectorBackend}
                onChange={(e) => setDetectorBackend(e.target.value)}
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
              >
                {detectors.map((d) => (
                  <option key={d.backend} value={d.backend}>
                    {d.backend}
                  </option>
                ))}
              </select>
            </label>
            <div className="grid grid-cols-3 gap-2">
              <label className="space-y-1 block">
                <span className="text-slate-400">Sim. Thr</span>
                <input
                  type="number"
                  step="0.02"
                  min="0.1"
                  max="0.99"
                  value={threshold}
                  onChange={(e) => setThreshold(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2 py-2 text-white font-mono"
                />
              </label>
              <label className="space-y-1 block">
                <span className="text-slate-400">Frames</span>
                <input
                  type="number"
                  min="1"
                  max="60"
                  value={confirmFrames}
                  onChange={(e) => setConfirmFrames(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2 py-2 text-white font-mono"
                />
              </label>
              <label className="space-y-1 block">
                <span className="text-slate-400">Sec</span>
                <input
                  type="number"
                  min="1"
                  max="600"
                  value={confirmSeconds}
                  onChange={(e) => setConfirmSeconds(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2 py-2 text-white font-mono"
                />
              </label>
            </div>
            <button
              type="submit"
              disabled={saving}
              className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
            >
              <Plus className="w-3.5 h-3.5" />
              {saving ? 'Adding...' : 'Add Monitor'}
            </button>
          </form>
        )}

        {/* Active Monitors List */}
        <div
          className={`${
            isAdmin ? 'xl:col-span-2' : 'xl:col-span-3'
          } bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-3`}
        >
          <h3 className="text-sm font-semibold text-white">
            Configured Workstation Monitors ({configs.length})
          </h3>
          {configs.length === 0 ? (
            <div className="text-xs text-slate-400 border border-dashed border-slate-800 rounded-xl p-8 text-center">
              No workstation object monitors configured yet. Create a workstation zone first, then
              attach a monitor and capture its baseline snapshot.
            </div>
          ) : (
            <div className="space-y-3">
              {configs.map((cfg) => (
                <div
                  key={cfg.id}
                  className="p-4 rounded-xl bg-slate-950/80 border border-slate-800 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3"
                >
                  <div className="space-y-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-sm font-semibold text-white">{cfg.label}</span>
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded border bg-slate-800 text-sky-300 border-slate-700">
                        {cfg.currentStatus}
                      </span>
                      <span className="text-[10px] font-mono text-slate-400">
                        {cfg.detectorBackend}
                      </span>
                    </div>
                    <div className="text-[11px] font-mono text-slate-400">
                      {getCamName(cfg.cameraId)} · Zone: {getZoneName(cfg.zoneId)} · Expected:{' '}
                      {cfg.expectedCount} {cfg.objectType}(s) · Baseline:{' '}
                      {cfg.baselineCapturedAt
                        ? new Date(cfg.baselineCapturedAt).toLocaleString()
                        : 'not captured'}
                    </div>
                    {cfg.lastTransitionReason && (
                      <div className="text-[11px] text-slate-300">{cfg.lastTransitionReason}</div>
                    )}
                  </div>
                  {isAdmin && (
                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        type="button"
                        disabled={busyId === cfg.id}
                        onClick={() => void handleCaptureBaseline(cfg)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-medium text-white disabled:opacity-50"
                      >
                        <Camera className="w-3.5 h-3.5" />
                        Capture Baseline
                      </button>
                      <button
                        type="button"
                        disabled={busyId === cfg.id}
                        onClick={() => void handleDelete(cfg)}
                        className="p-1.5 rounded-lg bg-slate-800 hover:bg-red-950 text-red-300 border border-slate-700"
                        title="Delete monitor"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
