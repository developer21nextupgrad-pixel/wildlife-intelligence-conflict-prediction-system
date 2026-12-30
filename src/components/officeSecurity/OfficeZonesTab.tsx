import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Pencil, Plus, RefreshCw, Square, Trash2, Undo2, X } from 'lucide-react';
import { apiBridge } from '../../services/apiBridge';
import {
  OfficeSecurityCamera,
  OfficeSecuritySeverity,
  OfficeSecurityZone,
  OfficeSecurityZoneType,
} from '../../types/officeSecurity';
import { AuthenticatedUserProfile } from '../../utils/authStorage';
import {
  canManageOfficeSecurityConfig,
  clampNormalizedPoint,
  formatZoneTypeLabel,
  getSeverityBadgeClass,
  rectanglePointsToPolygon,
  validateZonePolygon,
} from '../../utils/officeSecurityHelpers';
import { AuthImage } from '../AuthImage';

interface OfficeZonesTabProps {
  currentUser: AuthenticatedUserProfile;
  onChanged?: () => void;
}

const ZONE_TYPES: OfficeSecurityZoneType[] = [
  'entrance',
  'workstation',
  'server_room',
  'storage',
  'exit',
  'restricted',
  'other',
];

const SEVERITIES: OfficeSecuritySeverity[] = ['Low', 'Medium', 'High', 'Critical'];

const ZONE_COLORS: Record<string, string> = {
  entrance: '#38bdf8',
  workstation: '#f59e0b',
  server_room: '#ef4444',
  storage: '#a855f7',
  exit: '#10b981',
  restricted: '#f97316',
  other: '#94a3b8',
};

export const OfficeZonesTab: React.FC<OfficeZonesTabProps> = ({ currentUser, onChanged }) => {
  const isAdmin = canManageOfficeSecurityConfig(currentUser);
  const [cameras, setCameras] = useState<OfficeSecurityCamera[]>([]);
  const [selectedCameraId, setSelectedCameraId] = useState<string>('');
  const [zones, setZones] = useState<OfficeSecurityZone[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [previewTick, setPreviewTick] = useState<number>(Date.now());

  // Interactive drawing state
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [drawMode, setDrawMode] = useState<'polygon' | 'rectangle'>('polygon');
  const [draftPoints, setDraftPoints] = useState<Array<[number, number]>>([]);
  const [rectStart, setRectStart] = useState<[number, number] | null>(null);
  const [editingZoneId, setEditingZoneId] = useState<string | null>(null);

  // Form state
  const [name, setName] = useState('');
  const [zoneType, setZoneType] = useState<OfficeSecurityZoneType>('workstation');
  const [severity, setSeverity] = useState<OfficeSecuritySeverity>('High');
  const [loiteringSeconds, setLoiteringSeconds] = useState('60');
  const [detectEntry, setDetectEntry] = useState(true);
  const [detectExit, setDetectExit] = useState(true);
  const [restrictedHoursOnly, setRestrictedHoursOnly] = useState(true);
  const [enabled, setEnabled] = useState(true);
  const [saving, setSaving] = useState(false);

  const loadCameras = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await apiBridge.listOfficeSecurityCameras();
      setCameras(list);
      setSelectedCameraId((prev) => prev || (list[0]?.id ?? ''));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load office cameras.');
    } finally {
      setLoading(false);
    }
  }, []);

  const loadZones = useCallback(async (cameraId: string) => {
    if (!cameraId) {
      setZones([]);
      return;
    }
    try {
      const list = await apiBridge.listOfficeSecurityZones(cameraId);
      setZones(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load camera zones.');
    }
  }, []);

  useEffect(() => {
    void loadCameras();
  }, [loadCameras]);

  useEffect(() => {
    void loadZones(selectedCameraId);
  }, [selectedCameraId, loadZones]);

  const toNormalized = (e: React.MouseEvent<SVGSVGElement>): [number, number] | null => {
    const el = svgRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const x = (e.clientX - rect.left) / rect.width;
    const y = (e.clientY - rect.top) / rect.height;
    return clampNormalizedPoint(x, y);
  };

  const handleSvgClick = (e: React.MouseEvent<SVGSVGElement>) => {
    if (!isAdmin || !selectedCameraId) return;
    const pt = toNormalized(e);
    if (!pt) return;
    if (drawMode === 'polygon') {
      setDraftPoints((prev) => [...prev, pt]);
    } else if (!rectStart) {
      setRectStart(pt);
      setDraftPoints([]);
    } else {
      setDraftPoints(rectanglePointsToPolygon(rectStart, pt));
      setRectStart(null);
    }
  };

  const resetForm = () => {
    setEditingZoneId(null);
    setName('');
    setZoneType('workstation');
    setSeverity('High');
    setLoiteringSeconds('60');
    setDetectEntry(true);
    setDetectExit(true);
    setRestrictedHoursOnly(true);
    setEnabled(true);
    setDraftPoints([]);
    setRectStart(null);
  };

  const startEditZone = (z: OfficeSecurityZone) => {
    setEditingZoneId(z.id);
    setName(z.name);
    setZoneType(z.zoneType);
    setSeverity(z.severity);
    setLoiteringSeconds(String(z.loiteringThresholdSeconds));
    setDetectEntry(z.detectEntry);
    setDetectExit(z.detectExit);
    setRestrictedHoursOnly(z.restrictedHoursOnly);
    setEnabled(z.enabled);
    setDraftPoints(z.polygon);
    setRectStart(null);
    setNotice(null);
    setError(null);
  };

  const handleSaveZone = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedCameraId) return;
    if (name.trim().length < 2) {
      setError('Zone name must be at least 2 characters.');
      return;
    }
    const polyErr = validateZonePolygon(draftPoints);
    if (polyErr) {
      setError(polyErr);
      return;
    }
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const payload = {
        cameraId: selectedCameraId,
        name: name.trim(),
        zoneType,
        polygon: draftPoints,
        severity,
        loiteringThresholdSeconds: Math.max(5, Math.min(3600, Number(loiteringSeconds) || 60)),
        detectEntry,
        detectExit,
        restrictedHoursOnly,
        enabled,
      };
      if (editingZoneId) {
        await apiBridge.updateOfficeSecurityZone(editingZoneId, payload);
        setNotice(`Zone '${name.trim()}' updated.`);
      } else {
        await apiBridge.createOfficeSecurityZone(payload);
        setNotice(`Zone '${name.trim()}' created.`);
      }
      resetForm();
      await loadZones(selectedCameraId);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save security zone.');
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteZone = async (z: OfficeSecurityZone) => {
    setError(null);
    setNotice(null);
    try {
      await apiBridge.deleteOfficeSecurityZone(z.id);
      setNotice(`Zone '${z.name}' removed.`);
      if (editingZoneId === z.id) resetForm();
      await loadZones(selectedCameraId);
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to delete zone.');
    }
  };

  const selectedCamera = cameras.find((c) => c.id === selectedCameraId) || null;
  const previewUrl = selectedCamera
    ? apiBridge.getOfficeSecurityCameraPreviewUrl(selectedCamera.id, previewTick)
    : undefined;

  return (
    <div className="space-y-5">
      <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-white">Interactive Restricted Zones</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Click on the camera frame to place polygon vertices or click two corners for a
            rectangle. Coordinates are stored normalized (0.0–1.0) so zones work across resolutions.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={selectedCameraId}
            onChange={(e) => {
              setSelectedCameraId(e.target.value);
              resetForm();
            }}
            className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
          >
            {cameras.length === 0 && <option value="">No cameras</option>}
            {cameras.map((c) => (
              <option key={c.id} value={c.id}>
                {c.cameraCode} — {c.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => {
              setPreviewTick(Date.now());
              void loadZones(selectedCameraId);
            }}
            className="p-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200"
            title="Refresh snapshot and zones"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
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

      {cameras.length === 0 ? (
        <div className="bg-slate-900 border border-dashed border-slate-700 rounded-2xl p-10 text-center text-xs text-slate-400">
          Add or link an Office Security camera first to configure restricted zones.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
          {/* Snapshot + SVG Overlay Canvas */}
          <div className="xl:col-span-2 bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-3">
            {isAdmin && (
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setDrawMode('polygon');
                      setRectStart(null);
                    }}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs border transition ${
                      drawMode === 'polygon'
                        ? 'bg-sky-600/80 border-sky-400 text-white'
                        : 'bg-slate-800 border-slate-700 text-slate-300'
                    }`}
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Polygon
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setDrawMode('rectangle');
                      setRectStart(null);
                      setDraftPoints([]);
                    }}
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs border transition ${
                      drawMode === 'rectangle'
                        ? 'bg-sky-600/80 border-sky-400 text-white'
                        : 'bg-slate-800 border-slate-700 text-slate-300'
                    }`}
                  >
                    <Square className="w-3.5 h-3.5" />
                    Rectangle
                  </button>
                </div>
                <div className="flex items-center gap-2">
                  {drawMode === 'polygon' && draftPoints.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setDraftPoints((prev) => prev.slice(0, -1))}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200"
                    >
                      <Undo2 className="w-3.5 h-3.5" />
                      Undo
                    </button>
                  )}
                  {(draftPoints.length > 0 || rectStart) && (
                    <button
                      type="button"
                      onClick={() => {
                        setDraftPoints([]);
                        setRectStart(null);
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200"
                    >
                      <X className="w-3.5 h-3.5" />
                      Clear Draft
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="relative aspect-video rounded-xl overflow-hidden bg-slate-950 border border-slate-800 select-none">
              {selectedCamera?.hasPreview || selectedCamera?.workerRunning ? (
                <AuthImage
                  src={previewUrl}
                  alt="Camera snapshot for zone configuration"
                  className="w-full h-full object-cover"
                />
              ) : (
                <div className="w-full h-full flex items-center justify-center text-xs text-slate-500 font-mono px-6 text-center">
                  No live snapshot yet — you can still draw normalized zones on this grid canvas
                  and preview them once monitoring starts.
                </div>
              )}

              <svg
                ref={svgRef}
                viewBox="0 0 1 1"
                preserveAspectRatio="none"
                onClick={handleSvgClick}
                className={`absolute inset-0 w-full h-full ${
                  isAdmin ? 'cursor-crosshair' : 'cursor-default'
                }`}
              >
                {/* Existing zones */}
                {zones.map((z) => {
                  const color = ZONE_COLORS[z.zoneType] || '#94a3b8';
                  const pts = z.polygon.map(([x, y]) => `${x},${y}`).join(' ');
                  const cx =
                    z.polygon.reduce((acc, [x]) => acc + x, 0) / Math.max(1, z.polygon.length);
                  const cy =
                    z.polygon.reduce((acc, [, y]) => acc + y, 0) / Math.max(1, z.polygon.length);
                  return (
                    <g key={z.id} opacity={z.enabled ? 1 : 0.45}>
                      <polygon
                        points={pts}
                        fill={color}
                        fillOpacity={editingZoneId === z.id ? 0.3 : 0.16}
                        stroke={color}
                        strokeWidth={0.005}
                      />
                      <text
                        x={cx}
                        y={cy}
                        fill="#ffffff"
                        fontSize={0.03}
                        fontWeight="bold"
                        textAnchor="middle"
                      >
                        {z.name}
                      </text>
                    </g>
                  );
                })}

                {/* Active draft polygon */}
                {draftPoints.length >= 2 && (
                  <polygon
                    points={draftPoints.map(([x, y]) => `${x},${y}`).join(' ')}
                    fill="#10b981"
                    fillOpacity={0.22}
                    stroke="#34d399"
                    strokeWidth={0.006}
                    strokeDasharray="0.015 0.01"
                  />
                )}
                {draftPoints.map(([x, y], idx) => (
                  <circle key={idx} cx={x} cy={y} r={0.011} fill="#34d399" stroke="#022c22" strokeWidth={0.003} />
                ))}
                {rectStart && (
                  <circle
                    cx={rectStart[0]}
                    cy={rectStart[1]}
                    r={0.013}
                    fill="#38bdf8"
                    stroke="#082f49"
                    strokeWidth={0.003}
                  />
                )}
              </svg>
            </div>
            <div className="text-[11px] font-mono text-slate-400">
              {drawMode === 'rectangle'
                ? rectStart
                  ? 'Click opposite corner to complete rectangle.'
                  : 'Click first corner of the rectangle.'
                : `Draft vertices: ${draftPoints.length} (minimum 3 required).`}
            </div>
          </div>

          {/* Zone Form & Existing Zones List */}
          <div className="space-y-4">
            {isAdmin && (
              <form
                onSubmit={handleSaveZone}
                className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-3 text-xs"
              >
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-white">
                    {editingZoneId ? 'Edit Zone' : 'New Zone'}
                  </h3>
                  {editingZoneId && (
                    <button
                      type="button"
                      onClick={resetForm}
                      className="text-[11px] text-slate-400 hover:text-white"
                    >
                      Cancel Edit
                    </button>
                  )}
                </div>
                <label className="space-y-1 block">
                  <span className="text-slate-400">Zone Name *</span>
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Laptop Desks Bay A"
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white"
                  />
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-1 block">
                    <span className="text-slate-400">Zone Type</span>
                    <select
                      value={zoneType}
                      onChange={(e) => setZoneType(e.target.value as OfficeSecurityZoneType)}
                      className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-2 text-white"
                    >
                      {ZONE_TYPES.map((t) => (
                        <option key={t} value={t}>
                          {formatZoneTypeLabel(t)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="space-y-1 block">
                    <span className="text-slate-400">Severity</span>
                    <select
                      value={severity}
                      onChange={(e) => setSeverity(e.target.value as OfficeSecuritySeverity)}
                      className="w-full rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-2 text-white"
                    >
                      {SEVERITIES.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="space-y-1 block">
                  <span className="text-slate-400">Loitering Threshold (seconds)</span>
                  <input
                    type="number"
                    min="5"
                    max="3600"
                    value={loiteringSeconds}
                    onChange={(e) => setLoiteringSeconds(e.target.value)}
                    className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-white font-mono"
                  />
                </label>
                <div className="grid grid-cols-2 gap-2 text-[11px] text-slate-300">
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={detectEntry}
                      onChange={(e) => setDetectEntry(e.target.checked)}
                    />
                    Detect entry
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={detectExit}
                      onChange={(e) => setDetectExit(e.target.checked)}
                    />
                    Detect exit
                  </label>
                  <label className="flex items-center gap-2 col-span-2">
                    <input
                      type="checkbox"
                      checked={restrictedHoursOnly}
                      onChange={(e) => setRestrictedHoursOnly(e.target.checked)}
                    />
                    Alert during restricted / armed hours only
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={enabled}
                      onChange={(e) => setEnabled(e.target.checked)}
                    />
                    Enabled
                  </label>
                </div>
                <button
                  type="submit"
                  disabled={saving}
                  className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold transition disabled:opacity-50"
                >
                  <Check className="w-3.5 h-3.5" />
                  {saving ? 'Saving...' : editingZoneId ? 'Update Zone' : 'Save Zone'}
                </button>
              </form>
            )}

            <div className="bg-slate-900 border border-slate-800/80 rounded-2xl p-4 space-y-2.5">
              <h3 className="text-sm font-semibold text-white">
                Configured Zones ({zones.length})
              </h3>
              {zones.length === 0 ? (
                <div className="text-xs text-slate-400 border border-dashed border-slate-800 rounded-xl p-4 text-center">
                  No zones defined for this camera yet.
                </div>
              ) : (
                zones.map((z) => (
                  <div
                    key={z.id}
                    className="p-3 rounded-xl bg-slate-950/80 border border-slate-800 flex items-start justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-white flex items-center gap-2">
                        <span
                          className="w-2.5 h-2.5 rounded-full shrink-0"
                          style={{ backgroundColor: ZONE_COLORS[z.zoneType] || '#94a3b8' }}
                        />
                        <span className="truncate">{z.name}</span>
                      </div>
                      <div className="text-[11px] font-mono text-slate-400 mt-1">
                        {formatZoneTypeLabel(z.zoneType)} · loiter {z.loiteringThresholdSeconds}s ·{' '}
                        {z.restrictedHoursOnly ? 'restricted hrs' : '24/7'}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <span
                        className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${getSeverityBadgeClass(
                          z.severity
                        )}`}
                      >
                        {z.severity}
                      </span>
                      {isAdmin && (
                        <>
                          <button
                            type="button"
                            onClick={() => startEditZone(z)}
                            className="p-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
                            title="Edit zone"
                          >
                            <Pencil className="w-3 h-3" />
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleDeleteZone(z)}
                            className="p-1 rounded bg-slate-800 hover:bg-red-950 text-red-300"
                            title="Delete zone"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
