import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type * as LeafletNS from 'leaflet';
import {
  AnimalIdentitySummary,
  IndividualAnimalMovement,
  MovementObservation,
  TelemetryCollar,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { classifyApiError } from '../utils/requestCoordinator';
import { escapeHtml } from '../utils/wicpsFilters';
import {
  formatApparentRate,
  formatDisplacementSummary,
  formatHmmStateLabel,
  formatMovementSourceLabel,
  formatShortTimestamp,
  getObservationConfidenceBadge,
} from '../utils/movementConflictHelpers';
import { formatCoordinates } from '../utils/conflictCalculations';
import { AuthImage } from './AuthImage';
import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  Calendar,
  Camera,
  CheckCircle2,
  Clock,
  Compass,
  Eye,
  Filter,
  Fingerprint,
  Info,
  Layers,
  Loader2,
  MapPin,
  Navigation,
  Radio,
  RefreshCw,
  Route,
  Search,
  ShieldAlert,
  Signal,
  Video,
  X,
} from 'lucide-react';

interface MovementMonitoringViewProps {
  telemetry: TelemetryCollar[];
  initialAnimalId?: string | null;
  onOpenAnimalRegistry?: (animalId: string) => void;
}

const DEFAULT_MAP_CENTER: [number, number] = [28.48, 80.58]; // Uttar Pradesh Terai / Dudhwa reference

export const MovementMonitoringView: React.FC<MovementMonitoringViewProps> = ({
  telemetry,
  initialAnimalId = null,
  onOpenAnimalRegistry,
}) => {
  const [activeMode, setActiveMode] = useState<'individual' | 'collars'>('individual');

  // Animal Registry selector state
  const [animals, setAnimals] = useState<AnimalIdentitySummary[]>([]);
  const [loadingAnimals, setLoadingAnimals] = useState<boolean>(true);
  const [animalsError, setAnimalsError] = useState<string | null>(null);
  const [animalSearch, setAnimalSearch] = useState<string>('');
  const [speciesFilter, setSpeciesFilter] = useState<string>('All');
  const [selectedAnimalId, setSelectedAnimalId] = useState<string | null>(initialAnimalId);

  // Movement intelligence payload & filters
  const [movement, setMovement] = useState<IndividualAnimalMovement | null>(null);
  const [loadingMovement, setLoadingMovement] = useState<boolean>(false);
  const [movementError, setMovementError] = useState<string | null>(null);
  const [sourceFilter, setSourceFilter] = useState<string>('All');
  const [dateFrom, setDateFrom] = useState<string>('');
  const [dateTo, setDateTo] = useState<string>('');
  const [showProvisionalLayer, setShowProvisionalLayer] = useState<boolean>(true);
  const [showInferredLine, setShowInferredLine] = useState<boolean>(true);
  const [selectedObservation, setSelectedObservation] = useState<MovementObservation | null>(null);

  // Leaflet map refs (dynamically loaded in browser for SSR safety)
  const leafletRef = useRef<typeof LeafletNS | null>(null);
  const [mapReady, setMapReady] = useState<boolean>(false);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<LeafletNS.Map | null>(null);
  const confirmedLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const provisionalLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const routeLayerRef = useRef<LeafletNS.LayerGroup | null>(null);

  useEffect(() => {
    if (initialAnimalId) {
      setSelectedAnimalId(initialAnimalId);
      setActiveMode('individual');
    }
  }, [initialAnimalId]);

  const loadAnimals = useCallback(async (manual = false) => {
    setLoadingAnimals(true);
    setAnimalsError(null);
    try {
      const fetchFn = () =>
        apiBridge.getAnimalIdentities({
          page: 1,
          pageSize: 100,
          species: speciesFilter !== 'All' ? speciesFilter : undefined,
        });
      const res = manual ? await apiBridge.withManualRefresh(fetchFn) : await fetchFn();
      setAnimals(res.items);
      setSelectedAnimalId((prev) => {
        if (prev && res.items.some((a) => a.id === prev)) return prev;
        return res.items[0]?.id ?? null;
      });
    } catch (err) {
      const classified = classifyApiError(err);
      setAnimalsError(classified.userMessage);
      setAnimals([]);
    } finally {
      setLoadingAnimals(false);
    }
  }, [speciesFilter]);

  useEffect(() => {
    if (activeMode === 'individual') {
      void loadAnimals(false);
    }
  }, [activeMode, loadAnimals]);

  const loadMovement = useCallback(
    async (animalId: string, manual = false) => {
      setLoadingMovement(true);
      setMovementError(null);
      try {
        const fetchFn = () =>
          apiBridge.getIndividualAnimalMovement(animalId, {
            source: sourceFilter !== 'All' ? sourceFilter : undefined,
            dateFrom: dateFrom ? new Date(`${dateFrom}T00:00:00Z`).toISOString() : undefined,
            dateTo: dateTo ? new Date(`${dateTo}T23:59:59Z`).toISOString() : undefined,
            includeProvisional: true,
            page: 1,
            pageSize: 100,
          });
        const data = manual ? await apiBridge.withManualRefresh(fetchFn) : await fetchFn();
        setMovement(data);
        setSelectedObservation((prev) => {
          if (prev && data.timeline.items.some((o) => o.observationId === prev.observationId)) {
            return prev;
          }
          return data.lastConfirmedObservation ?? data.timeline.items[0] ?? null;
        });
      } catch (err) {
        const classified = classifyApiError(err);
        setMovementError(classified.userMessage);
        setMovement(null);
      } finally {
        setLoadingMovement(false);
      }
    },
    [sourceFilter, dateFrom, dateTo]
  );

  useEffect(() => {
    if (activeMode === 'individual' && selectedAnimalId) {
      void loadMovement(selectedAnimalId, false);
    } else if (!selectedAnimalId) {
      setMovement(null);
      setSelectedObservation(null);
    }
  }, [activeMode, selectedAnimalId, loadMovement]);

  // Initialize Leaflet map once when in individual mode (browser-only dynamic import)
  useEffect(() => {
    if (typeof window === 'undefined' || activeMode !== 'individual' || !mapContainerRef.current) return;
    let disposed = false;

    import('leaflet').then((mod) => {
      if (disposed || !mapContainerRef.current || mapInstanceRef.current) return;
      const L = mod.default;
      leafletRef.current = L;
      const map = L.map(mapContainerRef.current, {
        center: DEFAULT_MAP_CENTER,
        zoom: 10,
        zoomControl: false,
        attributionControl: false,
      });
      L.control.zoom({ position: 'topright' }).addTo(map);
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 18,
      }).addTo(map);

      routeLayerRef.current = L.layerGroup().addTo(map);
      provisionalLayerRef.current = L.layerGroup().addTo(map);
      confirmedLayerRef.current = L.layerGroup().addTo(map);
      mapInstanceRef.current = map;
      setMapReady(true);
    });

    return () => {
      disposed = true;
      if (mapInstanceRef.current) {
        mapInstanceRef.current.remove();
        mapInstanceRef.current = null;
        confirmedLayerRef.current = null;
        provisionalLayerRef.current = null;
        routeLayerRef.current = null;
        setMapReady(false);
      }
    };
  }, [activeMode]);

  // Render confirmed layer, inferred displacement segments, and separate amber/dotted provisional layer
  useEffect(() => {
    const L = leafletRef.current;
    const map = mapInstanceRef.current;
    const confirmedGroup = confirmedLayerRef.current;
    const provisionalGroup = provisionalLayerRef.current;
    const routeGroup = routeLayerRef.current;
    if (!L || !map || !confirmedGroup || !provisionalGroup || !routeGroup) return;

    confirmedGroup.clearLayers();
    provisionalGroup.clearLayers();
    routeGroup.clearLayers();

    if (!movement) return;

    const boundsCoords: [number, number][] = [];

    // 1. Inferred displacement segments (CONFIRMED observations only)
    if (showInferredLine && !movement.insufficientObservations && movement.trajectorySegments.length > 0) {
      movement.trajectorySegments.forEach((seg, idx) => {
        const hasFlag = seg.flags.length > 0;
        const line = L.polyline(
          [
            [seg.fromLat, seg.fromLng],
            [seg.toLat, seg.toLng],
          ],
          {
            color: hasFlag ? '#f97316' : '#10b981',
            weight: 3,
            opacity: 0.85,
            dashArray: '8, 7',
          }
        );
        line.bindTooltip(
          `<div style="font-size:11px">
            <strong>${escapeHtml(seg.label)}</strong><br/>
            Segment #${idx + 1}: ${seg.distanceKm.toFixed(2)} km over ${seg.elapsedHours.toFixed(1)}h<br/>
            Rate: ${escapeHtml(formatApparentRate(seg))}
            ${hasFlag ? `<br/><span style="color:#fb923c">Flags: ${escapeHtml(seg.flags.join(', '))}</span>` : ''}
          </div>`,
          { sticky: true }
        );
        line.addTo(routeGroup);
      });
    }

    // 2. Confirmed observation markers (numbered chronologically)
    movement.confirmedPoints.forEach((obs, idx) => {
      if (obs.latitude == null || obs.longitude == null) return;
      boundsCoords.push([obs.latitude, obs.longitude]);
      const isLatest = idx === movement.confirmedPoints.length - 1;
      const icon = L.divIcon({
        className: 'wicps-confirmed-obs-marker',
        html: `<div style="
          background: ${isLatest ? '#059669' : '#0f766e'};
          color: #ffffff;
          border: 2px solid ${isLatest ? '#a7f3d0' : '#ffffff'};
          border-radius: 9999px;
          width: ${isLatest ? '28px' : '24px'};
          height: ${isLatest ? '28px' : '24px'};
          display: flex;
          align-items: center;
          justify-content: center;
          font-size: 11px;
          font-weight: 800;
          font-family: monospace;
          box-shadow: 0 3px 10px rgba(0,0,0,0.45);
        ">${idx + 1}</div>`,
        iconSize: [isLatest ? 28 : 24, isLatest ? 28 : 24],
        iconAnchor: [isLatest ? 14 : 12, isLatest ? 14 : 12],
      });

      L.marker([obs.latitude, obs.longitude], { icon })
        .bindTooltip(
          `<div style="font-size:11px">
            <strong>Confirmed #${idx + 1} • ${escapeHtml(formatMovementSourceLabel(obs.sourceType))}</strong><br/>
            ${escapeHtml(obs.locationName || 'Mapped Observation')}<br/>
            ${escapeHtml(formatShortTimestamp(obs.observedAt))}
          </div>`,
          { sticky: true }
        )
        .on('click', () => setSelectedObservation(obs))
        .addTo(confirmedGroup);
    });

    // 3. Separate Provisional / Unconfirmed Sightings layer (amber / dotted — NEVER merged into route)
    if (showProvisionalLayer) {
      movement.provisionalPoints.forEach((obs) => {
        if (obs.latitude == null || obs.longitude == null) return;
        boundsCoords.push([obs.latitude, obs.longitude]);

        // Dotted amber outer ring + marker to visually distinguish provisional observations
        L.circleMarker([obs.latitude, obs.longitude], {
          radius: 11,
          color: '#f59e0b',
          weight: 2,
          dashArray: '4, 4',
          fillColor: '#f59e0b',
          fillOpacity: 0.2,
        })
          .bindTooltip(
            `<div style="font-size:11px">
              <strong style="color:#fbbf24">Provisional (Unconfirmed) • ${escapeHtml(formatMovementSourceLabel(obs.sourceType))}</strong><br/>
              Status: ${escapeHtml(obs.reviewStatus || 'pending')}<br/>
              ${obs.similarityScore != null ? `Similarity: ${(obs.similarityScore * 100).toFixed(1)}%<br/>` : ''}
              ${escapeHtml(obs.locationName || 'Unconfirmed location')}<br/>
              ${escapeHtml(formatShortTimestamp(obs.observedAt))}
            </div>`,
            { sticky: true }
          )
          .on('click', () => setSelectedObservation(obs))
          .addTo(provisionalGroup);
      });
    }

    if (boundsCoords.length === 1) {
      map.setView(boundsCoords[0], 13, { animate: false });
    } else if (boundsCoords.length > 1) {
      map.fitBounds(L.latLngBounds(boundsCoords), { padding: [36, 36], maxZoom: 14 });
    }
  }, [mapReady, movement, showProvisionalLayer, showInferredLine]);

  const filteredAnimals = useMemo(() => {
    const q = animalSearch.trim().toLowerCase();
    return animals.filter((a) => {
      if (!q) return true;
      return (
        a.animalCode.toLowerCase().includes(q) ||
        a.species.toLowerCase().includes(q) ||
        (a.lastLocation || '').toLowerCase().includes(q)
      );
    });
  }, [animals, animalSearch]);

  const availableSpecies = useMemo(() => {
    const set = new Set<string>();
    animals.forEach((a) => {
      if (a.species) set.add(a.species);
    });
    return ['All', ...Array.from(set).sort()];
  }, [animals]);

  const fitMapToAnimal = () => {
    const L = leafletRef.current;
    const map = mapInstanceRef.current;
    if (!L || !map || !movement) return;
    const coords: [number, number][] = [];
    movement.confirmedPoints.forEach((p) => {
      if (p.latitude != null && p.longitude != null) coords.push([p.latitude, p.longitude]);
    });
    if (showProvisionalLayer) {
      movement.provisionalPoints.forEach((p) => {
        if (p.latitude != null && p.longitude != null) coords.push([p.latitude, p.longitude]);
      });
    }
    if (coords.length === 1) map.setView(coords[0], 13);
    else if (coords.length > 1) map.fitBounds(L.latLngBounds(coords), { padding: [36, 36], maxZoom: 14 });
  };

  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-6 max-w-7xl mx-auto">
      {/* Header & Mode Switcher */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-emerald-400 font-bold uppercase tracking-wider">
            <Route className="w-3.5 h-3.5" />
            <span>Uttar Pradesh Forest Department • Movement Intelligence</span>
          </div>
          <h2 className="text-xl sm:text-2xl font-extrabold text-white tracking-tight mt-0.5">
            Individual Animal Movement Intelligence Map
          </h2>
          <p className="text-xs sm:text-sm text-slate-400 mt-0.5">
            Historical multi-source observations (Image, Video, Live CCTV &amp; Field Sightings) with strict
            separation between confirmed history and provisional unconfirmed detections.
          </p>
        </div>

        <div className="flex items-center gap-2 bg-slate-900 border border-slate-800 p-1 rounded-xl self-start">
          <button
            type="button"
            onClick={() => setActiveMode('individual')}
            className={`px-3 py-1.5 rounded-lg text-xs font-bold transition flex items-center gap-1.5 ${
              activeMode === 'individual'
                ? 'bg-emerald-600 text-white shadow-xs'
                : 'text-slate-400 hover:text-white'
            }`}
          >
            <Fingerprint className="w-3.5 h-3.5" />
            <span>Individual Animal Intelligence</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveMode('collars')}
            className={`px-3 py-1.5 rounded-lg text-xs font-bold transition flex items-center gap-1.5 ${
              activeMode === 'collars'
                ? 'bg-slate-800 text-amber-300 border border-amber-700/60'
                : 'text-slate-400 hover:text-white'
            }`}
          >
            <Radio className="w-3.5 h-3.5" />
            <span>Collar Feed (DEMO)</span>
          </button>
        </div>
      </div>

      {activeMode === 'individual' ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* LEFT RAIL: Registered Animal Selector */}
          <div className="lg:col-span-3 space-y-3">
            <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-white uppercase tracking-wider flex items-center gap-1.5">
                  <Fingerprint className="w-4 h-4 text-emerald-400" />
                  <span>Registered Animals</span>
                </span>
                <button
                  type="button"
                  onClick={() => {
                    void loadAnimals(true);
                    if (selectedAnimalId) void loadMovement(selectedAnimalId, true);
                  }}
                  className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 transition"
                  title="Refresh registered animals and movement data"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingAnimals || loadingMovement ? 'animate-spin' : ''}`} />
                </button>
              </div>

              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-2.5" />
                <input
                  type="text"
                  value={animalSearch}
                  onChange={(e) => setAnimalSearch(e.target.value)}
                  placeholder="Search ID, species, location..."
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-hidden"
                />
              </div>

              <select
                aria-label="Filter animals by species"
                value={speciesFilter}
                onChange={(e) => setSpeciesFilter(e.target.value)}
                className="w-full bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:border-emerald-500 focus:outline-hidden"
              >
                {availableSpecies.map((sp) => (
                  <option key={sp} value={sp} className="bg-slate-900">
                    {sp === 'All' ? 'All Species' : sp}
                  </option>
                ))}
              </select>

              {loadingAnimals ? (
                <div className="py-8 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
                  <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
                  <span>Loading registry...</span>
                </div>
              ) : animalsError ? (
                <div className="p-3 bg-red-950/40 border border-red-800/60 rounded-xl text-xs text-red-200 space-y-2">
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                    <span>{animalsError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void loadAnimals(true)}
                    className="w-full py-1 bg-red-800 hover:bg-red-700 text-white rounded font-semibold"
                  >
                    Retry
                  </button>
                </div>
              ) : filteredAnimals.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-400 px-2">
                  No registered animals found. Upload animal detections or register sightings to track
                  individual movement history.
                </div>
              ) : (
                <div className="space-y-2 max-h-[540px] overflow-y-auto pr-1">
                  {filteredAnimals.map((animal) => {
                    const isSelected = animal.id === selectedAnimalId;
                    const isConfirmed = ['confirmed', 'verified', 'auto_confirmed'].includes(
                      (animal.verificationStatus || '').toLowerCase()
                    );
                    return (
                      <button
                        key={animal.id}
                        type="button"
                        onClick={() => setSelectedAnimalId(animal.id)}
                        className={`w-full text-left p-2.5 rounded-xl border transition flex items-center gap-2.5 ${
                          isSelected
                            ? 'bg-emerald-950/40 border-emerald-500/70'
                            : 'bg-slate-950/70 border-slate-800 hover:border-slate-700'
                        }`}
                      >
                        <div className="w-10 h-10 rounded-lg overflow-hidden bg-slate-900 border border-slate-800 shrink-0 flex items-center justify-center">
                          {animal.primaryCropUrl ? (
                            <AuthImage
                              src={animal.primaryCropUrl}
                              alt={animal.animalCode}
                              className="w-full h-full object-cover"
                            />
                          ) : (
                            <Fingerprint className="w-4 h-4 text-slate-600" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-1">
                            <span className="font-mono text-xs font-extrabold text-white truncate">
                              {animal.animalCode}
                            </span>
                            <span
                              className={`text-[9px] font-bold px-1.5 py-0.5 rounded border uppercase ${
                                isConfirmed
                                  ? 'bg-emerald-950 text-emerald-300 border-emerald-700/70'
                                  : 'bg-amber-950 text-amber-300 border-amber-700/70'
                              }`}
                            >
                              {isConfirmed ? 'Confirmed' : 'Provisional'}
                            </span>
                          </div>
                          <div className="text-[11px] text-slate-300 font-semibold truncate">
                            {animal.species}
                          </div>
                          <div className="text-[10px] text-slate-500 font-mono truncate">
                            {animal.totalDetectionEvents} events • {animal.lastLocation || 'No location'}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>

          {/* MAIN RIGHT AREA: Profile Header + GIS Movement Map + Timeline & Evidence */}
          <div className="lg:col-span-9 space-y-5">
            {movementError && (
              <div className="p-3.5 bg-red-950/40 border border-red-800/70 rounded-xl text-xs text-red-200 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
                  <span>Unable to load movement intelligence: {movementError}</span>
                </div>
                {selectedAnimalId && (
                  <button
                    type="button"
                    onClick={() => void loadMovement(selectedAnimalId, true)}
                    className="px-2.5 py-1 bg-red-800 hover:bg-red-700 text-white rounded font-bold"
                  >
                    Retry
                  </button>
                )}
              </div>
            )}

            {/* Animal Profile Summary Bar */}
            {movement ? (
              <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                  <div className="flex items-center gap-3.5">
                    <div className="w-16 h-16 rounded-xl overflow-hidden bg-slate-950 border border-slate-700 shrink-0 flex items-center justify-center">
                      {movement.profileImageUrl ? (
                        <AuthImage
                          src={movement.profileImageUrl}
                          alt={movement.animalCode}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <Fingerprint className="w-6 h-6 text-slate-600" />
                      )}
                    </div>
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-extrabold px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-700/70">
                          {movement.animalCode}
                        </span>
                        <h3 className="text-lg font-extrabold text-white">{movement.species}</h3>
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded border uppercase ${
                            ['confirmed', 'verified', 'auto_confirmed'].includes(
                              movement.verificationStatus.toLowerCase()
                            )
                              ? 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70'
                              : 'bg-amber-950/80 text-amber-300 border-amber-700/70'
                          }`}
                        >
                          Identity: {movement.verificationStatus}
                        </span>
                      </div>
                      <div className="text-xs text-slate-400 mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono">
                        <span>First Seen: {formatShortTimestamp(movement.firstSeenAt)}</span>
                        <span>Last Seen: {formatShortTimestamp(movement.lastSeenAt)}</span>
                        <span>
                          Sources:{' '}
                          {movement.sources.length > 0
                            ? movement.sources.map(formatMovementSourceLabel).join(', ')
                            : 'None'}
                        </span>
                      </div>
                    </div>
                  </div>

                  {onOpenAnimalRegistry && (
                    <button
                      type="button"
                      onClick={() => onOpenAnimalRegistry(movement.animalId)}
                      className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold border border-slate-700 self-start sm:self-center"
                    >
                      Open Registry Profile
                    </button>
                  )}
                </div>

                {/* Observation Counters (Confirmed vs Separate Provisional vs Excluded) */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                  <div className="bg-slate-950/80 border border-emerald-900/60 rounded-xl p-3">
                    <div className="text-[10px] font-mono uppercase text-emerald-400 font-bold">
                      Confirmed Observations
                    </div>
                    <div className="text-xl font-extrabold text-white font-mono mt-0.5">
                      {movement.confirmedObservationsCount}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      {movement.confirmedMappedCount} mapped on GIS
                    </div>
                  </div>

                  <div className="bg-slate-950/80 border border-amber-900/60 rounded-xl p-3">
                    <div className="text-[10px] font-mono uppercase text-amber-400 font-bold">
                      Provisional (Separate Layer)
                    </div>
                    <div className="text-xl font-extrabold text-amber-300 font-mono mt-0.5">
                      {movement.provisionalObservationsCount}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      {movement.provisionalMappedCount} mapped (unconfirmed)
                    </div>
                  </div>

                  <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3">
                    <div className="text-[10px] font-mono uppercase text-slate-400 font-bold">
                      Inferred Displacement
                    </div>
                    <div className="text-xl font-extrabold text-white font-mono mt-0.5">
                      {movement.insufficientObservations
                        ? 'N/A'
                        : `${movement.totalInferredDisplacementKm.toFixed(2)} km`}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      {movement.trajectorySegments.length} confirmed segments
                    </div>
                  </div>

                  <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3">
                    <div className="text-[10px] font-mono uppercase text-slate-400 font-bold">
                      Quality &amp; Exclusions
                    </div>
                    <div className="text-sm font-bold text-slate-200 font-mono mt-1">
                      {movement.rejectedOrUncertainExcludedCount} rejected •{' '}
                      {movement.invalidCoordinatesExcludedCount} invalid GPS
                    </div>
                    <div className="text-[10px] text-slate-500">
                      {movement.deduplicatedEventsCount} duplicate(s) suppressed
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <div className="bg-slate-900 border border-slate-800 rounded-2xl p-6 text-center text-xs text-slate-400">
                {loadingMovement ? (
                  <div className="flex items-center justify-center gap-2 text-emerald-300">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>Loading individual animal movement intelligence...</span>
                  </div>
                ) : (
                  <span>
                    Select a registered animal from the left panel to inspect confirmed historical
                    observations, inferred displacement, and separate provisional detections.
                  </span>
                )}
              </div>
            )}

            {/* Filters & Layer Controls */}
            <div className="bg-slate-900 border border-slate-800 rounded-2xl p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="flex flex-wrap items-center gap-2.5">
                <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5">
                  <Filter className="w-3.5 h-3.5 text-emerald-400" />
                  <select
                    aria-label="Filter observations by source"
                    value={sourceFilter}
                    onChange={(e) => setSourceFilter(e.target.value)}
                    className="bg-transparent text-slate-200 focus:outline-hidden"
                  >
                    <option value="All" className="bg-slate-900">All Sources</option>
                    <option value="image" className="bg-slate-900">Image Detections</option>
                    <option value="video" className="bg-slate-900">Video Detections</option>
                    <option value="cctv" className="bg-slate-900">Live CCTV</option>
                    <option value="field" className="bg-slate-900">Field Sightings</option>
                  </select>
                </div>

                <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1">
                  <Calendar className="w-3.5 h-3.5 text-slate-400" />
                  <input
                    type="date"
                    aria-label="Date from"
                    value={dateFrom}
                    onChange={(e) => setDateFrom(e.target.value)}
                    className="bg-transparent text-slate-200 text-xs focus:outline-hidden"
                  />
                  <span className="text-slate-500">to</span>
                  <input
                    type="date"
                    aria-label="Date to"
                    value={dateTo}
                    onChange={(e) => setDateTo(e.target.value)}
                    className="bg-transparent text-slate-200 text-xs focus:outline-hidden"
                  />
                  {(dateFrom || dateTo) && (
                    <button
                      type="button"
                      onClick={() => {
                        setDateFrom('');
                        setDateTo('');
                      }}
                      className="text-slate-400 hover:text-white"
                      title="Clear dates"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex items-center gap-1.5 cursor-pointer text-slate-300">
                  <input
                    type="checkbox"
                    checked={showInferredLine}
                    onChange={(e) => setShowInferredLine(e.target.checked)}
                    className="rounded border-slate-700 bg-slate-950 text-emerald-500"
                  />
                  <span>Inferred Displacement Line</span>
                </label>

                <label className="inline-flex items-center gap-1.5 cursor-pointer text-amber-300">
                  <input
                    type="checkbox"
                    checked={showProvisionalLayer}
                    onChange={(e) => setShowProvisionalLayer(e.target.checked)}
                    className="rounded border-amber-700 bg-slate-950 text-amber-500"
                  />
                  <span>Provisional Layer (Amber/Dotted)</span>
                </label>

                <button
                  type="button"
                  onClick={fitMapToAnimal}
                  className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-lg font-semibold"
                >
                  Fit Bounds
                </button>
              </div>
            </div>

            {/* Interactive Leaflet Movement Map */}
            <div className="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-md">
              <div className="px-4 py-2.5 bg-slate-950 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2 font-bold text-white">
                  <MapPin className="w-4 h-4 text-emerald-400" />
                  <span>Chronological Observation GIS Map</span>
                </div>
                <span className="text-[11px] font-mono text-emerald-300 bg-emerald-950/60 border border-emerald-800/60 px-2 py-0.5 rounded">
                  {movement?.routeLabel ||
                    'Inferred displacement between observations (not verified GPS tracking)'}
                </span>
              </div>

              <div className="relative h-96 w-full">
                <div ref={mapContainerRef} className="w-full h-full z-0" />

                {loadingMovement && (
                  <div className="absolute top-3 left-1/2 -translate-x-1/2 z-10 bg-slate-950/90 border border-emerald-700/60 px-3 py-1.5 rounded-lg text-xs text-emerald-200 flex items-center gap-2">
                    <Loader2 className="w-3.5 h-3.5 animate-spin text-emerald-400" />
                    <span>Loading observations...</span>
                  </div>
                )}

                {movement && !loadingMovement && movement.insufficientObservations && (
                  <div className="absolute top-3 left-3 z-10 max-w-md bg-slate-950/95 border border-amber-700/70 rounded-xl p-3 text-xs text-amber-200 flex items-start gap-2 shadow-lg">
                    <Info className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                    <div>
                      <div className="font-bold">Insufficient Confirmed Observations for Route</div>
                      <p className="text-[11px] text-amber-100/80 mt-0.5">
                        {formatDisplacementSummary(
                          movement.totalInferredDisplacementKm,
                          movement.confirmedMappedCount,
                          movement.insufficientObservations
                        )}
                        . Provisional detections are never merged into confirmed movement routes.
                      </p>
                    </div>
                  </div>
                )}

                {/* Map Legend */}
                <div className="absolute bottom-3 left-3 z-10 bg-slate-950/90 backdrop-blur-xs border border-slate-800 rounded-xl p-2.5 text-[11px] text-slate-300 space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="w-3 h-3 rounded-full bg-emerald-600 border border-white inline-block" />
                    <span>Confirmed Observations (numbered chronologically)</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="w-4 border-t-2 border-dashed border-emerald-400 inline-block" />
                    <span>Inferred Displacement (Not Verified GPS Tracking)</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="w-3 h-3 rounded-full border-2 border-dashed border-amber-400 bg-amber-500/20 inline-block" />
                    <span className="text-amber-300">
                      Provisional / Unconfirmed Layer (separate from confirmed route)
                    </span>
                  </div>
                </div>
              </div>
            </div>

            {/* Last Known Observation + Advisory Movement State + Anomaly Flags */}
            {movement && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-2 text-xs">
                  <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                    <span className="font-bold text-white flex items-center gap-1.5">
                      <Clock className="w-4 h-4 text-emerald-400" />
                      <span>Last Known Observation</span>
                    </span>
                    {movement.lastConfirmedObservation ? (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-700/70">
                        Confirmed
                      </span>
                    ) : movement.lastProvisionalObservation ? (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-700/70">
                        Provisional Only
                      </span>
                    ) : null}
                  </div>

                  {movement.lastConfirmedObservation ? (
                    <div className="space-y-1.5">
                      <div className="text-white font-semibold">
                        {movement.lastConfirmedObservation.locationName || 'Mapped Observation'} (
                        {formatMovementSourceLabel(movement.lastConfirmedObservation.sourceType)})
                      </div>
                      <div className="text-slate-400 font-mono">
                        Observed: {formatShortTimestamp(movement.lastConfirmedObservation.observedAt)}
                      </div>
                      {movement.lastConfirmedObservation.hasValidCoordinates &&
                        movement.lastConfirmedObservation.latitude != null &&
                        movement.lastConfirmedObservation.longitude != null && (
                          <div className="text-slate-400 font-mono">
                            Coords:{' '}
                            {formatCoordinates(
                              movement.lastConfirmedObservation.latitude,
                              movement.lastConfirmedObservation.longitude
                            )}
                          </div>
                        )}
                      <div className="text-slate-400">
                        Status: {movement.lastConfirmedObservation.reviewStatus || 'confirmed'}
                        {movement.lastConfirmedObservation.confidenceScore != null &&
                          ` • Detection confidence ${(movement.lastConfirmedObservation.confidenceScore * 100).toFixed(1)}%`}
                      </div>
                    </div>
                  ) : movement.lastProvisionalObservation ? (
                    <div className="space-y-1 text-amber-200/90">
                      <div className="font-semibold">
                        No confirmed observations yet. Latest provisional sighting:{' '}
                        {movement.lastProvisionalObservation.locationName || 'Unmapped location'}
                      </div>
                      <div className="text-[11px] font-mono text-amber-300/80">
                        Observed: {formatShortTimestamp(movement.lastProvisionalObservation.observedAt)} •
                        Status: {movement.lastProvisionalObservation.reviewStatus || 'pending'}
                      </div>
                    </div>
                  ) : (
                    <div className="text-slate-400">
                      No observations recorded within the current filter window.
                    </div>
                  )}
                </div>

                {/* Advisory HMM Movement State Estimate */}
                <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-2 text-xs">
                  <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                    <span className="font-bold text-white flex items-center gap-1.5">
                      <Activity className="w-4 h-4 text-sky-400" />
                      <span>Movement State Estimate (HMM / Viterbi)</span>
                    </span>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                      ADVISORY ONLY
                    </span>
                  </div>

                  {movement.movementStateEstimate.evaluated ? (
                    <div className="space-y-1.5">
                      <div className="text-sm font-bold text-sky-300">
                        {formatHmmStateLabel(movement.movementStateEstimate.dominantState)}
                      </div>
                      <div className="text-slate-400">
                        Evaluated across {movement.movementStateEstimate.validTransitionsAvailable} valid
                        confirmed transitions.
                      </div>
                      <p className="text-[11px] text-slate-400">{movement.movementStateEstimate.note}</p>
                    </div>
                  ) : (
                    <div className="space-y-1 text-slate-400">
                      <div className="font-semibold text-slate-300">Not Evaluated (Insufficient Transitions)</div>
                      <p className="text-[11px]">{movement.movementStateEstimate.note}</p>
                    </div>
                  )}

                  {movement.flaggedAnomalies.length > 0 && (
                    <div className="mt-2 p-2 bg-orange-950/30 border border-orange-800/60 rounded-lg text-[11px] text-orange-300 flex items-center gap-1.5">
                      <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
                      <span>
                        {movement.flaggedAnomalies.length} segment(s) flagged for large spatial jump or
                        suspicious timestamp.
                      </span>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* Chronological Observation Timeline + Evidence Detail */}
            {movement && (
              <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
                {/* Timeline List */}
                <div className="lg:col-span-7 bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-3">
                  <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
                    <h4 className="text-sm font-bold text-white flex items-center gap-1.5">
                      <Layers className="w-4 h-4 text-emerald-400" />
                      <span>Observation Timeline ({movement.timeline.total})</span>
                    </h4>
                    <span className="text-[10px] font-mono text-slate-400">
                      Newest First • Click to inspect evidence
                    </span>
                  </div>

                  {movement.timeline.items.length === 0 ? (
                    <div className="py-10 text-center text-xs text-slate-400">
                      No observations match the selected source and date filters.
                    </div>
                  ) : (
                    <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
                      {movement.timeline.items.map((obs) => {
                        const badge = getObservationConfidenceBadge(obs);
                        const isSelected = selectedObservation?.observationId === obs.observationId;
                        return (
                          <button
                            key={obs.observationId}
                            type="button"
                            onClick={() => setSelectedObservation(obs)}
                            className={`w-full text-left p-3 rounded-xl border transition flex items-start justify-between gap-3 ${
                              isSelected
                                ? 'bg-slate-800/90 border-emerald-500/70'
                                : 'bg-slate-950/70 border-slate-800 hover:border-slate-700'
                            }`}
                          >
                            <div className="space-y-1 min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span
                                  className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${badge.className}`}
                                >
                                  {badge.label}
                                </span>
                                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                                  {formatMovementSourceLabel(obs.sourceType)}
                                </span>
                                {!obs.hasValidCoordinates && (
                                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-900 text-slate-500 border border-slate-800">
                                    No valid GPS
                                  </span>
                                )}
                              </div>
                              <div className="text-xs font-semibold text-white truncate">
                                {obs.locationName || obs.cameraName || obs.videoFilename || 'Unnamed location'}
                              </div>
                              <div className="text-[11px] font-mono text-slate-400">
                                {formatShortTimestamp(obs.observedAt)}
                              </div>
                            </div>

                            <div className="text-right shrink-0 text-[11px] font-mono text-slate-400 space-y-1">
                              {obs.similarityScore != null && (
                                <div className="text-emerald-300">
                                  Sim {(obs.similarityScore * 100).toFixed(0)}%
                                </div>
                              )}
                              {obs.confidenceScore != null && (
                                <div>Det {(obs.confidenceScore * 100).toFixed(0)}%</div>
                              )}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Selected Observation Evidence Details */}
                <div className="lg:col-span-5 bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-3">
                  <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
                    <h4 className="text-sm font-bold text-white flex items-center gap-1.5">
                      <Eye className="w-4 h-4 text-emerald-400" />
                      <span>Observation Evidence Details</span>
                    </h4>
                  </div>

                  {selectedObservation ? (
                    <div className="space-y-3 text-xs">
                      {selectedObservation.cropImageUrl && (
                        <div className="h-44 rounded-xl overflow-hidden bg-slate-950 border border-slate-800 flex items-center justify-center">
                          <AuthImage
                            src={selectedObservation.cropImageUrl}
                            alt={selectedObservation.species || 'Observation crop'}
                            className="w-full h-full object-contain"
                          />
                        </div>
                      )}

                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded border ${
                            getObservationConfidenceBadge(selectedObservation).className
                          }`}
                        >
                          {getObservationConfidenceBadge(selectedObservation).label}
                        </span>
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                          {formatMovementSourceLabel(selectedObservation.sourceType)}
                        </span>
                      </div>

                      <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3 space-y-1.5 font-mono text-[11px]">
                        <div className="flex justify-between gap-2">
                          <span className="text-slate-500">Observed At</span>
                          <span className="text-slate-200">
                            {formatShortTimestamp(selectedObservation.observedAt)}
                          </span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-slate-500">Location</span>
                          <span className="text-slate-200 text-right truncate">
                            {selectedObservation.locationName || 'Not recorded'}
                          </span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-slate-500">Coordinates</span>
                          <span className="text-slate-200">
                            {selectedObservation.hasValidCoordinates &&
                            selectedObservation.latitude != null &&
                            selectedObservation.longitude != null
                              ? formatCoordinates(
                                  selectedObservation.latitude,
                                  selectedObservation.longitude
                                )
                              : 'Missing / Invalid (excluded from map)'}
                          </span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-slate-500">Review Status</span>
                          <span className="text-slate-200">
                            {selectedObservation.reviewStatus || '—'}
                          </span>
                        </div>
                        {selectedObservation.similarityScore != null && (
                          <div className="flex justify-between gap-2">
                            <span className="text-slate-500">Re-ID Similarity</span>
                            <span className="text-emerald-300">
                              {(selectedObservation.similarityScore * 100).toFixed(1)}%
                            </span>
                          </div>
                        )}
                        {selectedObservation.cameraName && (
                          <div className="flex justify-between gap-2">
                            <span className="text-slate-500">CCTV Camera</span>
                            <span className="text-slate-200 text-right">
                              {selectedObservation.cameraName}
                            </span>
                          </div>
                        )}
                        {selectedObservation.videoFilename && (
                          <div className="flex justify-between gap-2">
                            <span className="text-slate-500">Video Source</span>
                            <span className="text-slate-200 text-right truncate">
                              {selectedObservation.videoFilename}
                              {selectedObservation.trackId != null
                                ? ` (Track #${selectedObservation.trackId})`
                                : ''}
                            </span>
                          </div>
                        )}
                      </div>

                      {selectedObservation.confidenceCategory === 'provisional' && (
                        <div className="p-2.5 bg-amber-950/30 border border-amber-800/60 rounded-xl text-[11px] text-amber-200 flex items-start gap-2">
                          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                          <span>
                            This observation is provisional and kept strictly outside the confirmed
                            movement trajectory until reviewed in Matches &amp; Review.
                          </span>
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="py-12 text-center text-xs text-slate-400">
                      Click any map marker or timeline record to inspect observation evidence.
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      ) : (
        /* Preserved Simulated Collar Feed (DEMO) */
        <div className="space-y-6">
          <div className="p-3 bg-amber-950/30 border border-amber-800/60 rounded-xl text-xs text-amber-200 flex items-center gap-2">
            <Radio className="w-4 h-4 text-amber-400 shrink-0" />
            <span>
              Simulated GPS collar telemetry demo feed. Switch to{' '}
              <strong>Individual Animal Intelligence</strong> above for real persisted WICPS animal
              observations.
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {telemetry.map((collar) => {
              const isBreached = collar.status === 'Geo-fence Breached';
              return (
                <div
                  key={collar.id}
                  className={`p-5 rounded-2xl border shadow-xs flex flex-col justify-between space-y-4 ${
                    isBreached
                      ? 'bg-red-950/30 border-red-800/80'
                      : collar.status === 'Approaching Boundary'
                      ? 'bg-amber-950/20 border-amber-800/60'
                      : 'bg-slate-900 border-slate-800'
                  }`}
                >
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-[10px] bg-slate-950 px-2 py-0.5 rounded text-slate-300 border border-slate-800 font-bold">
                        {collar.animalId}
                      </span>
                      <span
                        className={`text-[10px] font-extrabold px-2 py-0.5 rounded uppercase border ${
                          isBreached
                            ? 'bg-red-950 text-red-400 border-red-700'
                            : collar.status === 'Approaching Boundary'
                            ? 'bg-amber-950 text-amber-300 border-amber-700'
                            : 'bg-emerald-950 text-emerald-400 border-emerald-700'
                        }`}
                      >
                        {collar.status}
                      </span>
                    </div>

                    <h3 className="text-lg font-extrabold text-white">{collar.animalName}</h3>
                    <div className="text-xs font-semibold text-emerald-400 flex items-center gap-1.5">
                      <Compass className="w-3.5 h-3.5" />
                      <span>{collar.species}</span>
                    </div>
                  </div>

                  <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-3 space-y-2 text-xs">
                    <div className="flex items-center justify-between text-slate-400">
                      <span className="flex items-center gap-1">
                        <Navigation className="w-3 h-3 text-sky-400" />
                        Heading
                      </span>
                      <span className="font-mono text-white font-semibold">{collar.direction}</span>
                    </div>
                    <div className="flex items-center justify-between text-slate-400">
                      <span className="flex items-center gap-1">
                        <Activity className="w-3 h-3 text-emerald-400" />
                        Velocity
                      </span>
                      <span className="font-mono text-emerald-300 font-bold">{collar.speedKmH} km/h</span>
                    </div>
                    <div className="flex items-center justify-between text-slate-400">
                      <span className="flex items-center gap-1">
                        <MapPin className="w-3 h-3 text-slate-400" />
                        Coordinates
                      </span>
                      <span className="font-mono text-[11px] text-slate-300">
                        {formatCoordinates(collar.currentLat, collar.currentLng)}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center justify-between pt-2 border-t border-slate-800/80 text-[11px] text-slate-400 font-mono">
                    <span className="flex items-center gap-1">
                      <BatteryCharging className="w-3.5 h-3.5 text-emerald-400" />
                      {collar.collarBattery}%
                    </span>
                    <span className="flex items-center gap-1">
                      <Signal className="w-3.5 h-3.5 text-sky-400" />
                      {collar.lastPingTime}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};
