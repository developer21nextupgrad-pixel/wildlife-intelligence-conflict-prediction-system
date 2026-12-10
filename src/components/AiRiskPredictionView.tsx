import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type * as LeafletNS from 'leaflet';
import {
  ConflictForecast,
  ForecastDataMode,
  ForecastHorizonHours,
  PatrolRecommendation,
  PredictedConflictRiskZone,
  PredictedRiskZoneDetail,
  VillageRiskProfile,
} from '../types';
import { apiBridge } from '../services/apiBridge';
import { classifyApiError } from '../utils/requestCoordinator';
import { DIVISION_OPTIONS, escapeHtml } from '../utils/wicpsFilters';
import {
  applyPatrolRecommendationActionLocally,
  formatShortTimestamp,
  getConflictRiskColor,
} from '../utils/movementConflictHelpers';
import { getReadinessTone } from '../utils/dataReadinessHelpers';
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  CloudOff,
  Compass,
  Database,
  Filter,
  FlaskConical,
  Info,
  Layers,
  Loader2,
  Lock,
  MapPin,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from 'lucide-react';

interface AiRiskPredictionViewProps {
  villages?: VillageRiskProfile[];
  globalDistrict?: string;
  onOpenDataReadiness?: () => void;
}

const DEFAULT_UP_CENTER: [number, number] = [28.48, 80.58];

const SPECIES_FILTER_OPTIONS = [
  'All',
  'Asian Elephant',
  'Bengal Tiger',
  'Indian Leopard',
  'Sloth Bear',
  'Wild Boar',
  'Gaur',
];

export const AiRiskPredictionView: React.FC<AiRiskPredictionViewProps> = ({
  globalDistrict = 'All Divisions',
  onOpenDataReadiness,
}) => {
  const [horizonHours, setHorizonHours] = useState<ForecastHorizonHours>(24);
  const [dataMode, setDataMode] = useState<ForecastDataMode>('production');
  const [selectedDivision, setSelectedDivision] = useState<string>(
    globalDistrict && globalDistrict !== 'Bandipur Division' ? globalDistrict : 'All Divisions'
  );
  const [selectedSpecies, setSelectedSpecies] = useState<string>('All');
  const [recStatusFilter, setRecStatusFilter] = useState<string>('All');

  // Forecast & Patrol Recommendations data
  const [forecast, setForecast] = useState<ConflictForecast | null>(null);
  const [recommendations, setRecommendations] = useState<PatrolRecommendation[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Selected Risk Zone Inspector
  const [selectedZoneId, setSelectedZoneId] = useState<string | null>(null);
  const [zoneDetail, setZoneDetail] = useState<PredictedRiskZoneDetail | null>(null);
  const [loadingZoneDetail, setLoadingZoneDetail] = useState<boolean>(false);

  // Patrol Recommendation Action Modal / Inline State
  const [actionTarget, setActionTarget] = useState<{
    rec: PatrolRecommendation;
    action: 'acknowledge' | 'dismiss';
  } | null>(null);
  const [actionReason, setActionReason] = useState<string>('');
  const [actionNotes, setActionNotes] = useState<string>('');
  const [submittingAction, setSubmittingAction] = useState<boolean>(false);

  // GIS Overlay Toggles
  const [visibleLayers, setVisibleLayers] = useState({
    riskZones: true,
    historicalIncidents: true,
    confirmedSightings: true,
    provisionalSightings: true,
  });

  // Leaflet Refs (loaded dynamically in browser so SSR stays safe)
  const leafletRef = useRef<typeof LeafletNS | null>(null);
  const [mapReady, setMapReady] = useState<boolean>(false);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<LeafletNS.Map | null>(null);
  const zonesLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const incidentsLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const confirmedLayerRef = useRef<LeafletNS.LayerGroup | null>(null);
  const provisionalLayerRef = useRef<LeafletNS.LayerGroup | null>(null);

  const loadPredictionData = useCallback(
    async (manual = false) => {
      setLoading(true);
      setError(null);
      try {
        const divArg =
          selectedDivision && selectedDivision !== 'All Divisions' ? selectedDivision : undefined;
        const spArg = selectedSpecies !== 'All' ? selectedSpecies : undefined;
        const fetchBoth = () =>
          Promise.all([
            apiBridge.getConflictForecast({
              horizonHours,
              division: divArg,
              species: spArg,
              includeOverlays: true,
              dataMode,
            }),
            apiBridge.getPatrolRecommendations({
              horizonHours,
              division: divArg,
              species: spArg,
              status: recStatusFilter !== 'All' ? recStatusFilter : undefined,
              page: 1,
              pageSize: 30,
              dataMode,
            }),
          ]);
        const [forecastData, recPage] = manual
          ? await apiBridge.withManualRefresh(fetchBoth)
          : await fetchBoth();

        setForecast(forecastData);
        setRecommendations(recPage.items);
        setSelectedZoneId((prev) => {
          if (prev && forecastData.riskZones.some((z) => z.zoneId === prev)) return prev;
          return forecastData.riskZones[0]?.zoneId ?? null;
        });
      } catch (err) {
        const classified = classifyApiError(err);
        setError(classified.userMessage);
      } finally {
        setLoading(false);
      }
    },
    [horizonHours, dataMode, selectedDivision, selectedSpecies, recStatusFilter]
  );

  useEffect(() => {
    void loadPredictionData(false);
  }, [loadPredictionData]);

  // Fetch Risk Zone Detail (includes 24h / 48h / 72h historical comparison & nearby evidence)
  useEffect(() => {
    if (!selectedZoneId) {
      setZoneDetail(null);
      return;
    }
    let cancelled = false;
    setLoadingZoneDetail(true);
    const divArg =
      selectedDivision && selectedDivision !== 'All Divisions' ? selectedDivision : undefined;
    const spArg = selectedSpecies !== 'All' ? selectedSpecies : undefined;
    apiBridge
      .getConflictRiskZoneDetail(selectedZoneId, {
        horizonHours,
        division: divArg,
        species: spArg,
      })
      .then((detail) => {
        if (!cancelled) setZoneDetail(detail);
      })
      .catch(() => {
        if (!cancelled) setZoneDetail(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingZoneDetail(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedZoneId, horizonHours, selectedDivision, selectedSpecies]);

  // Initialize Leaflet Risk Map once (browser-only dynamic import)
  useEffect(() => {
    if (typeof window === 'undefined' || !mapContainerRef.current) return;
    let disposed = false;
    let resizeObserver: ResizeObserver | null = null;

    import('leaflet').then((mod) => {
      if (disposed || !mapContainerRef.current || mapInstanceRef.current) return;
      const L = mod.default;
      leafletRef.current = L;
      const map = L.map(mapContainerRef.current, {
        center: DEFAULT_UP_CENTER,
        zoom: 10,
        zoomControl: false,
        attributionControl: false,
      });
      L.control.zoom({ position: 'topright' }).addTo(map);
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 18,
      }).addTo(map);

      zonesLayerRef.current = L.layerGroup().addTo(map);
      incidentsLayerRef.current = L.layerGroup().addTo(map);
      confirmedLayerRef.current = L.layerGroup().addTo(map);
      provisionalLayerRef.current = L.layerGroup().addTo(map);
      mapInstanceRef.current = map;
      setMapReady(true);

      if (typeof ResizeObserver !== 'undefined' && mapContainerRef.current) {
        resizeObserver = new ResizeObserver(() => {
          map.invalidateSize({ animate: false });
        });
        resizeObserver.observe(mapContainerRef.current);
      }
    });

    return () => {
      disposed = true;
      resizeObserver?.disconnect();
      if (mapInstanceRef.current) {
        mapInstanceRef.current.remove();
        mapInstanceRef.current = null;
        zonesLayerRef.current = null;
        incidentsLayerRef.current = null;
        confirmedLayerRef.current = null;
        provisionalLayerRef.current = null;
        setMapReady(false);
      }
    };
  }, []);

  // Update GIS risk zones & overlay layers
  useEffect(() => {
    const L = leafletRef.current;
    const map = mapInstanceRef.current;
    const zonesGroup = zonesLayerRef.current;
    const incGroup = incidentsLayerRef.current;
    const confGroup = confirmedLayerRef.current;
    const provGroup = provisionalLayerRef.current;
    if (!L || !map || !zonesGroup || !incGroup || !confGroup || !provGroup) return;

    zonesGroup.clearLayers();
    incGroup.clearLayers();
    confGroup.clearLayers();
    provGroup.clearLayers();

    if (!forecast) return;
    const boundsCoords: [number, number][] = [];

    if (visibleLayers.riskZones) {
      forecast.riskZones.forEach((zone) => {
        const spec = getConflictRiskColor(zone.riskCategory);
        const isSelected = zone.zoneId === selectedZoneId;
        const polyCoords =
          zone.polygonCoordinates && zone.polygonCoordinates.length >= 3
            ? zone.polygonCoordinates
            : [
                [zone.centerLat - 0.015, zone.centerLng - 0.015] as [number, number],
                [zone.centerLat + 0.015, zone.centerLng - 0.015] as [number, number],
                [zone.centerLat + 0.015, zone.centerLng + 0.015] as [number, number],
                [zone.centerLat - 0.015, zone.centerLng + 0.015] as [number, number],
              ];
        boundsCoords.push([zone.centerLat, zone.centerLng]);

        const poly = L.polygon(polyCoords, {
          color: isSelected ? '#ffffff' : spec.stroke,
          weight: isSelected ? 3 : 2,
          dashArray: zone.zoneSource === 'spatial_grid_estimate' ? '6, 4' : undefined,
          fillColor: spec.fill,
          fillOpacity: isSelected ? 0.42 : 0.28,
        });
        poly
          .bindTooltip(
            `<div style="font-size:11px">
              <strong>${escapeHtml(zone.zoneName)}</strong><br/>
              ${escapeHtml(zone.riskCategory)} Risk (${zone.riskScore}/100 • ${zone.horizonHours}h heuristic)<br/>
              Species: ${escapeHtml(zone.dominantSpecies || 'Mixed')}<br/>
              <span style="color:#94a3b8">${escapeHtml(zone.areaPrecisionNote)}</span>
            </div>`,
            { sticky: true }
          )
          .on('click', () => setSelectedZoneId(zone.zoneId))
          .addTo(zonesGroup);
      });
    }

    forecast.overlays.forEach((pt) => {
      if (pt.layer === 'historical_incident' && visibleLayers.historicalIncidents) {
        boundsCoords.push([pt.latitude, pt.longitude]);
        L.circleMarker([pt.latitude, pt.longitude], {
          radius: 6,
          color: '#ffffff',
          weight: 1.5,
          fillColor: '#dc2626',
          fillOpacity: 0.9,
        })
          .bindTooltip(
            `<div style="font-size:11px">
              <strong>Incident ${escapeHtml(pt.label)}</strong><br/>
              ${escapeHtml(pt.species)} • ${escapeHtml(pt.severityOrStatus || '')}<br/>
              ${escapeHtml(formatShortTimestamp(pt.timestamp))}
            </div>`,
            { sticky: true }
          )
          .addTo(incGroup);
      } else if (pt.layer === 'confirmed_sighting' && visibleLayers.confirmedSightings) {
        boundsCoords.push([pt.latitude, pt.longitude]);
        L.circleMarker([pt.latitude, pt.longitude], {
          radius: 5,
          color: '#a7f3d0',
          weight: 1.5,
          fillColor: '#10b981',
          fillOpacity: 0.9,
        })
          .bindTooltip(
            `<div style="font-size:11px">
              <strong>Confirmed Sighting • ${escapeHtml(pt.species)}</strong><br/>
              ${escapeHtml(pt.locationName || pt.label)}<br/>
              ${escapeHtml(formatShortTimestamp(pt.timestamp))}
            </div>`,
            { sticky: true }
          )
          .addTo(confGroup);
      } else if (pt.layer === 'provisional_sighting' && visibleLayers.provisionalSightings) {
        boundsCoords.push([pt.latitude, pt.longitude]);
        L.circleMarker([pt.latitude, pt.longitude], {
          radius: 6,
          color: '#f59e0b',
          weight: 2,
          dashArray: '3, 3',
          fillColor: '#f59e0b',
          fillOpacity: 0.2,
        })
          .bindTooltip(
            `<div style="font-size:11px">
              <strong style="color:#fbbf24">Provisional Sighting (Lower Weight)</strong><br/>
              ${escapeHtml(pt.species)} • ${escapeHtml(pt.locationName || pt.label)}<br/>
              ${escapeHtml(formatShortTimestamp(pt.timestamp))}
            </div>`,
            { sticky: true }
          )
          .addTo(provGroup);
      }
    });

    if (boundsCoords.length === 1) {
      map.setView(boundsCoords[0], 12, { animate: false });
    } else if (boundsCoords.length > 1) {
      map.fitBounds(L.latLngBounds(boundsCoords), { padding: [32, 32], maxZoom: 13 });
    }
  }, [mapReady, forecast, visibleLayers, selectedZoneId]);

  const selectedZone: PredictedConflictRiskZone | null = useMemo(() => {
    if (!forecast || !selectedZoneId) return null;
    return forecast.riskZones.find((z) => z.zoneId === selectedZoneId) ?? null;
  }, [forecast, selectedZoneId]);

  const handleSubmitPatrolAction = async () => {
    if (!actionTarget) return;
    setSubmittingAction(true);
    setNotice(null);
    setError(null);
    try {
      const result = await apiBridge.actOnPatrolRecommendation(
        actionTarget.rec.recommendationKey,
        {
          action: actionTarget.action,
          zoneId: actionTarget.rec.zoneId,
          zoneName: actionTarget.rec.zoneName,
          horizonHours: actionTarget.rec.horizonHours,
          species: actionTarget.rec.dominantSpecies,
          riskScore: actionTarget.rec.riskScore,
          riskCategory: actionTarget.rec.riskCategory,
          reason: actionReason,
          notes: actionNotes,
        }
      );
      setRecommendations((prev) =>
        applyPatrolRecommendationActionLocally(prev, result.recommendationKey, {
          id: result.id,
          status: result.status,
          actedBy: result.actedBy,
          actedAt: result.actedAt,
          reason: result.reason,
          notes: result.notes,
        })
      );
      setNotice(
        `Recommendation for ${result.zoneName} marked as ${result.status.toUpperCase()} by ${result.actedBy}. Patrol assignments and confirmed incidents were not modified.`
      );
      setActionTarget(null);
      setActionReason('');
      setActionNotes('');
    } catch (err) {
      setError(classifyApiError(err).userMessage);
    } finally {
      setSubmittingAction(false);
    }
  };

  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-6 max-w-7xl mx-auto">
      {/* Header & Horizon Controls */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-emerald-400 font-bold uppercase tracking-wider">
            <Brain className="w-4 h-4" />
            <span>Explainable Conflict Risk Engine • {forecast?.scoringVersion || 'Baseline v1.0'}</span>
          </div>
          <h2 className="text-xl sm:text-2xl font-extrabold text-white tracking-tight mt-0.5">
            Human-Wildlife Conflict Prediction (24h / 48h / 72h)
          </h2>
          <p className="text-xs sm:text-sm text-slate-400 mt-0.5">
            Transparent multi-factor risk scoring grounded in real WICPS incidents, confirmed &amp;
            provisional sightings, village proximity, and empirical time patterns.
          </p>
        </div>

        {/* Horizon Selector (24h / 48h / 72h) */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center bg-slate-900 border border-slate-800 p-1 rounded-xl">
            {([24, 48, 72] as ForecastHorizonHours[]).map((h) => (
              <button
                key={h}
                type="button"
                onClick={() => setHorizonHours(h)}
                className={`px-3.5 py-1.5 rounded-lg text-xs font-extrabold font-mono transition ${
                  horizonHours === h
                    ? 'bg-emerald-600 text-white shadow-xs'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                {h}h Forecast
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => void loadPredictionData(true)}
            className="px-3 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-xl border border-slate-700 text-xs font-bold inline-flex items-center gap-1.5 transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Filters & Transparent Baseline / Weather Disclosure Strip */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5">
              <Filter className="w-3.5 h-3.5 text-emerald-400" />
              <select
                aria-label="Filter prediction by division"
                value={selectedDivision}
                onChange={(e) => setSelectedDivision(e.target.value)}
                className="bg-transparent text-slate-200 focus:outline-hidden"
              >
                <option value="All Divisions" className="bg-slate-900">
                  All Divisions / Ranges
                </option>
                {DIVISION_OPTIONS.filter((d) => d.id !== 'All Divisions').map((opt) => (
                  <option key={opt.id} value={opt.id} className="bg-slate-900">
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-1.5 bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5">
              <Compass className="w-3.5 h-3.5 text-emerald-400" />
              <select
                aria-label="Filter prediction by species"
                value={selectedSpecies}
                onChange={(e) => setSelectedSpecies(e.target.value)}
                className="bg-transparent text-slate-200 focus:outline-hidden"
              >
                {SPECIES_FILTER_OPTIONS.map((sp) => (
                  <option key={sp} value={sp} className="bg-slate-900">
                    {sp === 'All' ? 'All Species' : sp}
                  </option>
                ))}
              </select>
            </div>

            {/* Production vs Isolated Synthetic Demo Sandbox Switcher */}
            <div className="inline-flex items-center bg-slate-950 border border-slate-800 p-0.5 rounded-lg">
              <button
                type="button"
                data-testid="forecast-mode-production"
                onClick={() => setDataMode('production')}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-bold transition ${
                  dataMode === 'production'
                    ? 'bg-emerald-600 text-white'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                <Lock className="w-3 h-3" />
                <span>Production (Verified Only)</span>
              </button>
              <button
                type="button"
                data-testid="forecast-mode-demo"
                onClick={() => setDataMode('demo')}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-bold transition ${
                  dataMode === 'demo'
                    ? 'bg-amber-600 text-white'
                    : 'text-slate-400 hover:text-amber-300'
                }`}
              >
                <FlaskConical className="w-3 h-3" />
                <span>Demo Sandbox (Synthetic)</span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
            <span className="px-2 py-1 rounded bg-slate-950 border border-slate-800 text-slate-300">
              Heuristic Score (0–100) • Not Calibrated Probability
            </span>
            <span className="px-2 py-1 rounded bg-slate-950 border border-slate-800 text-slate-400 flex items-center gap-1">
              <CloudOff className="w-3 h-3 text-amber-400" />
              <span>Weather Source: Unavailable (Omitted)</span>
            </span>
            {forecast?.dataFreshness && (
              <span className="px-2 py-1 rounded bg-slate-950 border border-slate-800 text-emerald-300 flex items-center gap-1">
                <Clock className="w-3 h-3" />
                <span>Data Freshness: {formatShortTimestamp(forecast.dataFreshness)}</span>
              </span>
            )}
          </div>
        </div>

        {/* Summary KPI Strip */}
        {forecast && (
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 pt-2 border-t border-slate-800/80 text-xs">
            <div className="bg-red-950/30 border border-red-800/60 rounded-xl p-2.5">
              <div className="text-[10px] font-mono uppercase text-red-400 font-bold">Critical Zones</div>
              <div className="text-xl font-extrabold text-red-300 font-mono">
                {forecast.summary.criticalZones}
              </div>
            </div>
            <div className="bg-orange-950/30 border border-orange-800/60 rounded-xl p-2.5">
              <div className="text-[10px] font-mono uppercase text-orange-400 font-bold">High Zones</div>
              <div className="text-xl font-extrabold text-orange-300 font-mono">
                {forecast.summary.highZones}
              </div>
            </div>
            <div className="bg-yellow-950/30 border border-yellow-800/60 rounded-xl p-2.5">
              <div className="text-[10px] font-mono uppercase text-yellow-400 font-bold">Medium Zones</div>
              <div className="text-xl font-extrabold text-yellow-300 font-mono">
                {forecast.summary.mediumZones}
              </div>
            </div>
            <div className="bg-emerald-950/30 border border-emerald-800/60 rounded-xl p-2.5">
              <div className="text-[10px] font-mono uppercase text-emerald-400 font-bold">Low Zones</div>
              <div className="text-xl font-extrabold text-emerald-300 font-mono">
                {forecast.summary.lowZones}
              </div>
            </div>
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-2.5 col-span-2 sm:col-span-1">
              <div className="text-[10px] font-mono uppercase text-slate-400 font-bold">
                {dataMode === 'demo' ? 'Synthetic Inputs' : 'Verified Real Inputs'}
              </div>
              <div className="text-xs font-mono text-slate-200 mt-1">
                {forecast.summary.totalIncidentsEvaluated} inc •{' '}
                {forecast.summary.totalConfirmedSightingsEvaluated} conf •{' '}
                {forecast.summary.totalProvisionalSightingsEvaluated} prov
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Phase 4 Data Readiness Gate / Isolated Synthetic Demo Banner */}
      {forecast?.dataReadiness && (
        <div
          data-testid="forecast-readiness-banner"
          className={`rounded-2xl border p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4 ${
            forecast.dataReadiness.isSyntheticDemo
              ? 'bg-amber-950/45 border-amber-600/70 text-amber-100'
              : `${getReadinessTone(forecast.dataReadiness.readinessStatus).bannerBg} ${
                  getReadinessTone(forecast.dataReadiness.readinessStatus).bannerBorder
                } text-slate-100`
          }`}
        >
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              {forecast.dataReadiness.isSyntheticDemo ? (
                <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-md text-[11px] font-mono font-bold bg-amber-600/90 text-white border border-amber-400/50">
                  <FlaskConical className="w-3.5 h-3.5" />
                  SYNTHETIC / DEMO SANDBOX
                </span>
              ) : (
                <span
                  className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-md text-[11px] font-mono font-bold border ${
                    getReadinessTone(forecast.dataReadiness.readinessStatus).badgeBg
                  } ${getReadinessTone(forecast.dataReadiness.readinessStatus).badgeText}`}
                >
                  <Database className="w-3.5 h-3.5" />
                  DATA READINESS: {forecast.dataReadiness.readinessStatus}
                </span>
              )}

              {forecast.dataReadiness.isSyntheticDemo ? (
                <span className="text-[11px] font-mono text-amber-200/90">
                  Isolated Sandbox Only • Excluded from Production
                </span>
              ) : (
                <span className="text-[11px] font-mono text-slate-300 tabular-nums">
                  Quality Score: {forecast.dataReadiness.dataQualityScore.toFixed(1)}/100
                </span>
              )}

              {forecast.dataReadiness.highCriticalAlertsSuppressed && (
                <span className="px-2 py-0.5 rounded text-[11px] font-mono font-semibold bg-red-950/70 text-red-300 border border-red-700/60">
                  High/Critical Auto-Alerts Suppressed
                </span>
              )}

              {!forecast.dataReadiness.isSyntheticDemo &&
                forecast.dataReadiness.demoRecordsExcludedCount > 0 && (
                  <span className="px-2 py-0.5 rounded text-[11px] font-mono text-slate-300 bg-slate-950/70 border border-slate-700">
                    {forecast.dataReadiness.demoRecordsExcludedCount} Demo Record(s) Quarantined
                  </span>
                )}
            </div>

            {forecast.dataReadiness.warningBanner && (
              <p className="text-xs leading-relaxed text-slate-200">
                {forecast.dataReadiness.warningBanner}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {forecast.dataReadiness.isSyntheticDemo ? (
              <button
                type="button"
                onClick={() => setDataMode('production')}
                className="px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white transition"
              >
                Return to Production Mode
              </button>
            ) : (
              onOpenDataReadiness && (
                <button
                  type="button"
                  onClick={onOpenDataReadiness}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-slate-900 hover:bg-slate-800 text-emerald-300 border border-emerald-700/60 transition"
                >
                  <Database className="w-3.5 h-3.5" />
                  <span>Open Data Readiness &amp; Import</span>
                </button>
              )
            )}
          </div>
        </div>
      )}

      {error && (
        <div className="p-3.5 bg-red-950/40 border border-red-800/70 rounded-xl text-xs text-red-200 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadPredictionData(true)}
            className="px-2.5 py-1 bg-red-800 hover:bg-red-700 text-white rounded font-bold"
          >
            Retry
          </button>
        </div>
      )}

      {notice && (
        <div className="p-3.5 bg-emerald-950/40 border border-emerald-700/70 rounded-xl text-xs text-emerald-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {/* MAIN SPLIT: Conflict Risk GIS Map + Selected Zone Explainability Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* GIS Risk Map */}
        <div className="lg:col-span-7 bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden shadow-md flex flex-col">
          <div className="px-4 py-2.5 bg-slate-950 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 font-bold text-white">
              <MapPin className="w-4 h-4 text-emerald-400" />
              <span>GIS Conflict Risk Map ({horizonHours}h Horizon)</span>
            </div>

            <div className="flex flex-wrap items-center gap-3 text-[11px]">
              <label className="inline-flex items-center gap-1 cursor-pointer text-slate-300">
                <input
                  type="checkbox"
                  checked={visibleLayers.riskZones}
                  onChange={(e) => setVisibleLayers((v) => ({ ...v, riskZones: e.target.checked }))}
                />
                <span>Risk Zones</span>
              </label>
              <label className="inline-flex items-center gap-1 cursor-pointer text-red-300">
                <input
                  type="checkbox"
                  checked={visibleLayers.historicalIncidents}
                  onChange={(e) =>
                    setVisibleLayers((v) => ({ ...v, historicalIncidents: e.target.checked }))
                  }
                />
                <span>Incidents</span>
              </label>
              <label className="inline-flex items-center gap-1 cursor-pointer text-emerald-300">
                <input
                  type="checkbox"
                  checked={visibleLayers.confirmedSightings}
                  onChange={(e) =>
                    setVisibleLayers((v) => ({ ...v, confirmedSightings: e.target.checked }))
                  }
                />
                <span>Confirmed</span>
              </label>
              <label className="inline-flex items-center gap-1 cursor-pointer text-amber-300">
                <input
                  type="checkbox"
                  checked={visibleLayers.provisionalSightings}
                  onChange={(e) =>
                    setVisibleLayers((v) => ({ ...v, provisionalSightings: e.target.checked }))
                  }
                />
                <span>Provisional</span>
              </label>
            </div>
          </div>

          <div className="relative flex-1 min-h-[460px] w-full">
            <div ref={mapContainerRef} className="w-full h-full min-h-[460px] z-0" />

            {loading && (
              <div className="absolute top-3 left-1/2 -translate-x-1/2 z-10 bg-slate-950/90 border border-emerald-700/60 px-3 py-1.5 rounded-lg text-xs text-emerald-200 flex items-center gap-2">
                <Loader2 className="w-3.5 h-3.5 animate-spin text-emerald-400" />
                <span>Computing {horizonHours}h risk forecast...</span>
              </div>
            )}

            {forecast && !loading && forecast.riskZones.length === 0 && (
              <div className="absolute top-3 left-3 right-3 z-10 bg-slate-950/95 border border-slate-700 rounded-xl p-3 text-xs text-slate-200 flex items-start gap-2 shadow-lg">
                <Info className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                <div>
                  <div className="font-bold">No Risk Zones Evaluated for Active Filters</div>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    {forecast.emptyStateReason ||
                      'No historical incidents or valid sightings found for the selected filter window.'}
                  </p>
                </div>
              </div>
            )}

            {/* Color Legend (Green=Low, Yellow=Medium, Orange=High, Red=Critical) */}
            <div className="absolute bottom-3 left-3 z-10 bg-slate-950/90 backdrop-blur-xs border border-slate-800 rounded-xl p-2.5 text-[11px] text-slate-300 space-y-1">
              <div className="font-bold text-white text-[10px] uppercase font-mono">
                Risk Category Legend (0–100 Heuristic)
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 rounded-xs bg-emerald-500 inline-block" /> Low (0–24)
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 rounded-xs bg-yellow-500 inline-block" /> Medium (25–49)
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 rounded-xs bg-orange-500 inline-block" /> High (50–74)
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 rounded-xs bg-red-500 inline-block" /> Critical (75–100)
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* Right: Risk Zone Explainability Inspector */}
        <div className="lg:col-span-5 bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
            <h3 className="text-sm font-bold text-white flex items-center gap-1.5">
              <Layers className="w-4 h-4 text-emerald-400" />
              <span>Risk Zone Explainability Inspector</span>
            </h3>
            {selectedZone && (
              <span
                className={`text-[10px] font-extrabold px-2 py-0.5 rounded border uppercase ${
                  getConflictRiskColor(selectedZone.riskCategory).badgeClass
                }`}
              >
                {selectedZone.riskCategory} • {selectedZone.riskScore}/100
              </span>
            )}
          </div>

          {selectedZone ? (
            <div className="space-y-4 text-xs">
              <div>
                <div className="text-base font-extrabold text-white">{selectedZone.zoneName}</div>
                <div className="text-[11px] text-slate-400 mt-0.5">
                  {selectedZone.dominantSpecies || 'Mixed Wildlife'} •{' '}
                  {selectedZone.forestRange || selectedZone.district || 'Operational Forest Sector'}
                </div>
                <div className="text-[11px] text-slate-500 mt-1">{selectedZone.areaPrecisionNote}</div>
                {selectedZone.provisionalOnlyCapped && (
                  <div className="mt-2 p-2 bg-amber-950/30 border border-amber-800/60 rounded-lg text-[11px] text-amber-200">
                    Score capped because only provisional (unconfirmed) sightings exist in this zone.
                  </div>
                )}
              </div>

              {/* 24h / 48h / 72h Horizon Comparison */}
              {zoneDetail && zoneDetail.horizonComparison.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-mono uppercase text-slate-400 font-bold">
                    Multi-Horizon Risk Comparison
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {zoneDetail.horizonComparison.map((hc) => {
                      const c = getConflictRiskColor(hc.riskCategory);
                      return (
                        <button
                          key={hc.horizonHours}
                          type="button"
                          onClick={() => setHorizonHours(hc.horizonHours)}
                          className={`p-2 rounded-xl border text-center transition ${
                            hc.horizonHours === horizonHours
                              ? 'bg-slate-800 border-emerald-500/70'
                              : 'bg-slate-950 border-slate-800 hover:border-slate-700'
                          }`}
                        >
                          <div className="text-[10px] font-mono text-slate-400">{hc.horizonHours}h</div>
                          <div className="text-sm font-extrabold font-mono text-white">
                            {hc.riskScore}
                          </div>
                          <div className={`text-[9px] font-bold uppercase ${c.badgeClass} rounded px-1 mt-0.5`}>
                            {hc.riskCategory}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Contributing Factors Breakdown */}
              <div className="space-y-2">
                <div className="text-[10px] font-mono uppercase text-slate-400 font-bold">
                  Contributing Factors Breakdown (Heuristic Points)
                </div>
                <div className="space-y-2.5 max-h-56 overflow-y-auto pr-1">
                  {selectedZone.contributingFactors.map((factor) => {
                    const pct =
                      factor.weight > 0
                        ? Math.min(100, Math.round((factor.contributionPoints / factor.weight) * 100))
                        : 0;
                    return (
                      <div
                        key={factor.factorKey}
                        className="p-2.5 bg-slate-950/80 border border-slate-800 rounded-xl space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-slate-200">{factor.label}</span>
                          <span className="font-mono text-emerald-300 font-bold">
                            +{factor.contributionPoints.toFixed(1)} / {factor.weight}
                          </span>
                        </div>
                        <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
                          <div
                            className="h-full bg-emerald-500 rounded-full"
                            style={{ width: `${pct}%` }}
                          />
                        </div>
                        <div className="text-[11px] text-slate-400">{factor.rawValue}</div>
                        <div className="text-[10px] text-slate-500">{factor.explanation}</div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Supporting Evidence Summary */}
              <div className="p-3 bg-slate-950/80 border border-slate-800 rounded-xl space-y-1 text-[11px] font-mono text-slate-300">
                <div className="text-[10px] uppercase text-slate-400 font-bold mb-1">
                  Supporting Evidence {loadingZoneDetail && '(Updating...)'}
                </div>
                <div>
                  Historical Incidents: {selectedZone.supportingEvidence.historicalIncidentsCount} (
                  {selectedZone.supportingEvidence.severeIncidentsCount} High/Critical)
                </div>
                <div>
                  Confirmed Sightings: {selectedZone.supportingEvidence.confirmedSightingsCount} •
                  Provisional: {selectedZone.supportingEvidence.provisionalSightingsCount}
                </div>
                {selectedZone.supportingEvidence.nearestVillageName && (
                  <div>
                    Nearest Village: {selectedZone.supportingEvidence.nearestVillageName}
                    {selectedZone.supportingEvidence.nearestVillageDistanceKm != null
                      ? ` (${selectedZone.supportingEvidence.nearestVillageDistanceKm.toFixed(2)} km)`
                      : ''}
                  </div>
                )}
                {selectedZone.supportingEvidence.kdeIntensity != null && (
                  <div>Spatial KDE Intensity: {selectedZone.supportingEvidence.kdeIntensity.toFixed(2)}</div>
                )}
              </div>
            </div>
          ) : (
            <div className="py-16 text-center text-xs text-slate-400">
              Select a predicted risk zone on the GIS map or in the ranked list below to inspect
              contributing factors and historical evidence.
            </div>
          )}
        </div>
      </div>

      {/* BOTTOM SPLIT: Ranked Predicted Risk Zones + Advisory Patrol Recommendations */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Ranked Risk Zones */}
        <div className="lg:col-span-5 bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-3">
          <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
            <h3 className="text-sm font-bold text-white flex items-center gap-1.5">
              <ShieldAlert className="w-4 h-4 text-orange-400" />
              <span>Ranked Predicted Risk Zones ({forecast?.riskZones.length ?? 0})</span>
            </h3>
            <span className="text-[10px] font-mono text-slate-400">{horizonHours}h Horizon</span>
          </div>

          {!forecast || forecast.riskZones.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">
              {forecast?.emptyStateReason || 'No risk zones available for the selected filters.'}
            </div>
          ) : (
            <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
              {forecast.riskZones.map((zone) => {
                const colorSpec = getConflictRiskColor(zone.riskCategory);
                const isSelected = zone.zoneId === selectedZoneId;
                return (
                  <button
                    key={zone.zoneId}
                    type="button"
                    onClick={() => setSelectedZoneId(zone.zoneId)}
                    className={`w-full text-left p-3 rounded-xl border transition space-y-1.5 ${
                      isSelected
                        ? 'bg-slate-800/90 border-emerald-500/70'
                        : 'bg-slate-950/70 border-slate-800 hover:border-slate-700'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-bold text-white truncate">{zone.zoneName}</span>
                      <span
                        className={`text-[10px] font-extrabold px-2 py-0.5 rounded border uppercase shrink-0 ${colorSpec.badgeClass}`}
                      >
                        {zone.riskCategory} • {zone.riskScore}
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-400 flex flex-wrap items-center gap-2 font-mono">
                      <span>{zone.dominantSpecies || 'Wildlife'}</span>
                      <span>•</span>
                      <span>{zone.supportingEvidence.historicalIncidentsCount} inc</span>
                      <span>•</span>
                      <span>{zone.supportingEvidence.confirmedSightingsCount} conf</span>
                      <span>•</span>
                      <span>{zone.supportingEvidence.provisionalSightingsCount} prov</span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Advisory Patrol Recommendations with Officer Acknowledge / Dismiss */}
        <div className="lg:col-span-7 bg-slate-900 border border-slate-800 rounded-2xl p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2.5">
            <div>
              <h3 className="text-sm font-bold text-white flex items-center gap-1.5">
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
                <span>Advisory Patrol Recommendations ({recommendations.length})</span>
              </h3>
              <p className="text-[11px] text-slate-400 mt-0.5">
                Advisory only — never auto-dispatches officers or modifies Patrol/Incident records.
              </p>
            </div>

            <select
              aria-label="Filter patrol recommendations by status"
              value={recStatusFilter}
              onChange={(e) => setRecStatusFilter(e.target.value)}
              className="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1 text-xs text-slate-200 focus:outline-hidden"
            >
              <option value="All" className="bg-slate-900">All Statuses</option>
              <option value="pending" className="bg-slate-900">Pending Review</option>
              <option value="acknowledged" className="bg-slate-900">Acknowledged</option>
              <option value="dismissed" className="bg-slate-900">Dismissed</option>
            </select>
          </div>

          {recommendations.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">
              No Medium, High, or Critical patrol recommendations for the active {horizonHours}h
              filter.
            </div>
          ) : (
            <div className="space-y-3 max-h-96 overflow-y-auto pr-1">
              {recommendations.map((rec) => {
                const colorSpec = getConflictRiskColor(rec.priority);
                return (
                  <div
                    key={rec.recommendationKey}
                    className="p-3.5 bg-slate-950/80 border border-slate-800 rounded-xl space-y-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className={`text-[10px] font-extrabold px-2 py-0.5 rounded border uppercase ${colorSpec.badgeClass}`}
                        >
                          {rec.priority} ({rec.riskScore}/100)
                        </span>
                        <span className="font-bold text-white truncate">{rec.zoneName}</span>
                      </div>

                      <span
                        className={`text-[10px] font-mono uppercase px-2 py-0.5 rounded border ${
                          rec.status === 'acknowledged'
                            ? 'bg-emerald-950 text-emerald-300 border-emerald-700/70'
                            : rec.status === 'dismissed'
                            ? 'bg-slate-900 text-slate-400 border-slate-700'
                            : 'bg-amber-950 text-amber-300 border-amber-700/70'
                        }`}
                      >
                        {rec.status}
                      </span>
                    </div>

                    <p className="text-slate-300 leading-relaxed">{rec.rationale}</p>

                    <div className="text-[11px] font-mono text-slate-400 flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span>Window: {rec.recommendedWindow}</span>
                      {rec.dominantSpecies && <span>Species: {rec.dominantSpecies}</span>}
                    </div>

                    {rec.actedBy && (
                      <div className="p-2 bg-slate-900/90 border border-slate-800 rounded-lg text-[11px] text-slate-300">
                        <span className="font-semibold text-white">{rec.status.toUpperCase()}</span> by{' '}
                        <span className="font-mono text-emerald-300">{rec.actedBy}</span> on{' '}
                        {formatShortTimestamp(rec.actedAt)}
                        {rec.actionReason && ` — "${rec.actionReason}"`}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        onClick={() => {
                          setActionTarget({ rec, action: 'acknowledge' });
                          setActionReason('');
                          setActionNotes('');
                        }}
                        className="px-2.5 py-1 bg-emerald-700 hover:bg-emerald-600 text-white rounded-lg text-[11px] font-bold inline-flex items-center gap-1 transition"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Acknowledge</span>
                      </button>

                      <button
                        type="button"
                        onClick={() => {
                          setActionTarget({ rec, action: 'dismiss' });
                          setActionReason('');
                          setActionNotes('');
                        }}
                        className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 rounded-lg text-[11px] font-bold inline-flex items-center gap-1 transition"
                      >
                        <XCircle className="w-3.5 h-3.5" />
                        <span>Dismiss</span>
                      </button>

                      <button
                        type="button"
                        onClick={() => setSelectedZoneId(rec.zoneId)}
                        className="ml-auto text-[11px] text-emerald-400 hover:text-emerald-300 font-semibold"
                      >
                        Inspect Risk Zone →
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Officer Acknowledge / Dismiss Confirmation Modal */}
      {actionTarget && (
        <div className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-md w-full p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <h4 className="text-sm font-extrabold text-white">
                {actionTarget.action === 'acknowledge'
                  ? 'Acknowledge Advisory Patrol Recommendation'
                  : 'Dismiss Advisory Patrol Recommendation'}
              </h4>
              <button
                type="button"
                onClick={() => setActionTarget(null)}
                className="text-slate-400 hover:text-white"
              >
                <XCircle className="w-4 h-4" />
              </button>
            </div>

            <div className="text-xs text-slate-300 space-y-1">
              <div className="font-bold text-white">{actionTarget.rec.zoneName}</div>
              <div className="font-mono text-slate-400">
                {actionTarget.rec.horizonHours}h Horizon • Score {actionTarget.rec.riskScore}/100 (
                {actionTarget.rec.riskCategory})
              </div>
              <p className="text-[11px] text-slate-400 pt-1">
                Recording this review logs your officer decision in WICPS audit history without
                auto-dispatching patrols or modifying confirmed incidents.
              </p>
            </div>

            <div className="space-y-2.5 text-xs">
              <div>
                <label className="block text-[11px] font-bold text-slate-300 mb-1">
                  Officer Reason (optional)
                </label>
                <input
                  type="text"
                  value={actionReason}
                  onChange={(e) => setActionReason(e.target.value)}
                  placeholder={
                    actionTarget.action === 'acknowledge'
                      ? 'e.g., Added to evening beat patrol briefing'
                      : 'e.g., Area already verified clear by beat guard'
                  }
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white focus:border-emerald-500 focus:outline-hidden"
                />
              </div>

              <div>
                <label className="block text-[11px] font-bold text-slate-300 mb-1">
                  Field Notes (optional)
                </label>
                <textarea
                  rows={2}
                  value={actionNotes}
                  onChange={(e) => setActionNotes(e.target.value)}
                  placeholder="Additional operational context..."
                  className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-white focus:border-emerald-500 focus:outline-hidden"
                />
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800">
              <button
                type="button"
                disabled={submittingAction}
                onClick={() => setActionTarget(null)}
                className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={submittingAction}
                onClick={() => void handleSubmitPatrolAction()}
                className={`px-3.5 py-1.5 rounded-lg text-white text-xs font-bold inline-flex items-center gap-1.5 ${
                  actionTarget.action === 'acknowledge'
                    ? 'bg-emerald-600 hover:bg-emerald-500'
                    : 'bg-amber-700 hover:bg-amber-600'
                }`}
              >
                {submittingAction && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>
                  {actionTarget.action === 'acknowledge' ? 'Confirm Acknowledge' : 'Confirm Dismiss'}
                </span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
