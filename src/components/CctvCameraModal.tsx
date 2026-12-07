import React, { useEffect, useState } from 'react';
import {
  CctvCameraCreateInput,
  CctvCameraRecord,
  CctvCameraUpdateInput,
  VillageRiskProfile,
} from '../types';
import { CctvCameraFormValues, validateCctvCameraForm } from '../utils/cctvHelpers';
import { AlertTriangle, Camera, Loader2, Lock, MapPin, ShieldCheck, X } from 'lucide-react';

interface CctvCameraModalProps {
  isOpen: boolean;
  editingCamera: CctvCameraRecord | null;
  villages: VillageRiskProfile[];
  onClose: () => void;
  onSubmitCreate: (payload: CctvCameraCreateInput) => Promise<void>;
  onSubmitUpdate: (cameraId: string, payload: CctvCameraUpdateInput) => Promise<void>;
}

const DEFAULT_FORM: CctvCameraFormValues = {
  cameraCode: '',
  name: '',
  locationName: '',
  forestRange: 'Bandipur',
  district: 'Chamarajanagar',
  villageId: '',
  latitude: '11.6643',
  longitude: '76.6291',
  rtspUrl: '',
  streamUsername: '',
  streamPassword: '',
  enabled: true,
  confidenceThreshold: '0.45',
  frameIntervalSeconds: '1.0',
  inputWidth: '640',
  detectionCooldownSeconds: '45',
  reconnectIntervalSeconds: '10',
  countryCode: 'IND',
};

export const CctvCameraModal: React.FC<CctvCameraModalProps> = ({
  isOpen,
  editingCamera,
  villages,
  onClose,
  onSubmitCreate,
  onSubmitUpdate,
}) => {
  const isEdit = Boolean(editingCamera);
  const [form, setForm] = useState<CctvCameraFormValues>(DEFAULT_FORM);
  const [clearCredentials, setClearCredentials] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState<boolean>(false);

  useEffect(() => {
    if (!isOpen) return;
    setError(null);
    setClearCredentials(false);
    if (editingCamera) {
      setForm({
        cameraCode: editingCamera.cameraCode,
        name: editingCamera.name,
        locationName: editingCamera.locationName,
        forestRange: editingCamera.forestRange,
        district: editingCamera.district,
        villageId: editingCamera.villageId || '',
        latitude: String(editingCamera.latitude),
        longitude: String(editingCamera.longitude),
        // Write-only: never pre-populated from API
        rtspUrl: '',
        streamUsername: '',
        streamPassword: '',
        enabled: editingCamera.enabled,
        confidenceThreshold: String(editingCamera.confidenceThreshold),
        frameIntervalSeconds: String(editingCamera.frameIntervalSeconds),
        inputWidth: String(editingCamera.inputWidth),
        detectionCooldownSeconds: String(editingCamera.detectionCooldownSeconds),
        reconnectIntervalSeconds: String(editingCamera.reconnectIntervalSeconds),
        countryCode: editingCamera.countryCode || 'IND',
      });
    } else {
      setForm(DEFAULT_FORM);
    }
  }, [isOpen, editingCamera]);

  if (!isOpen) return null;

  const handleVillageChange = (selectedVillageId: string) => {
    const match = villages.find((v) => v.id === selectedVillageId);
    setForm((prev) => ({
      ...prev,
      villageId: selectedVillageId,
      forestRange: match?.forestRange || prev.forestRange,
      district: match?.district || prev.district,
      latitude: match ? String(match.coordinates[0]) : prev.latitude,
      longitude: match ? String(match.coordinates[1]) : prev.longitude,
    }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const check = validateCctvCameraForm(form, { isEdit });
    if (!check.valid) {
      setError(check.error || 'Please check the camera configuration fields.');
      return;
    }

    setIsSaving(true);
    try {
      if (isEdit && editingCamera) {
        await onSubmitUpdate(editingCamera.id, {
          name: form.name.trim(),
          locationName: form.locationName.trim(),
          forestRange: form.forestRange.trim(),
          district: form.district.trim(),
          villageId: form.villageId || null,
          latitude: Number(form.latitude),
          longitude: Number(form.longitude),
          rtspUrl: form.rtspUrl.trim() || undefined,
          streamUsername: form.streamUsername.trim() || undefined,
          streamPassword: form.streamPassword || undefined,
          clearCredentials,
          enabled: form.enabled,
          confidenceThreshold: Number(form.confidenceThreshold),
          frameIntervalSeconds: Number(form.frameIntervalSeconds),
          inputWidth: Number(form.inputWidth),
          detectionCooldownSeconds: Number(form.detectionCooldownSeconds),
          reconnectIntervalSeconds: Number(form.reconnectIntervalSeconds),
          countryCode: form.countryCode.trim(),
        });
      } else {
        await onSubmitCreate({
          cameraCode: form.cameraCode.trim(),
          name: form.name.trim(),
          locationName: form.locationName.trim(),
          forestRange: form.forestRange.trim(),
          district: form.district.trim(),
          villageId: form.villageId || null,
          latitude: Number(form.latitude),
          longitude: Number(form.longitude),
          rtspUrl: form.rtspUrl.trim(),
          streamUsername: form.streamUsername.trim() || undefined,
          streamPassword: form.streamPassword || undefined,
          enabled: form.enabled,
          confidenceThreshold: Number(form.confidenceThreshold),
          frameIntervalSeconds: Number(form.frameIntervalSeconds),
          inputWidth: Number(form.inputWidth),
          detectionCooldownSeconds: Number(form.detectionCooldownSeconds),
          reconnectIntervalSeconds: Number(form.reconnectIntervalSeconds),
          countryCode: form.countryCode.trim() || undefined,
        });
      }
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save CCTV camera configuration.');
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="cctv-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-sm p-4 overflow-y-auto"
    >
      <div className="w-full max-w-2xl bg-slate-900 border border-slate-700 rounded-2xl shadow-2xl overflow-hidden my-auto max-h-[92vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-800 bg-slate-950/60">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-emerald-600/20 border border-emerald-500/40 flex items-center justify-center text-emerald-400">
              <Camera className="w-4 h-4" />
            </div>
            <div>
              <h2 id="cctv-modal-title" className="text-sm font-bold text-white">
                {isEdit ? `Edit CCTV Camera (${editingCamera?.cameraCode})` : 'Register Live CCTV / IP Camera'}
              </h2>
              <p className="text-[11px] text-slate-400">
                RTSP URLs and credentials are encrypted at rest and never returned to the browser.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close camera configuration modal"
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Form Body */}
        <form onSubmit={handleSubmit} noValidate className="p-5 space-y-4 overflow-y-auto">
          {error && (
            <div className="flex items-start gap-2 p-3 rounded-xl bg-red-950/60 border border-red-700/70 text-xs text-red-200">
              <AlertTriangle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {/* Identity & Location */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label htmlFor="cctv-camera-code" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Unique Camera ID *
              </label>
              <input
                id="cctv-camera-code"
                type="text"
                value={form.cameraCode}
                disabled={isEdit}
                onChange={(e) => setForm({ ...form, cameraCode: e.target.value })}
                placeholder="e.g. CCTV-BP-01"
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white placeholder-slate-500 disabled:opacity-60 focus:outline-none focus:border-emerald-500"
                required={!isEdit}
              />
            </div>

            <div>
              <label htmlFor="cctv-camera-name" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Camera Name *
              </label>
              <input
                id="cctv-camera-name"
                type="text"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="e.g. Mangala East Waterhole Gate"
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                required
              />
            </div>

            <div>
              <label htmlFor="cctv-location-name" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Camera Location *
              </label>
              <input
                id="cctv-location-name"
                type="text"
                value={form.locationName}
                onChange={(e) => setForm({ ...form, locationName: e.target.value })}
                placeholder="e.g. Mangala Boundary Solar Gate 2"
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                required
              />
            </div>

            <div>
              <label htmlFor="cctv-village" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Nearby Village (Optional — Auto-fills GPS)
              </label>
              <select
                id="cctv-village"
                value={form.villageId}
                onChange={(e) => handleVillageChange(e.target.value)}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-emerald-500"
              >
                <option value="">None / Forest Core Area</option>
                {villages.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name} ({v.forestRange})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="cctv-forest-range" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Forest Range *
              </label>
              <input
                id="cctv-forest-range"
                type="text"
                value={form.forestRange}
                onChange={(e) => setForm({ ...form, forestRange: e.target.value })}
                placeholder="e.g. Bandipur"
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-emerald-500"
                required
              />
            </div>

            <div>
              <label htmlFor="cctv-district" className="block text-[11px] font-semibold text-slate-300 mb-1">
                District *
              </label>
              <input
                id="cctv-district"
                type="text"
                value={form.district}
                onChange={(e) => setForm({ ...form, district: e.target.value })}
                placeholder="e.g. Chamarajanagar"
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-emerald-500"
                required
              />
            </div>

            <div>
              <label htmlFor="cctv-latitude" className="block text-[11px] font-semibold text-slate-300 mb-1">
                <span className="inline-flex items-center gap-1">
                  <MapPin className="w-3 h-3 text-emerald-400" /> Latitude *
                </span>
              </label>
              <input
                id="cctv-latitude"
                type="number"
                step="0.000001"
                value={form.latitude}
                onChange={(e) => setForm({ ...form, latitude: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
                required
              />
            </div>

            <div>
              <label htmlFor="cctv-longitude" className="block text-[11px] font-semibold text-slate-300 mb-1">
                <span className="inline-flex items-center gap-1">
                  <MapPin className="w-3 h-3 text-emerald-400" /> Longitude *
                </span>
              </label>
              <input
                id="cctv-longitude"
                type="number"
                step="0.000001"
                value={form.longitude}
                onChange={(e) => setForm({ ...form, longitude: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
                required
              />
            </div>
          </div>

          {/* Secure RTSP Stream Configuration */}
          <div className="p-3.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-300">
                <Lock className="w-3.5 h-3.5" />
                <span>Encrypted RTSP / IP Stream Configuration</span>
              </div>
              {isEdit && editingCamera && (
                <span className="text-[10px] font-mono text-slate-400">
                  Saved: {editingCamera.maskedStreamHint}
                </span>
              )}
            </div>

            <div>
              <label htmlFor="cctv-rtsp-url" className="block text-[11px] font-semibold text-slate-300 mb-1">
                RTSP / RTSPS Stream URL {isEdit ? '(Leave blank to keep existing)' : '*'}
              </label>
              <input
                id="cctv-rtsp-url"
                type="text"
                autoComplete="off"
                value={form.rtspUrl}
                onChange={(e) => setForm({ ...form, rtspUrl: e.target.value })}
                placeholder={
                  isEdit
                    ? 'Leave blank to preserve encrypted stream URL'
                    : 'rtsp://camera-host:554/Streaming/Channels/101'
                }
                className="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-white font-mono placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                required={!isEdit}
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="cctv-stream-user" className="block text-[11px] font-semibold text-slate-300 mb-1">
                  Stream Username (Optional)
                </label>
                <input
                  id="cctv-stream-user"
                  type="text"
                  autoComplete="off"
                  value={form.streamUsername}
                  onChange={(e) => setForm({ ...form, streamUsername: e.target.value })}
                  placeholder={isEdit ? 'Leave blank to keep current' : 'Camera RTSP username'}
                  className="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label htmlFor="cctv-stream-pass" className="block text-[11px] font-semibold text-slate-300 mb-1">
                  Stream Password (Optional)
                </label>
                <input
                  id="cctv-stream-pass"
                  type="password"
                  autoComplete="new-password"
                  value={form.streamPassword}
                  onChange={(e) => setForm({ ...form, streamPassword: e.target.value })}
                  placeholder={isEdit ? 'Leave blank to keep current' : 'Encrypted at rest'}
                  className="w-full px-3 py-2 rounded-xl bg-slate-900 border border-slate-700 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
                />
              </div>
            </div>

            {isEdit && editingCamera?.hasCredentials && (
              <label className="inline-flex items-center gap-2 text-[11px] text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={clearCredentials}
                  onChange={(e) => setClearCredentials(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-emerald-500"
                />
                <span>Clear stored camera stream credentials</span>
              </label>
            )}
          </div>

          {/* Real-Time Detection & Reconnection Settings */}
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
            <div>
              <label htmlFor="cctv-conf" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Confidence Threshold
              </label>
              <input
                id="cctv-conf"
                type="number"
                step="0.05"
                min="0.05"
                max="0.99"
                value={form.confidenceThreshold}
                onChange={(e) => setForm({ ...form, confidenceThreshold: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label htmlFor="cctv-interval" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Frame Interval (sec)
              </label>
              <input
                id="cctv-interval"
                type="number"
                step="0.25"
                min="0.25"
                max="30"
                value={form.frameIntervalSeconds}
                onChange={(e) => setForm({ ...form, frameIntervalSeconds: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label htmlFor="cctv-width" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Input Width (px)
              </label>
              <input
                id="cctv-width"
                type="number"
                step="1"
                min="240"
                max="1920"
                value={form.inputWidth}
                onChange={(e) => setForm({ ...form, inputWidth: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label htmlFor="cctv-cooldown" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Dedup Cooldown (sec)
              </label>
              <input
                id="cctv-cooldown"
                type="number"
                min="5"
                max="3600"
                value={form.detectionCooldownSeconds}
                onChange={(e) => setForm({ ...form, detectionCooldownSeconds: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label htmlFor="cctv-reconnect" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Reconnect Delay (sec)
              </label>
              <input
                id="cctv-reconnect"
                type="number"
                min="2"
                max="120"
                value={form.reconnectIntervalSeconds}
                onChange={(e) => setForm({ ...form, reconnectIntervalSeconds: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label htmlFor="cctv-country" className="block text-[11px] font-semibold text-slate-300 mb-1">
                Geofence Country
              </label>
              <input
                id="cctv-country"
                type="text"
                maxLength={8}
                value={form.countryCode}
                onChange={(e) => setForm({ ...form, countryCode: e.target.value.toUpperCase() })}
                placeholder="IND"
                className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-xs text-white font-mono uppercase focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-slate-800">
            <label className="inline-flex items-center gap-2 text-xs text-slate-200 cursor-pointer">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
                className="rounded border-slate-600 bg-slate-950 text-emerald-500 focus:ring-emerald-500"
              />
              <span>Camera Enabled for Live Monitoring</span>
            </label>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200 transition"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSaving}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-xs font-bold text-white transition"
              >
                {isSaving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ShieldCheck className="w-3.5 h-3.5" />}
                <span>{isEdit ? 'Save Camera Changes' : 'Save CCTV Camera'}</span>
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
