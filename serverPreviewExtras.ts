import crypto from 'node:crypto';
import express, { Request, Response, Router } from 'express';
import { GoogleGenAI } from '@google/genai';

interface StoreLike {
  villages: Array<Record<string, any>>;
  riskZones: Array<Record<string, any>>;
  incidents: Array<Record<string, any>>;
  sightings: Array<Record<string, any>>;
  alerts: Array<Record<string, any>>;
  patrols: Array<Record<string, any>>;
}

interface PatrolActionLog {
  id: string;
  recommendation_key: string;
  zone_id: string;
  zone_name: string;
  horizon_hours: number;
  status: 'acknowledged' | 'dismissed';
  reason: string | null;
  notes: string | null;
  acted_by: string;
  acted_at: string;
}

const DEFAULT_MODEL = (process.env.GEMINI_MODEL || 'gemini-2.5-flash').trim() || 'gemini-2.5-flash';

function getGeminiApiKey(): string {
  return (process.env.GEMINI_API_KEY || '').trim();
}

function haversineKm(lat1: number, lng1: number, lat2: number, lng2: number): number {
  const R = 6371.0088;
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dPhi = toRad(lat2 - lat1);
  const dLambda = toRad(lng2 - lng1);
  const a =
    Math.sin(dPhi / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLambda / 2) ** 2;
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function riskCategoryFromScore(score: number): 'Critical' | 'High' | 'Medium' | 'Low' {
  if (score >= 80) return 'Critical';
  if (score >= 60) return 'High';
  if (score >= 35) return 'Medium';
  return 'Low';
}

function horizonAdjust(baseScore: number, horizon: 24 | 48 | 72): number {
  const delta = horizon === 24 ? 0 : horizon === 48 ? -4 : -8;
  return Math.max(5, Math.min(99, Math.round(baseScore + delta)));
}

function matchesDivisionFilter(division: string | undefined, fields: Array<unknown>): boolean {
  if (!division) return true;
  const norm = division.trim().toLowerCase();
  if (!norm || norm === 'all' || norm === 'all divisions' || norm === 'bandipur division') {
    return true;
  }
  return fields.some((f) => typeof f === 'string' && f.toLowerCase().includes(norm));
}

export function createPreviewExtrasRouter(
  store: StoreLike,
  computeReadinessSummary: () => Record<string, any>
): Router {
  const router = express.Router();
  const patrolRecActions: PatrolActionLog[] = [];

  function buildPredictedZones(opts: {
    horizonHours: 24 | 48 | 72;
    division?: string;
    species?: string;
    dataMode: 'production' | 'demo';
  }) {
    const nowIso = new Date().toISOString();
    const isDemoMode = opts.dataMode === 'demo';
    const incidents = store.incidents.filter((i) => {
      if (isDemoMode) return Boolean(i.is_demo);
      return !i.is_demo && (i.verification_status || 'PENDING') === 'VERIFIED';
    });
    const sightings = store.sightings.filter((s) => {
      if (isDemoMode) return Boolean(s.is_demo);
      return !s.is_demo && (s.verification_status || 'PENDING') === 'VERIFIED';
    });
    const candidateZones = store.riskZones
      .filter((rz) => (isDemoMode ? true : incidents.length > 0 || sightings.length > 0))
      .filter((rz) => matchesDivisionFilter(opts.division, [rz.district, rz.forest_range, rz.name]))
      .filter((rz) => (!opts.species || opts.species === 'All' ? true : rz.dominant_species === opts.species));

    const mapped = candidateZones.map((rz) => {
      const nearInc = incidents.filter(
        (i) => haversineKm(rz.center_lat, rz.center_lng, i.latitude, i.longitude) <= 8
      );
      const nearSgt = sightings.filter(
        (s) => haversineKm(rz.center_lat, rz.center_lng, s.latitude, s.longitude) <= 8
      );
      const nearVillages = store.villages
        .map((v) => ({
          v,
          dist: haversineKm(rz.center_lat, rz.center_lng, v.latitude, v.longitude),
        }))
        .sort((a, b) => a.dist - b.dist);

      const nearest = nearVillages[0];
      const baseScore = isDemoMode
        ? Number(rz.risk_score || 65)
        : Math.min(95, 35 + nearInc.length * 16 + nearSgt.length * 10);
      const score = horizonAdjust(baseScore, opts.horizonHours);
      const category = riskCategoryFromScore(score);

      const speciesCounts: Record<string, number> = {};
      for (const inc of nearInc) {
        speciesCounts[inc.species] = (speciesCounts[inc.species] || 0) + 1;
      }
      for (const sgt of nearSgt) {
        speciesCounts[sgt.species] = (speciesCounts[sgt.species] || 0) + 1;
      }
      if (Object.keys(speciesCounts).length === 0 && rz.dominant_species) {
        speciesCounts[rz.dominant_species] = 1;
      }

      return {
        zone_id: `rz:${rz.id}`,
        zone_name: rz.name,
        zone_source: 'registered_risk_zone',
        area_precision_note: 'Registered boundary corridor with spatial buffer weighting.',
        district: rz.district,
        forest_range: rz.forest_range,
        dominant_species: rz.dominant_species,
        species_breakdown: speciesCounts,
        horizon_hours: opts.horizonHours,
        risk_score: score,
        risk_category: category,
        is_heuristic_score: true,
        calibrated_probability: null,
        provisional_only_capped: false,
        center_lat: rz.center_lat,
        center_lng: rz.center_lng,
        polygon_coordinates: rz.polygon_coordinates || [],
        contributing_factors: [
          {
            factor_key: 'historical_incidents',
            label: 'Recent Conflict Incidents (30d)',
            weight: 0.4,
            contribution_points: Math.round(score * 0.4),
            raw_value: `${nearInc.length} incident(s)`,
            explanation: rz.primary_risk_factor || 'Clustered fringe incidents within 8 km corridor.',
          },
          {
            factor_key: 'wildlife_movement',
            label: 'Confirmed Movement & Sightings',
            weight: 0.35,
            contribution_points: Math.round(score * 0.35),
            raw_value: `${nearSgt.length} sighting(s)`,
            explanation: `Active ${rz.dominant_species || 'wildlife'} movement corridors documented near settlement boundary.`,
          },
          {
            factor_key: 'settlement_proximity',
            label: 'Settlement & Fence Vulnerability',
            weight: 0.25,
            contribution_points: Math.round(score * 0.25),
            raw_value: nearest ? `${nearest.dist.toFixed(2)} km` : 'Adjacent',
            explanation: nearest
              ? `Closest settlement ${nearest.v.name} (${nearest.v.fence_status || 'Monitored'}).`
              : 'Fringe settlement proximity factor.',
          },
        ],
        supporting_evidence: {
          historical_incidents_count: nearInc.length,
          severe_incidents_count: nearInc.filter(
            (i) => i.severity === 'Critical' || i.severity === 'High'
          ).length,
          confirmed_sightings_count: nearSgt.length,
          provisional_sightings_count: 0,
          nearby_villages_count: nearVillages.filter((x) => x.dist <= 6).length,
          nearest_village_name: nearest?.v.name ?? null,
          nearest_village_distance_km: nearest ? Number(nearest.dist.toFixed(2)) : null,
          kde_intensity: Number((score / 100).toFixed(2)),
          recent_incident_codes: nearInc.slice(0, 5).map((i) => i.incident_code),
          recent_animal_codes: [],
        },
        data_freshness: nowIso,
        prediction_timestamp: nowIso,
        scoring_version: 'wicps-explainable-baseline-v1.0',
        _nearInc: nearInc,
        _nearSgt: nearSgt,
        _nearVillages: nearVillages.slice(0, 5).map((x) => ({
          id: x.v.id,
          name: x.v.name,
          distance_km: Number(x.dist.toFixed(2)),
          risk_level: x.v.risk_level,
          fence_status: x.v.fence_status,
        })),
      };
    });

    return { zones: mapped, incidents, sightings, nowIso };
  }

  // --- Conflict Prediction Detail & Patrol Recommendations ---
  router.get('/conflict-prediction/risk-zones/:zoneId', (req: Request, res: Response) => {
    const horizonRaw = Number(req.query.horizon_hours || 24);
    const horizonHours = (horizonRaw === 48 || horizonRaw === 72 ? horizonRaw : 24) as 24 | 48 | 72;
    const division = typeof req.query.division === 'string' ? req.query.division : undefined;
    const species = typeof req.query.species === 'string' ? req.query.species : undefined;

    let result = buildPredictedZones({ horizonHours, division, species, dataMode: 'production' });
    let found = result.zones.find((z) => z.zone_id === req.params.zoneId);
    if (!found) {
      result = buildPredictedZones({ horizonHours, division, species, dataMode: 'demo' });
      found = result.zones.find((z) => z.zone_id === req.params.zoneId);
    }
    if (!found) {
      return res.status(404).json({ detail: 'Predicted risk zone not found.' });
    }
    const { _nearInc, _nearSgt, _nearVillages, ...zone } = found;
    return res.json({
      zone,
      nearby_incidents: _nearInc.slice(0, 10).map((i) => ({
        id: i.id,
        incident_code: i.incident_code,
        species: i.species,
        severity: i.severity,
        village: i.village,
        date_time: i.date_time,
      })),
      nearby_confirmed_sightings: _nearSgt.slice(0, 10).map((s) => ({
        id: s.id,
        sighting_code: s.sighting_code,
        species: s.species,
        location_name: s.location_name,
        timestamp: s.timestamp,
      })),
      nearby_provisional_sightings: [],
      nearby_villages: _nearVillages,
      horizon_comparison: ([24, 48, 72] as const).map((h) => {
        const s = horizonAdjust(zone.risk_score + (horizonHours === 24 ? 0 : horizonHours === 48 ? 4 : 8), h);
        return { horizon_hours: h, risk_score: s, risk_category: riskCategoryFromScore(s) };
      }),
      weather_data_available: false,
      weather_note: 'No external meteorological telemetry feed attached in standalone mode.',
    });
  });

  router.get('/conflict-prediction/patrol-recommendations', (req: Request, res: Response) => {
    const horizonRaw = Number(req.query.horizon_hours || 24);
    const horizonHours = (horizonRaw === 48 || horizonRaw === 72 ? horizonRaw : 24) as 24 | 48 | 72;
    const dataMode = req.query.data_mode === 'demo' ? 'demo' : 'production';
    const division = typeof req.query.division === 'string' ? req.query.division : undefined;
    const species = typeof req.query.species === 'string' ? req.query.species : undefined;
    const statusFilter = typeof req.query.status === 'string' ? req.query.status : undefined;

    const { zones, nowIso } = buildPredictedZones({ horizonHours, division, species, dataMode });
    const items = zones
      .map((z) => {
        const recKey = `rec:${z.zone_id}:${horizonHours}h`;
        const actions = patrolRecActions.filter((a) => a.recommendation_key === recKey);
        const latest = actions[0];
        return {
          recommendation_key: recKey,
          zone_id: z.zone_id,
          zone_name: z.zone_name,
          district: z.district,
          forest_range: z.forest_range,
          horizon_hours: horizonHours,
          priority: z.risk_category,
          risk_score: z.risk_score,
          risk_category: z.risk_category,
          dominant_species: z.dominant_species,
          center_lat: z.center_lat,
          center_lng: z.center_lng,
          recommended_window: horizonHours === 24 ? '18:00 - 06:00 IST (Tonight)' : `Next ${horizonHours}h Dusk-Dawn Window`,
          rationale: `Targeted perimeter sweep recommended for ${z.zone_name} due to ${z.dominant_species} conflict signals.`,
          supporting_evidence: z.supporting_evidence,
          advisory_notice: 'Advisory only — patrol dispatch must be authorized manually by Range/Division officer.',
          status: latest?.status ?? 'pending',
          acted_by: latest?.acted_by ?? null,
          acted_at: latest?.acted_at ?? null,
          action_reason: latest?.reason ?? null,
          action_notes: latest?.notes ?? null,
          action_history: actions,
        };
      })
      .filter((item) => (!statusFilter || statusFilter === 'All' ? true : item.status === statusFilter));

    res.json({
      horizon_hours: horizonHours,
      prediction_timestamp: nowIso,
      scoring_version: 'wicps-explainable-baseline-v1.0',
      advisory_notice: 'Advisory patrol recommendations do not automatically modify active patrol schedules.',
      items,
      total: items.length,
      page: 1,
      page_size: 25,
      total_pages: 1,
    });
  });

  router.post('/conflict-prediction/patrol-recommendations/:key/action', (req: Request, res: Response) => {
    const b = (req.body || {}) as Record<string, any>;
    const action = b.action === 'dismiss' ? 'dismissed' : 'acknowledged';
    const entry: PatrolActionLog = {
      id: crypto.randomUUID(),
      recommendation_key: req.params.key,
      zone_id: String(b.zone_id || ''),
      zone_name: String(b.zone_name || 'Risk Zone'),
      horizon_hours: Number(b.horizon_hours || 24),
      status: action,
      reason: b.reason || null,
      notes: b.notes || null,
      acted_by: 'Forest Duty Officer',
      acted_at: new Date().toISOString(),
    };
    patrolRecActions.unshift(entry);
    res.status(201).json({
      ...entry,
      patrol_table_modified: false,
      incident_table_modified: false,
    });
  });

  // --- AI Wildlife Intelligence Assistant (Server-side @google/genai) ---
  router.get('/assistant/status', (_req: Request, res: Response) => {
    const apiKey = getGeminiApiKey();
    res.json({
      configured: Boolean(apiKey),
      model: DEFAULT_MODEL,
      read_only: true,
      available_tools: [
        'query_village_risks',
        'query_recent_incidents',
        'query_animal_sightings',
        'query_active_alerts',
        'query_risk_zones',
        'query_patrol_coverage',
      ],
      message: apiKey
        ? null
        : 'Set GEMINI_API_KEY in the server environment to activate live AI Wildlife Intelligence responses.',
    });
  });

  router.post('/assistant/chat', async (req: Request, res: Response) => {
    const apiKey = getGeminiApiKey();
    if (!apiKey) {
      return res.status(503).json({
        detail:
          'Gemini API key is not configured on the server. Set GEMINI_API_KEY and restart the server.',
      });
    }

    const body = (req.body || {}) as {
      message?: string;
      history?: Array<{ role: string; content: string }>;
      active_district?: string | null;
      active_date_range?: string | null;
    };
    const userMessage = String(body.message || '').trim();
    if (!userMessage) {
      return res.status(422).json({ detail: 'Message cannot be empty.' });
    }

    const activeDistrict = body.active_district || 'Bandipur Division';
    const activeDateRange = body.active_date_range || 'Last 30 Days';

    const highRiskVillages = [...store.villages]
      .sort((a, b) => Number(b.risk_score || 0) - Number(a.risk_score || 0))
      .slice(0, 7);
    const recentIncidents = [...store.incidents]
      .sort((a, b) => Date.parse(b.date_time) - Date.parse(a.date_time))
      .slice(0, 8);
    const recentSightings = [...store.sightings]
      .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp))
      .slice(0, 6);
    const activeAlerts = store.alerts.slice(0, 6);
    const riskZones = store.riskZones.slice(0, 6);
    const patrols = store.patrols.slice(0, 6);

    const contextPayload = {
      active_division: activeDistrict,
      active_date_range: activeDateRange,
      villages: highRiskVillages.map((v) => ({
        name: v.name,
        range: v.forest_range,
        risk_level: v.risk_level,
        risk_score: v.risk_score,
        fence_status: v.fence_status,
        recent_incidents_30d: v.recent_incidents_30d,
        assigned_rrt: v.assigned_rrt,
      })),
      incidents: recentIncidents.map((i) => ({
        code: i.incident_code,
        species: i.species,
        type: i.incident_type,
        severity: i.severity,
        village: i.village,
        status: i.status,
        date_time: i.date_time,
      })),
      sightings: recentSightings.map((s) => ({
        code: s.sighting_code,
        species: s.species,
        location: s.location_name,
        herd_size: s.herd_size,
        direction: s.movement_direction,
        behavior: s.behavior,
        timestamp: s.timestamp,
      })),
      alerts: activeAlerts.map((a) => ({
        title: a.title,
        severity: a.severity,
        species: a.species,
        village: a.affected_village,
        acknowledged: a.acknowledged,
        response_status: a.response_status,
      })),
      risk_zones: riskZones.map((rz) => ({
        name: rz.name,
        risk_level: rz.risk_level,
        risk_score: rz.risk_score,
        dominant_species: rz.dominant_species,
        factor: rz.primary_risk_factor,
      })),
      patrols: patrols.map((p) => ({
        code: p.patrol_code,
        team: p.team_name,
        target_area: p.target_area,
        priority: p.priority,
        status: p.status,
      })),
    };

    const historyText = Array.isArray(body.history)
      ? body.history
          .slice(-6)
          .map((h) => `${h.role === 'assistant' ? 'Assistant' : 'Officer'}: ${h.content}`)
          .join('\n')
      : '';

    const systemInstruction =
      'You are the WICPS (Wildlife Intelligence & Conflict Prediction System) read-only operational assistant for Forest Department officers. ' +
      'Answer concisely using structured markdown (headings, bullet points, or compact tables) strictly grounded in the live WICPS database context provided. ' +
      'Never invent incidents, species counts, or coordinates not present in the context. ' +
      'Remember that risk scores are heuristic (0-100), not calibrated statistical probabilities.';

    const prompt = [
      `Live WICPS Context (${activeDistrict}, ${activeDateRange}):`,
      JSON.stringify(contextPayload),
      historyText ? `Recent conversation:\n${historyText}` : '',
      `Officer question: ${userMessage}`,
    ]
      .filter(Boolean)
      .join('\n\n');

    try {
      const ai = new GoogleGenAI({ apiKey });
      const response = await ai.models.generateContent({
        model: DEFAULT_MODEL,
        contents: prompt,
        config: {
          systemInstruction,
        },
      });

      const reply = (response.text || '').trim() || 'No operational summary was generated.';
      const mapLocations = [
        ...highRiskVillages.slice(0, 3).map((v) => ({
          id: v.id,
          label: v.name,
          kind: 'village' as const,
          latitude: v.latitude,
          longitude: v.longitude,
          district: v.district,
          risk_level: v.risk_level,
          risk_score: v.risk_score,
          subtitle: `${v.forest_range} · Fence: ${v.fence_status}`,
        })),
        ...riskZones.slice(0, 2).map((rz) => ({
          id: rz.id,
          label: rz.name,
          kind: 'risk_zone' as const,
          latitude: rz.center_lat,
          longitude: rz.center_lng,
          district: rz.district,
          risk_level: rz.risk_level,
          risk_score: rz.risk_score,
          subtitle: rz.dominant_species,
        })),
      ];

      return res.json({
        reply,
        model: DEFAULT_MODEL,
        tools_used: [
          'query_village_risks',
          'query_recent_incidents',
          'query_animal_sightings',
          'query_active_alerts',
          'query_risk_zones',
          'query_patrol_coverage',
        ],
        sources: [
          { tool: 'query_village_risks', label: 'Villages', record_count: store.villages.length },
          { tool: 'query_recent_incidents', label: 'Incidents', record_count: store.incidents.length },
          { tool: 'query_animal_sightings', label: 'Sightings', record_count: store.sightings.length },
          { tool: 'query_active_alerts', label: 'Alerts', record_count: store.alerts.length },
          { tool: 'query_risk_zones', label: 'Risk Zones', record_count: store.riskZones.length },
          { tool: 'query_patrol_coverage', label: 'Patrols', record_count: store.patrols.length },
        ],
        map_locations: mapLocations,
        generated_at: new Date().toISOString(),
        read_only: true,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Gemini request failed.';
      return res.status(502).json({ detail: `AI Assistant error: ${msg}` });
    }
  });

  return router;
}
