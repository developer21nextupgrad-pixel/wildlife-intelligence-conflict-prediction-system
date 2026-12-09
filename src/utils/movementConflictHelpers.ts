import {
  ConflictRiskCategory,
  MovementObservation,
  MovementTrajectorySegment,
  PatrolRecommendation,
  PredictedConflictRiskZone,
} from '../types';

export interface RiskColorSpec {
  stroke: string;
  fill: string;
  badgeClass: string;
  barClass: string;
  label: string;
}

/**
 * Standard WICPS Conflict Risk Palette:
 * Green = Low, Yellow = Medium, Orange = High, Red = Critical.
 */
export function getConflictRiskColor(category: ConflictRiskCategory | string): RiskColorSpec {
  const norm = (category || 'Low').trim().toLowerCase();
  if (norm === 'critical') {
    return {
      stroke: '#dc2626',
      fill: '#ef4444',
      badgeClass: 'bg-red-950/90 text-red-300 border-red-700/80',
      barClass: 'bg-red-500',
      label: 'Critical',
    };
  }
  if (norm === 'high') {
    return {
      stroke: '#ea580c',
      fill: '#f97316',
      badgeClass: 'bg-orange-950/90 text-orange-300 border-orange-700/80',
      barClass: 'bg-orange-500',
      label: 'High',
    };
  }
  if (norm === 'medium' || norm === 'moderate') {
    return {
      stroke: '#ca8a04',
      fill: '#eab308',
      badgeClass: 'bg-yellow-950/90 text-yellow-300 border-yellow-700/80',
      barClass: 'bg-yellow-500',
      label: 'Medium',
    };
  }
  return {
    stroke: '#16a34a',
    fill: '#22c55e',
    badgeClass: 'bg-emerald-950/90 text-emerald-300 border-emerald-700/80',
    barClass: 'bg-emerald-500',
    label: 'Low',
  };
}

export function formatDisplacementSummary(
  totalKm: number,
  confirmedMappedCount: number,
  insufficientObservations: boolean
): string {
  if (insufficientObservations || confirmedMappedCount < 2) {
    return confirmedMappedCount === 1
      ? 'Insufficient confirmed points (1 mapped observation) — displacement not calculated'
      : 'Insufficient confirmed observations with valid coordinates';
  }
  return `${totalKm.toFixed(2)} km total straight-line inferred displacement (${confirmedMappedCount} confirmed points)`;
}

export function formatApparentRate(segment: MovementTrajectorySegment): string {
  if (segment.apparentDisplacementKmh === null || segment.apparentDisplacementKmh === undefined) {
    if (segment.flags.includes('implausible_displacement_rate')) {
      return 'Omitted (implausible jump)';
    }
    if (segment.flags.includes('duplicate_timestamp') || segment.flags.includes('duplicate_timestamp_spatial_conflict')) {
      return 'Omitted (same timestamp)';
    }
    return 'Not applicable';
  }
  return `${segment.apparentDisplacementKmh.toFixed(1)} km/h (inferred)`;
}

export function formatHmmStateLabel(state?: string | null): string {
  switch ((state || '').toLowerCase()) {
    case 'resident_foraging':
      return 'Local / Resident Activity (Advisory)';
    case 'corridor_transit':
      return 'Corridor Transit (Advisory)';
    case 'wide_ranging':
      return 'Wide-Ranging Displacement (Advisory)';
    default:
      return 'Not Evaluated';
  }
}

export function formatMovementSourceLabel(sourceType: string): string {
  switch ((sourceType || '').toLowerCase()) {
    case 'image':
      return 'Image Detection';
    case 'video':
      return 'Video Detection';
    case 'cctv':
      return 'Live CCTV';
    case 'field':
      return 'Field Sighting';
    default:
      return sourceType || 'Observation';
  }
}

export function getObservationConfidenceBadge(obs: Pick<MovementObservation, 'confidenceCategory' | 'reviewStatus'>): {
  label: string;
  className: string;
} {
  if (obs.confidenceCategory === 'confirmed') {
    return {
      label: obs.reviewStatus === 'verified' ? 'Confirmed (Verified)' : 'Confirmed',
      className: 'bg-emerald-950/90 text-emerald-300 border-emerald-700/80',
    };
  }
  if (obs.confidenceCategory === 'provisional') {
    return {
      label: obs.reviewStatus === 'needs_review' ? 'Provisional • Needs Review' : 'Provisional (Unconfirmed)',
      className: 'bg-amber-950/90 text-amber-300 border-amber-700/80',
    };
  }
  return {
    label: 'Excluded',
    className: 'bg-slate-900 text-slate-400 border-slate-700',
  };
}

export function summarizePredictedRiskZones(zones: PredictedConflictRiskZone[]): {
  criticalCount: number;
  highCount: number;
  mediumCount: number;
  lowCount: number;
  highestZone: PredictedConflictRiskZone | null;
} {
  let criticalCount = 0;
  let highCount = 0;
  let mediumCount = 0;
  let lowCount = 0;
  let highestZone: PredictedConflictRiskZone | null = null;

  for (const z of zones) {
    if (z.riskCategory === 'Critical') criticalCount += 1;
    else if (z.riskCategory === 'High') highCount += 1;
    else if (z.riskCategory === 'Medium') mediumCount += 1;
    else lowCount += 1;

    if (!highestZone || z.riskScore > highestZone.riskScore) {
      highestZone = z;
    }
  }

  return { criticalCount, highCount, mediumCount, lowCount, highestZone };
}

export function applyPatrolRecommendationActionLocally(
  recommendations: PatrolRecommendation[],
  recommendationKey: string,
  update: {
    id: string;
    status: 'acknowledged' | 'dismissed';
    actedBy: string;
    actedAt: string;
    reason?: string | null;
    notes?: string | null;
  }
): PatrolRecommendation[] {
  return recommendations.map((rec) => {
    if (rec.recommendationKey !== recommendationKey) return rec;
    return {
      ...rec,
      status: update.status,
      actedBy: update.actedBy,
      actedAt: update.actedAt,
      actionReason: update.reason ?? null,
      actionNotes: update.notes ?? null,
      actionHistory: [
        {
          id: update.id,
          status: update.status,
          reason: update.reason ?? null,
          notes: update.notes ?? null,
          actedBy: update.actedBy,
          actedAt: update.actedAt,
        },
        ...rec.actionHistory,
      ],
    };
  });
}

export function formatShortTimestamp(value?: string | null): string {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString('en-IN', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}
