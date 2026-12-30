import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Link2,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Square,
  Trash2,
  Wifi,
  X,
} from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  AvailableCctvCamera,
  OfficeSecurityCamera,
  OfficeSecurityWorkerHealth,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import {
  canManageOfficeSecurityConfig,
  validateOfficeCameraForm,
} from '../../utils/officeSecurityHelpers';
import { AuthImage } from '../AuthImage';

interface OfficeCamerasTabProps {
  mode: 'live' | 'manage';
  currentUser: AuthenticatedUserProfile;
  onChanged?: () => void;
}

export const OfficeCamerasTab: React.FC<OfficeCamerasTabProps> = ({
  mode,
  currentUser,
  onChanged,
}) => {
  const isAdmin = canManageOfficeSecurityConfig(currentUser);
  const [cameras, setCameras] = useState<OfficeSecurityCamera[]>([]);
  const [health, setHealth] = useState<OfficeSecurityWorkerHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; tone: 'emerald' | 'amber' | 'red' } | null>(
    null
  );
  const [previewTick, setPreviewTick] = useState<number>(Date.now());
  const [busyId, setBusyId] = useState<string | null>(null);

  // Add/Edit modal state
  const [showFormModal, setShowFormModal] = useState(false);
  const [editingCam, setEditingCam] = useState<OfficeSecurityCamera | null>(null);
  const [formCode, setFormCode] = useState('');
  const [formName, setFormName] = useState('');
  const [formLocation, setFormLocation] = useState('');
  const [formBuilding, setFormBuilding] = useState('');
  const [formFloor, setFormFloor] = useState('');
  const [formArea, setFormArea] = useState('');
  const [formStreamUrl, setFormStreamUrl] = useState('');
  const [formUsername, setFormUsername] = useState('');
  const [formPassword, setFormPassword] = useState('');
  const [formConf, setFormConf] = useState('0.45');
  const [formInterval, setFormInterval] = useState('1.0');
  const [formCooldown, setFormCooldown] = useState('90');
  const [formEnabled, setFormEnabled] = useState(true);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Link Night Watch CCTV modal
  const [showLinkModal, setShowLinkModal] = useState(false);
  const [availableCctv, setAvailableCctv] = useState<AvailableCctvCamera[]>([]);
  const [linkLoading, setLinkLoading] = useState(false);
  const [selectedCctvId, setSelectedCctvId] = useState('');
  const [linkLocation, setLinkLocation] = useState('');
  const [linkArea, setLinkArea] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [cams, workerHealth] = await Promise.all([
        apiBridge.listOfficeSecurityCameras(),
        apiBridge.getOfficeSecurityWorkersHealth(),
      ]);
      setCameras(cams);
      setHealth(workerHealth);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load office cameras.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // Refresh live preview frames periodically only while on Live Cameras view
  useEffect(() => {
    if (mode !== 'live') return;
    const id = window.setInterval(() => {
      setPreviewTick(Date.now());
    }, 5000);
    return () => window.clearInterval(id);
  }, [mode]);

  const openCreateModal = () => {
    setEditingCam(null);
    setFormCode('');
    setFormName('');
    setFormLocation('');
    setFormBuilding('');
    setFormFloor('');
    setFormArea('');
    setFormStreamUrl('');
    setFormUsername('');
    setFormPassword('');
    setFormConf('0.45');
    setFormInterval('1.0');
    setFormCooldown('90');
    setFormEnabled(true);
    setFormError(null);
    setShowFormModal(true);
  };

  const openEditModal = (cam: OfficeSecurityCamera) => {
    setEditingCam(cam);
    setFormCode(cam.cameraCode);
    setFormName(cam.name);
    setFormLocation(cam.officeLocation);
    setFormBuilding(cam.building || '');
    setFormFloor(cam.floorLabel || '');
    setFormArea(cam.areaLabel || '');
    setFormStreamUrl('');
    setFormUsername('');
    setFormPassword('');
    setFormConf(String(cam.confidenceThreshold));
    setFormInterval(String(cam.frameIntervalSeconds));
    setFormCooldown(String(cam.detectionCooldownSeconds));
    setFormEnabled(cam.enabled);
    setFormError(null);
    setShowFormModal(true);
  };

  const handleSaveCamera = async (e: React.FormEvent) => {
    e.preventDefault();
    const validationErr = validateOfficeCameraForm({
      cameraCode: formCode,
      name: formName,
      officeLocation: formLocation,
      streamUrl: formStreamUrl,
      isCreate: !editingCam,
    });
    if (validationErr) {
      setFormError(validationErr);
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      if (editingCam) {
        await apiBridge.updateOfficeSecurityCamera(editingCam.id, {
          cameraCode: formCode.trim(),
          name: formName.trim(),
          officeLocation: formLocation.trim(),
          building: formBuilding.trim() || null,
          floorLabel: formFloor.trim() || null,
          areaLabel: formArea.trim() || null,
          streamUrl: formStreamUrl.trim() || undefined,
          username: formUsername.trim() ? formUsername.trim() : undefined,
          password: formPassword.trim() ? formPassword.trim() : undefined,
          enabled: formEnabled,
          confidenceThreshold: Number(formConf) || 0.45,
          frameIntervalSeconds: Number(formInterval) || 1.0,
          detectionCooldownSeconds: Number(formCooldown) || 90,
        });
        setNotice({ text: `Camera '${formName.trim()}' updated.`, tone: 'emerald' });
      } else {
        await apiBridge.createOfficeSecurityCamera({
          cameraCode: formCode.trim(),
          name: formName.trim(),
          officeLocation: formLocation.trim(),
          building: formBuilding.trim() || null,
          floorLabel: formFloor.trim() || null,
          areaLabel: formArea.trim() || null,
          streamUrl: formStreamUrl.trim(),
          username: formUsername.trim() || null,
          password: formPassword.trim() || null,
          enabled: formEnabled,
          confidenceThreshold: Number(formConf) || 0.45,
          frameIntervalSeconds: Number(formInterval) || 1.0,
          detectionCooldownSeconds: Number(formCooldown) || 90,
        });
        setNotice({ text: `Camera '${formName.trim()}' added.`, tone: 'emerald' });
      }
      setShowFormModal(false);
      await loadData();
      onChanged?.();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Unable to save camera.');
    } finally {
      setSubmitting(false);
    }
  };

  const openLinkModal = async () => {
    setShowLinkModal(true);
    setLinkLoading(true);
    setFormError(null);
    setSelectedCctvId('');
    setLinkLocation('');
    setLinkArea('');
    try {
      const list = await apiBridge.listAvailableCctvCamerasForOffice();
      setAvailableCctv(list);
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : 'Unable to list existing Night Watch CCTV cameras.'
      );
    } finally {
      setLinkLoading(false);
    }
  };

  const handleLinkSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedCctvId) {
      setFormError('Select a Night Watch CCTV camera to link.');
      return;
    }
    if (linkLocation.trim().length < 2) {
      setFormError('Enter an office location label (e.g., HQ Floor 2).');
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      await apiBridge.linkCctvCameraToOfficeSecurity({
        cctvCameraId: selectedCctvId,
        officeLocation: linkLocation.trim(),
        areaLabel: linkArea.trim() || undefined,
      });
      setShowLinkModal(false);
      setNotice({
        text: 'Linked existing Night Watch CCTV camera (encrypted credentials reused server-side).',
        tone: 'emerald',
      });
      await loadData();
      onChanged?.();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Unable to link CCTV camera.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleTestConnection = async (cam: OfficeSecurityCamera) => {
    setBusyId(cam.id);
    setNotice(null);
    try {
      const res = await apiBridge.testOfficeSecurityCameraConnection(cam.id);
      setNotice({
        text: `${cam.name}: ${res.message}`,
        tone: res.reachable ? 'emerald' : 'amber',
      });
    } catch (err) {
      setNotice({
        text: err instanceof Error ? err.message : 'Connection test failed.',
        tone: 'red',
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleWorker = async (cam: OfficeSecurityCamera) => {
    setBusyId(cam.id);
    setNotice(null);
    try {
      const res = cam.workerRunning
        ? await apiBridge.stopOfficeSecurityCameraMonitoring(cam.id)
        : await apiBridge.startOfficeSecurityCameraMonitoring(cam.id);
      setNotice({
        text: res.message,
        tone: res.duplicateStreamWarning ? 'amber' : 'emerald',
      });
      await loadData();
      onChanged?.();
    } catch (err) {
      setNotice({
        text: err instanceof Error ? err.message : 'Worker operation failed.',
        tone: 'red',
      });
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteCamera = async (cam: OfficeSecurityCamera) => {
    setBusyId(cam.id);
    setNotice(null);
    try {
      await apiBridge.deleteOfficeSecurityCamera(cam.id);
      setNotice({ text: `Camera '${cam.name}' deleted.`, tone: 'emerald' });
      await loadData();
      onChanged?.();
    } catch (err) {
      setNotice({
        text: err instanceof Error ? err.message : 'Unable to delete camera.',
        tone: 'red',
      });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-5">
      {/* Toolbar */}
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-white">
            {mode === 'live' ? 'Live Office Camera Feeds' : 'Office Camera Management'}
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Active workers: {health?.activeWorkers ?? 0} / {health?.maxActiveCameras ?? 4} · RTSP
            credentials remain encrypted server-side.
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={() => {
              setPreviewTick(Date.now());
              void loadData();
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          {isAdmin && (
            <>
              <button
                type="button"
                onClick={() => void openLinkModal()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-sky-900/60 hover:bg-sky-800/70 border border-sky-700/70 text-xs font-medium text-sky-100 transition"
              >
                <Link2 className="w-3.5 h-3.5" />
                Link Night Watch Camera
              </button>
              <button
                type="button"
                onClick={openCreateModal}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white transition"
              >
                <Plus className="w-3.5 h-3.5" />
                Add RTSP Camera
              </button>
            </>
          )}
        </div>
      </div>

      {notice && (
        <div
          className={`rounded-xl border p-3 text-xs flex items-center justify-between gap-2 ${
            notice.tone === 'emerald'
              ? 'bg-emerald-950/60 border-emerald-800 text-emerald-200'
              : notice.tone === 'amber'
              ? 'bg-amber-950/60 border-amber-800 text-amber-200'
              : 'bg-red-950/60 border-red-800 text-red-200'
          }`}
        >
          <span>{notice.text}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="opacity-80 hover:opacity-100"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {error && (
        <div className="bg-red-950/60 border border-red-800/70 rounded-xl p-4 text-xs text-red-200">
          {error}
        </div>
      )}

      {/* Empty State */}
      {!loading && cameras.length === 0 && (
        <div className="bg-slate-900 border border-dashed border-slate-700 rounded-2xl p-10 text-center space-y-2">
          <div className="text-sm font-semibold text-white">No Office Security Cameras Yet</div>
          <p className="text-xs text-slate-400 max-w-md mx-auto">
            Add a dedicated RTSP/RTSPS office camera or link an existing camera from Night Watch
            Live CCTV monitoring to begin previewing and intrusion analysis.
          </p>
        </div>
      )}

      {/* Live Preview Grid */}
      {mode === 'live' && cameras.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {cameras.map((cam) => {
            const previewUrl = apiBridge.getOfficeSecurityCameraPreviewUrl(cam.id, previewTick);
            return (
              <div
                key={cam.id}
                className="bg-slate-900 border border-slate-800/80 rounded-2xl overflow-hidden"
              >
                <div className="relative aspect-video bg-slate-950">
                  {cam.hasPreview || cam.workerRunning ? (
                    <AuthImage
                      src={previewUrl}
                      alt={`${cam.name} live preview`}
                      className="w-full h-full object-cover"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-xs text-slate-500 font-mono px-4 text-center">
                      No frame yet — start monitoring to pull live RTSP preview
                    </div>
                  )}
                  <span
                    className={`absolute top-2.5 left-2.5 text-[10px] font-mono px-2 py-0.5 rounded border ${
                      cam.connectionStatus === 'online'
                        ? 'bg-emerald-950/90 text-emerald-300 border-emerald-700'
                        : cam.connectionStatus === 'reconnecting'
                        ? 'bg-amber-950/90 text-amber-300 border-amber-700'
                        : 'bg-slate-900/90 text-slate-300 border-slate-700'
                    }`}
                  >
                    {cam.connectionStatus}
                  </span>
                  {cam.duplicateStreamWarning && (
                    <span className="absolute top-2.5 right-2.5 inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-amber-950/90 text-amber-200 border border-amber-700">
                      <AlertTriangle className="w-3 h-3" />
                      Shared with Night Watch
                    </span>
                  )}
                </div>
                <div className="p-4 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-white truncate">{cam.name}</div>
                    <div className="text-[11px] text-slate-400 font-mono truncate">
                      {cam.cameraCode} · {cam.officeLocation}
                    </div>
                  </div>
                  {isAdmin && (
                    <button
                      type="button"
                      disabled={busyId === cam.id}
                      onClick={() => void handleToggleWorker(cam)}
                      className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition disabled:opacity-50 ${
                        cam.workerRunning
                          ? 'bg-red-900/70 hover:bg-red-800 border border-red-700 text-red-100'
                          : 'bg-emerald-600 hover:bg-emerald-500 text-white'
                      }`}
                    >
                      {busyId === cam.id ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : cam.workerRunning ? (
                        <Square className="w-3.5 h-3.5" />
                      ) : (
                        <Play className="w-3.5 h-3.5" />
                      )}
                      {cam.workerRunning ? 'Stop' : 'Start'}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Camera Management Table */}
      {mode === 'manage' && cameras.length > 0 && (
        <div className="bg-slate-900 border border-slate-800/80 rounded-2xl overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-[11px] uppercase font-mono text-slate-400">
              <tr>
                <th className="px-4 py-3">Camera</th>
                <th className="px-4 py-3">Location</th>
                <th className="px-4 py-3">Stream Hint</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Thresholds</th>
                {isAdmin && <th className="px-4 py-3 text-right">Actions</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {cameras.map((cam) => (
                <tr key={cam.id} className="hover:bg-slate-800/40">
                  <td className="px-4 py-3">
                    <div className="font-semibold text-white">{cam.name}</div>
                    <div className="text-[11px] font-mono text-slate-400 flex items-center gap-1.5">
                      <span>{cam.cameraCode}</span>
                      {cam.linkedCctvCameraId && (
                        <span className="text-sky-400">· Linked</span>
                      )}
                      {cam.duplicateStreamWarning && (
                        <span className="text-amber-300">· NW Active</span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-slate-300">
                    <div>{cam.officeLocation}</div>
                    <div className="text-[11px] text-slate-500">
                      {[cam.building, cam.floorLabel, cam.areaLabel].filter(Boolean).join(' · ') ||
                        '—'}
                    </div>
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-400">
                    {cam.maskedStreamHint}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-col gap-1">
                      <span
                        className={`inline-block w-fit text-[10px] font-mono px-2 py-0.5 rounded border ${
                          cam.connectionStatus === 'online'
                            ? 'bg-emerald-950/70 text-emerald-300 border-emerald-800'
                            : 'bg-slate-800 text-slate-300 border-slate-700'
                        }`}
                      >
                        {cam.connectionStatus} / {cam.workerStatus}
                      </span>
                      {!cam.enabled && (
                        <span className="text-[10px] font-mono text-amber-300">Disabled</span>
                      )}
                      {cam.lastError && (
                        <span className="text-[10px] text-red-300 max-w-[200px] truncate">
                          {cam.lastError}
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 font-mono text-[11px] text-slate-400">
                    conf {cam.confidenceThreshold} · {cam.frameIntervalSeconds}s · cd{' '}
                    {cam.detectionCooldownSeconds}s
                  </td>
                  {isAdmin && (
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1.5">
                        <button
                          type="button"
                          title="Test RTSP connection"
                          disabled={busyId === cam.id}
                          onClick={() => void handleTestConnection(cam)}
                          className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-sky-300 border border-slate-700 disabled:opacity-50"
                        >
                          <Wifi className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          title={cam.workerRunning ? 'Stop monitoring' : 'Start monitoring'}
                          disabled={busyId === cam.id}
                          onClick={() => void handleToggleWorker(cam)}
                          className={`p-1.5 rounded-lg border disabled:opacity-50 ${
                            cam.workerRunning
                              ? 'bg-red-950/80 hover:bg-red-900 border-red-700 text-red-200'
                              : 'bg-emerald-950/80 hover:bg-emerald-900 border-emerald-700 text-emerald-200'
                          }`}
                        >
                          {cam.workerRunning ? (
                            <Square className="w-3.5 h-3.5" />
                          ) : (
                            <Play className="w-3.5 h-3.5" />
                          )}
                        </button>
                        <button
                          type="button"
                          title="Edit camera"
                          onClick={() => openEditModal(cam)}
                          className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
                        >
                          <Pencil className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          title="Delete camera"
                          disabled={busyId === cam.id}
                          onClick={() => void handleDeleteCamera(cam)}
                          className="p-1.5 rounded-lg bg-slate-800 hover:bg-red-950 text-red-300 border border-slate-700 disabled:opacity-50"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Add / Edit Camera Modal */}
      {showFormModal && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <form
            onSubmit={handleSaveCamera}
            className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-lg p-5 space-y-4 max-h-[90vh] overflow-y-auto"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">
                {editingCam ? `Edit Camera — ${editingCam.cameraCode}` : 'Add Office RTSP Camera'}
              </h3>
              <button
                type="button"
                onClick={() => setShowFormModal(false)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {formError && (
              <div className="text-xs text-red-200 bg-red-950/70 border border-red-800 rounded-lg p-2.5">
                {formError}
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <label className="space-y-1">
                <span className="text-slate-400">Camera Code *</span>
                <input
                  value={formCode}
                  onChange={(e) => setFormCode(e.target.value)}
                  placeholder="OFF-ENTRANCE-01"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Name *</span>
                <input
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                  placeholder="Main Entrance Cam"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1 sm:col-span-2">
                <span className="text-slate-400">Office Location *</span>
                <input
                  value={formLocation}
                  onChange={(e) => setFormLocation(e.target.value)}
                  placeholder="Head Office — Floor 2"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Building</span>
                <input
                  value={formBuilding}
                  onChange={(e) => setFormBuilding(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Floor / Area</span>
                <input
                  value={formArea}
                  onChange={(e) => setFormArea(e.target.value)}
                  placeholder="Workstation Bay A"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1 sm:col-span-2">
                <span className="text-slate-400">
                  RTSP Stream URL {editingCam ? '(leave blank to keep existing)' : '*'}
                </span>
                <input
                  value={formStreamUrl}
                  onChange={(e) => setFormStreamUrl(e.target.value)}
                  placeholder="rtsp://192.168.1.50:554/stream1"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Username (optional)</span>
                <input
                  value={formUsername}
                  onChange={(e) => setFormUsername(e.target.value)}
                  autoComplete="off"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Password (optional)</span>
                <input
                  type="password"
                  value={formPassword}
                  onChange={(e) => setFormPassword(e.target.value)}
                  autoComplete="new-password"
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Confidence Threshold</span>
                <input
                  type="number"
                  step="0.05"
                  min="0.05"
                  max="0.99"
                  value={formConf}
                  onChange={(e) => setFormConf(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Frame Interval (s)</span>
                <input
                  type="number"
                  step="0.25"
                  min="0.25"
                  max="30"
                  value={formInterval}
                  onChange={(e) => setFormInterval(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
                />
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Cooldown (s)</span>
                <input
                  type="number"
                  min="5"
                  max="3600"
                  value={formCooldown}
                  onChange={(e) => setFormCooldown(e.target.value)}
                  className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
                />
              </label>
              <label className="flex items-center gap-2 pt-5">
                <input
                  type="checkbox"
                  checked={formEnabled}
                  onChange={(e) => setFormEnabled(e.target.checked)}
                />
                <span className="text-slate-300">Camera enabled</span>
              </label>
            </div>
            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowFormModal(false)}
                className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white disabled:opacity-50"
              >
                {submitting ? 'Saving...' : editingCam ? 'Save Changes' : 'Create Camera'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Link Existing Night Watch CCTV Camera Modal */}
      {showLinkModal && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <form
            onSubmit={handleLinkSubmit}
            className="bg-slate-900 border border-slate-700 rounded-2xl w-full max-w-lg p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">Link Existing Night Watch Camera</h3>
              <button
                type="button"
                onClick={() => setShowLinkModal(false)}
                className="text-slate-400 hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-slate-400">
              Reuses the encrypted RTSP configuration from Night Watch without modifying Night
              Watch or exposing camera credentials.
            </p>
            {formError && (
              <div className="text-xs text-red-200 bg-red-950/70 border border-red-800 rounded-lg p-2.5">
                {formError}
              </div>
            )}
            {linkLoading ? (
              <div className="py-6 flex justify-center text-slate-400">
                <Loader2 className="w-5 h-5 animate-spin" />
              </div>
            ) : availableCctv.length === 0 ? (
              <div className="text-xs text-slate-400 border border-dashed border-slate-700 rounded-xl p-4 text-center">
                No Night Watch CCTV cameras exist yet. Add one directly via &quot;Add RTSP
                Camera&quot;.
              </div>
            ) : (
              <div className="space-y-3 text-xs">
                <label className="space-y-1 block">
                  <span className="text-slate-400">Select Night Watch Camera *</span>
                  <select
                    value={selectedCctvId}
                    onChange={(e) => setSelectedCctvId(e.target.value)}
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                  >
                    <option value="">Choose a camera...</option>
                    {availableCctv.map((c) => (
                      <option
                        key={c.id}
                        value={c.id}
                        disabled={Boolean(c.alreadyLinkedOfficeCameraId)}
                      >
                        {c.cameraCode} — {c.name}
                        {c.alreadyLinkedOfficeCameraId ? ' (already linked)' : ''}
                        {c.duplicateStreamWarning ? ' [NW worker active]' : ''}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1 block">
                  <span className="text-slate-400">Office Location *</span>
                  <input
                    value={linkLocation}
                    onChange={(e) => setLinkLocation(e.target.value)}
                    placeholder="HQ Office — Wing A"
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                  />
                </label>
                <label className="space-y-1 block">
                  <span className="text-slate-400">Area Label (optional)</span>
                  <input
                    value={linkArea}
                    onChange={(e) => setLinkArea(e.target.value)}
                    placeholder="Laptop Desks"
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                  />
                </label>
              </div>
            )}
            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowLinkModal(false)}
                className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting || availableCctv.length === 0}
                className="px-4 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-semibold text-white disabled:opacity-50"
              >
                {submitting ? 'Linking...' : 'Link Camera'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
