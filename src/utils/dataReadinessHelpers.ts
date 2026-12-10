/**
 * Pure, deterministic helpers for WICPS Phase 4:
 * Data Readiness scoring, CSV formula-injection neutralization,
 * GPS integrity validation, suspicious movement-jump detection, and RBAC checks.
 */

import type {
  DataQualityFactor,
  DataReadinessSummary,
  ReadinessRequirementCheck,
  ReadinessStatus,
  VerificationStatus,
} from '../types';

export const MIN_VERIFIED_INCIDENTS_FOR_READY = 20;
export const MIN_VERIFIED_SIGHTINGS_FOR_READY = 30;
export const MIN_GPS_VALID_PERCENT_FOR_READY = 90;
export const MIN_REVIEW_COMPLETION_PERCENT_FOR_READY = 80;
export const MIN_QUALITY_SCORE_FOR_READY = 70;

export const INDIA_LAT_MIN = 6.5;
export const INDIA_LAT_MAX = 37.5;
export const INDIA_LNG_MIN = 68.0;
export const INDIA_LNG_MAX = 97.5;

export const SUSPICIOUS_JUMP_SPEED_KMH = 80;
export const SUSPICIOUS_JUMP_MIN_DIST_KM = 20;
export const SUSPICIOUS_JUMP_MAX_HOURS = 6;

const FORMULA_PREFIXES = new Set(['=', '+', '-', '@', '\t', '\r']);

export function hasCsvFormulaInjection(value: unknown): boolean {
  if (value === null || value === undefined) return false;
  const text = String(value);
  if (!text) return false;
  return FORMULA_PREFIXES.has(text[0]);
}

/**
 * Neutralize spreadsheet formula prefixes (=, +, -, @, \t, \r) so exported or
 * imported cells cannot trigger DDE/formula execution in Excel or Calc.
 * Preserves signed numeric strings like "-12.4" or "+28.5".
 */
export function neutralizeCsvFormula(value: unknown): string {
  if (value === null || value === undefined) return '';
  const text = String(value);
  if (!text) return '';
  if ((text[0] === '-' || text[0] === '+') && /^-?\+?\d+(\.\d+)?$/.test(text.trim())) {
    return text;
  }
  if (FORMULA_PREFIXES.has(text[0])) {
    return `'${text}`;
  }
  return text;
}

/** Escape and formula-neutralize a single cell for safe RFC 4180 CSV export. */
export function escapeSafeCsvCell(value: unknown): string {
  const safe = neutralizeCsvFormula(value);
  return `"${safe.replace(/"/g, '""')}"`;
}

export interface GpsValidationOutcome {
  latitude: number | null;
  longitude: number | null;
  gpsValid: boolean;
  errors: string[];
  warnings: string[];
  flags: string[];
}

export function validateGpsCoordinates(
  rawLat: unknown,
  rawLng: unknown
): GpsValidationOutcome {
  const errors: string[] = [];
  const warnings: string[] = [];
  const flags: string[] = [];

  const latMissing = rawLat === null || rawLat === undefined || String(rawLat).trim() === '';
  const lngMissing = rawLng === null || rawLng === undefined || String(rawLng).trim() === '';
  if (latMissing || lngMissing) {
    flags.push('missing_coordinates');
    errors.push('Missing required GPS coordinates (latitude and longitude).');
    return { latitude: null, longitude: null, gpsValid: false, errors, warnings, flags };
  }

  const lat = Number(String(rawLat).trim());
  const lng = Number(String(rawLng).trim());
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
    flags.push('non_numeric_coordinates');
    errors.push(`Invalid non-numeric GPS coordinates (lat='${rawLat}', lng='${rawLng}').`);
    return { latitude: null, longitude: null, gpsValid: false, errors, warnings, flags };
  }

  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) {
    flags.push('out_of_wgs84_range');
    errors.push(
      `GPS coordinates out of WGS 84 range (lat=${lat}, lng=${lng}; expected lat -90..90, lng -180..180).`
    );
    return { latitude: lat, longitude: lng, gpsValid: false, errors, warnings, flags };
  }

  if (Math.abs(lat) < 1e-6 && Math.abs(lng) < 1e-6) {
    flags.push('null_island_0_0');
    errors.push('Invalid placeholder GPS coordinate (0.0, 0.0).');
    return { latitude: lat, longitude: lng, gpsValid: false, errors, warnings, flags };
  }

  let gpsValid = true;
  if (
    lat < INDIA_LAT_MIN ||
    lat > INDIA_LAT_MAX ||
    lng < INDIA_LNG_MIN ||
    lng > INDIA_LNG_MAX
  ) {
    flags.push('outside_india_bounds');
    gpsValid = false;
    warnings.push(
      `GPS coordinate (${lat.toFixed(4)}, ${lng.toFixed(4)}) lies outside India bounding box; requires officer review.`
    );
  }

  return { latitude: lat, longitude: lng, gpsValid, errors, warnings, flags };
}

export function haversineDistanceKm(
  lat1: number,
  lng1: number,
  lat2: number,
  lng2: number
): number {
  const R = 6371.0;
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

export interface JumpCheckPoint {
  rowNumber: number;
  species: string;
  timestampMs: number;
  latitude: number;
  longitude: number;
}

export interface SuspiciousJumpFlag {
  rowNumber: number;
  previousRowNumber: number;
  distanceKm: number;
  elapsedHours: number;
  speedKmh: number;
  message: string;
}

/** Detect impossible/suspicious sequential GPS jumps for the same species within a batch. */
export function detectSuspiciousLocationJumps(
  points: JumpCheckPoint[]
): SuspiciousJumpFlag[] {
  const bySpecies = new Map<string, JumpCheckPoint[]>();
  for (const pt of points) {
    const key = pt.species.trim().toLowerCase();
    if (!key || !Number.isFinite(pt.timestampMs)) continue;
    const arr = bySpecies.get(key) ?? [];
    arr.push(pt);
    bySpecies.set(key, arr);
  }

  const flagged: SuspiciousJumpFlag[] = [];
  for (const entries of bySpecies.values()) {
    if (entries.length < 2) continue;
    entries.sort((a, b) => a.timestampMs - b.timestampMs);
    for (let i = 1; i < entries.length; i += 1) {
      const prev = entries[i - 1];
      const curr = entries[i];
      const dtHours = Math.abs(curr.timestampMs - prev.timestampMs) / 3600000;
      if (dtHours <= 0 || dtHours > SUSPICIOUS_JUMP_MAX_HOURS) continue;
      const distKm = haversineDistanceKm(
        prev.latitude,
        prev.longitude,
        curr.latitude,
        curr.longitude
      );
      const speedKmh = distKm / Math.max(dtHours, 0.05);
      if (distKm >= SUSPICIOUS_JUMP_MIN_DIST_KM && speedKmh >= SUSPICIOUS_JUMP_SPEED_KMH) {
        flagged.push({
          rowNumber: curr.rowNumber,
          previousRowNumber: prev.rowNumber,
          distanceKm: Number(distKm.toFixed(1)),
          elapsedHours: Number(dtHours.toFixed(2)),
          speedKmh: Number(speedKmh.toFixed(1)),
          message: `Suspicious GPS location jump detected: ${distKm.toFixed(1)} km in ${dtHours.toFixed(2)} h (${speedKmh.toFixed(1)} km/h) compared with row ${prev.rowNumber}.`,
        });
      }
    }
  }
  return flagged;
}

export interface ReadinessEvaluationInput {
  verifiedIncidents: number;
  pendingIncidents: number;
  rejectedIncidents: number;
  verifiedSightings: number;
  pendingSightings: number;
  rejectedSightings: number;
  validGpsObservations: number;
  invalidGpsObservations: number;
  divisionsCount: number;
  speciesCount: number;
  verifiedSourcesCount: number;
  demoIncidentsCount: number;
  demoSightingsCount: number;
}

export interface ReadinessEvaluationResult {
  readinessStatus: ReadinessStatus;
  isReadyForProductionAnalysis: boolean;
  dataQualityScore: number;
  qualityFactors: DataQualityFactor[];
  requirements: ReadinessRequirementCheck[];
  blockingReasons: string[];
  statusExplanation: string;
}

/**
 * Deterministic calculation mirroring backend `compute_data_readiness_summary`.
 * Strictly evaluates real-world (non-demo) counts only.
 */
export function evaluateDataReadiness(
  input: ReadinessEvaluationInput
): ReadinessEvaluationResult {
  const totalIncidents =
    input.verifiedIncidents + input.pendingIncidents + input.rejectedIncidents;
  const totalSightings =
    input.verifiedSightings + input.pendingSightings + input.rejectedSightings;
  const totalSubmitted = totalIncidents + totalSightings;
  const totalVerified = input.verifiedIncidents + input.verifiedSightings;
  const totalPending = input.pendingIncidents + input.pendingSightings;
  const totalRejected = input.rejectedIncidents + input.rejectedSightings;

  const reviewableTotal = totalVerified + totalPending;
  const reviewCompletionPct =
    totalSubmitted > 0 ? ((totalVerified + totalRejected) / totalSubmitted) * 100 : 0;
  const verificationScore =
    reviewableTotal > 0 ? (totalVerified / reviewableTotal) * 100 : 0;

  const gpsTotal = input.validGpsObservations + input.invalidGpsObservations;
  const gpsValidPct = gpsTotal > 0 ? (input.validGpsObservations / gpsTotal) * 100 : 0;

  const incRatio = Math.min(1, input.verifiedIncidents / MIN_VERIFIED_INCIDENTS_FOR_READY);
  const sgtRatio = Math.min(1, input.verifiedSightings / MIN_VERIFIED_SIGHTINGS_FOR_READY);
  const volumeScore = (incRatio * 0.5 + sgtRatio * 0.5) * 100;

  const coverageScore =
    (Math.min(1, input.speciesCount / 3) * 0.4 +
      Math.min(1, input.divisionsCount / 2) * 0.35 +
      Math.min(1, input.verifiedSourcesCount / 2) * 0.25) *
    100;

  const round1 = (v: number) => Math.round(v * 10) / 10;

  const qualityFactors: DataQualityFactor[] = [
    {
      key: 'verification_completeness',
      label: 'Verification Completeness',
      score: round1(verificationScore),
      weight: 0.35,
      weightedPoints: round1(verificationScore * 0.35),
      detail:
        reviewableTotal > 0
          ? `${totalVerified} verified vs ${totalPending} pending real-world records.`
          : 'No real-world Forest Department records submitted yet.',
    },
    {
      key: 'gps_integrity',
      label: 'GPS Coordinate Integrity',
      score: round1(gpsValidPct),
      weight: 0.3,
      weightedPoints: round1(gpsValidPct * 0.3),
      detail:
        gpsTotal > 0
          ? `${input.validGpsObservations} valid vs ${input.invalidGpsObservations} invalid GPS observations (${gpsValidPct.toFixed(1)}%).`
          : 'No real-world GPS observations available for integrity evaluation.',
    },
    {
      key: 'volume_adequacy',
      label: 'Verified Dataset Volume',
      score: round1(volumeScore),
      weight: 0.2,
      weightedPoints: round1(volumeScore * 0.2),
      detail: `${input.verifiedIncidents}/${MIN_VERIFIED_INCIDENTS_FOR_READY} verified incidents; ${input.verifiedSightings}/${MIN_VERIFIED_SIGHTINGS_FOR_READY} verified sightings.`,
    },
    {
      key: 'source_spatial_coverage',
      label: 'Source & Ecological Coverage',
      score: round1(coverageScore),
      weight: 0.15,
      weightedPoints: round1(coverageScore * 0.15),
      detail: `${input.speciesCount} species, ${input.divisionsCount} division(s), ${input.verifiedSourcesCount} verified source(s).`,
    },
  ];

  const dataQualityScore = round1(
    qualityFactors.reduce((acc, f) => acc + f.weightedPoints, 0)
  );

  const reqInc = input.verifiedIncidents >= MIN_VERIFIED_INCIDENTS_FOR_READY;
  const reqSgt = input.verifiedSightings >= MIN_VERIFIED_SIGHTINGS_FOR_READY;
  const reqGps = gpsTotal > 0 && gpsValidPct >= MIN_GPS_VALID_PERCENT_FOR_READY;
  const reqReview =
    totalSubmitted > 0 && reviewCompletionPct >= MIN_REVIEW_COMPLETION_PERCENT_FOR_READY;
  const reqDiv = input.divisionsCount >= 1;
  const reqScore = dataQualityScore >= MIN_QUALITY_SCORE_FOR_READY;

  const requirements: ReadinessRequirementCheck[] = [
    {
      key: 'min_verified_incidents',
      label: 'Minimum Verified Historical Incidents',
      met: reqInc,
      currentValue: String(input.verifiedIncidents),
      requiredValue: `>= ${MIN_VERIFIED_INCIDENTS_FOR_READY}`,
      explanation: 'Verified real-world conflict incidents anchor hotspot density and severity modeling.',
    },
    {
      key: 'min_verified_sightings',
      label: 'Minimum Verified Wildlife Sightings',
      met: reqSgt,
      currentValue: String(input.verifiedSightings),
      requiredValue: `>= ${MIN_VERIFIED_SIGHTINGS_FOR_READY}`,
      explanation: 'Verified field/camera sightings with valid GPS provide recent movement signals.',
    },
    {
      key: 'gps_integrity_threshold',
      label: 'GPS Coordinate Validity Rate',
      met: reqGps,
      currentValue: `${gpsValidPct.toFixed(1)}%`,
      requiredValue: `>= ${MIN_GPS_VALID_PERCENT_FOR_READY}%`,
      explanation: 'At least 90% of submitted observations must have valid, in-bounds WGS 84 coordinates.',
    },
    {
      key: 'verification_backlog',
      label: 'Officer Verification Completion',
      met: reqReview,
      currentValue: `${reviewCompletionPct.toFixed(1)}% (${totalPending} pending)`,
      requiredValue: `>= ${MIN_REVIEW_COMPLETION_PERCENT_FOR_READY}%`,
      explanation: 'Submitted records must be reviewed by authorized officers before production scoring.',
    },
    {
      key: 'quality_score_threshold',
      label: 'Composite Data Quality Score',
      met: reqScore,
      currentValue: `${dataQualityScore.toFixed(1)} / 100`,
      requiredValue: `>= ${MIN_QUALITY_SCORE_FOR_READY} / 100`,
      explanation: 'Composite score across verification, GPS integrity, volume, and coverage.',
    },
  ];

  const allReady = reqInc && reqSgt && reqGps && reqReview && reqDiv && reqScore;
  const blockingReasons: string[] = [];

  if (totalSubmitted === 0) {
    blockingReasons.push(
      'No authentic Forest Department incident or wildlife sighting records have been ingested yet.'
    );
    if (input.demoIncidentsCount > 0 || input.demoSightingsCount > 0) {
      blockingReasons.push(
        `${input.demoIncidentsCount} synthetic demo incidents and ${input.demoSightingsCount} synthetic demo sightings exist in isolated DEMO mode and are strictly excluded from production readiness.`
      );
    }
  } else {
    if (!reqInc) {
      blockingReasons.push(
        `Need at least ${MIN_VERIFIED_INCIDENTS_FOR_READY} verified real incidents (currently ${input.verifiedIncidents}).`
      );
    }
    if (!reqSgt) {
      blockingReasons.push(
        `Need at least ${MIN_VERIFIED_SIGHTINGS_FOR_READY} verified real sightings (currently ${input.verifiedSightings}).`
      );
    }
    if (!reqGps) {
      blockingReasons.push(
        `GPS coordinate validity is ${gpsValidPct.toFixed(1)}% (minimum required: ${MIN_GPS_VALID_PERCENT_FOR_READY}%).`
      );
    }
    if (!reqReview) {
      blockingReasons.push(
        `${totalPending} submitted record(s) are still PENDING officer verification (review completion: ${reviewCompletionPct.toFixed(1)}%, required >= ${MIN_REVIEW_COMPLETION_PERCENT_FOR_READY}%).`
      );
    }
    if (!reqDiv) {
      blockingReasons.push(
        'At least one named Forest Division must be represented in real records.'
      );
    }
  }

  let readinessStatus: ReadinessStatus;
  let statusExplanation: string;

  if (allReady) {
    readinessStatus = 'READY FOR ANALYSIS';
    statusExplanation =
      'Minimum verified data volume, GPS coordinate integrity, and officer verification thresholds are met. Explainable heuristic conflict forecasting may run on verified real-world records.';
  } else if (totalSubmitted === 0) {
    readinessStatus = 'INSUFFICIENT DATA';
    statusExplanation =
      'No real-world Forest Department incidents or wildlife sightings have been submitted. Production predictions and High/Critical risk alerts are gated until authentic data is ingested and verified.';
  } else if (totalPending > 0 && (totalVerified === 0 || !reqReview)) {
    readinessStatus = 'DATA VALIDATION REQUIRED';
    statusExplanation = `${totalPending} real-world record(s) have been ingested and require authorized reviewer verification (PENDING -> VERIFIED / REJECTED) before they can enter production analysis.`;
  } else if (totalVerified >= 5) {
    readinessStatus = 'DATA COLLECTION IN PROGRESS';
    statusExplanation = `Verified real-world data collection is underway (${input.verifiedIncidents} incidents, ${input.verifiedSightings} sightings), but minimum production thresholds (${MIN_VERIFIED_INCIDENTS_FOR_READY} incidents & ${MIN_VERIFIED_SIGHTINGS_FOR_READY} sightings) are not yet satisfied.`;
  } else {
    readinessStatus = 'INSUFFICIENT DATA';
    statusExplanation = `Only ${totalVerified} verified real-world record(s) are available. Continue ingesting and verifying authentic Forest Department records before relying on production conflict forecasts.`;
  }

  return {
    readinessStatus,
    isReadyForProductionAnalysis: allReady,
    dataQualityScore,
    qualityFactors,
    requirements,
    blockingReasons,
    statusExplanation,
  };
}

export function canReviewOrRollback(roles?: string[] | null): boolean {
  if (!roles || roles.length === 0) return false;
  return roles.some((r) => {
    const norm = r.trim().toLowerCase();
    return norm === 'reviewer' || norm === 'admin';
  });
}

export function getVerificationStatusMeta(status?: VerificationStatus | string | null): {
  label: string;
  toneClass: string;
} {
  const norm = (status || 'PENDING').toUpperCase();
  if (norm === 'VERIFIED') {
    return {
      label: 'VERIFIED',
      toneClass: 'text-emerald-300 bg-emerald-950/70 border-emerald-700/60',
    };
  }
  if (norm === 'REJECTED') {
    return {
      label: 'REJECTED',
      toneClass: 'text-red-300 bg-red-950/70 border-red-700/60',
    };
  }
  return {
    label: 'PENDING',
    toneClass: 'text-amber-300 bg-amber-950/70 border-amber-700/60',
  };
}

export function getReadinessTone(status: ReadinessStatus): {
  bannerBg: string;
  bannerBorder: string;
  badgeText: string;
  badgeBg: string;
  accentText: string;
} {
  switch (status) {
    case 'READY FOR ANALYSIS':
      return {
        bannerBg: 'bg-emerald-950/35',
        bannerBorder: 'border-emerald-700/60',
        badgeText: 'text-emerald-200',
        badgeBg: 'bg-emerald-900/70 border-emerald-600/70',
        accentText: 'text-emerald-300',
      };
    case 'DATA COLLECTION IN PROGRESS':
      return {
        bannerBg: 'bg-sky-950/35',
        bannerBorder: 'border-sky-700/60',
        badgeText: 'text-sky-200',
        badgeBg: 'bg-sky-900/70 border-sky-600/70',
        accentText: 'text-sky-300',
      };
    case 'DATA VALIDATION REQUIRED':
      return {
        bannerBg: 'bg-amber-950/35',
        bannerBorder: 'border-amber-700/60',
        badgeText: 'text-amber-200',
        badgeBg: 'bg-amber-900/70 border-amber-600/70',
        accentText: 'text-amber-300',
      };
    case 'INSUFFICIENT DATA':
    default:
      return {
        bannerBg: 'bg-red-950/35',
        bannerBorder: 'border-red-700/60',
        badgeText: 'text-red-200',
        badgeBg: 'bg-red-900/70 border-red-600/70',
        accentText: 'text-red-300',
      };
  }
}

export function isSummaryProductionReady(summary?: DataReadinessSummary | null): boolean {
  return Boolean(
    summary &&
      summary.readinessStatus === 'READY FOR ANALYSIS' &&
      summary.isReadyForProductionAnalysis
  );
}
