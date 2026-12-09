import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  applyPatrolRecommendationActionLocally,
  formatApparentRate,
  formatDisplacementSummary,
  formatHmmStateLabel,
  getConflictRiskColor,
  getObservationConfidenceBadge,
  summarizePredictedRiskZones,
} from './movementConflictHelpers';
import { PatrolRecommendation, PredictedConflictRiskZone } from '../types';

describe('movementConflictHelpers', () => {
  it('maps Low/Medium/High/Critical strictly to Green/Yellow/Orange/Red', () => {
    assert.equal(getConflictRiskColor('Low').stroke, '#16a34a');
    assert.equal(getConflictRiskColor('Medium').stroke, '#ca8a04');
    assert.equal(getConflictRiskColor('High').stroke, '#ea580c');
    assert.equal(getConflictRiskColor('Critical').stroke, '#dc2626');
  });

  it('honestly reports insufficient observations without fabricating displacement', () => {
    assert.match(formatDisplacementSummary(0, 1, true), /Insufficient confirmed points/);
    assert.match(formatDisplacementSummary(0, 0, true), /Insufficient confirmed observations/);
    assert.match(formatDisplacementSummary(4.25, 3, false), /4\.25 km total straight-line inferred displacement/);
  });

  it('omits implausible displacement rates with explicit labels', () => {
    const rate = formatApparentRate({
      fromObservationId: 'a',
      toObservationId: 'b',
      fromObservedAt: '2026-04-20T01:00:00Z',
      toObservedAt: '2026-04-20T01:10:00Z',
      fromLat: 28.5,
      fromLng: 80.5,
      toLat: 29.5,
      toLng: 81.5,
      distanceKm: 145,
      elapsedHours: 0.16,
      apparentDisplacementKmh: null,
      label: 'Inferred displacement between observations (not verified GPS tracking)',
      flags: ['implausible_displacement_rate', 'large_spatial_jump'],
    });
    assert.equal(rate, 'Omitted (implausible jump)');
  });

  it('keeps confirmed and provisional observation badges visually distinct', () => {
    const conf = getObservationConfidenceBadge({
      confidenceCategory: 'confirmed',
      reviewStatus: 'confirmed',
    });
    const prov = getObservationConfidenceBadge({
      confidenceCategory: 'provisional',
      reviewStatus: 'needs_review',
    });
    assert.match(conf.className, /emerald/);
    assert.match(prov.className, /amber/);
    assert.match(prov.label, /Provisional/);
  });

  it('labels HMM movement states as strictly advisory', () => {
    assert.match(formatHmmStateLabel('corridor_transit'), /Advisory/);
    assert.equal(formatHmmStateLabel(null), 'Not Evaluated');
  });

  it('summarizes predicted risk zones accurately and picks highest score', () => {
    const baseZone = (id: string, score: number, cat: 'Low' | 'Medium' | 'High' | 'Critical'): PredictedConflictRiskZone => ({
      zoneId: id,
      zoneName: `Zone ${id}`,
      zoneSource: 'spatial_grid_estimate',
      areaPrecisionNote: 'Broad grid',
      speciesBreakdown: {},
      horizonHours: 24,
      riskScore: score,
      riskCategory: cat,
      isHeuristicScore: true,
      calibratedProbability: null,
      provisionalOnlyCapped: false,
      centerLat: 28.5,
      centerLng: 80.6,
      polygonCoordinates: [],
      contributingFactors: [],
      supportingEvidence: {
        historicalIncidentsCount: 1,
        severeIncidentsCount: 0,
        confirmedSightingsCount: 1,
        provisionalSightingsCount: 0,
        nearbyVillagesCount: 1,
        recentIncidentCodes: [],
        recentAnimalCodes: [],
      },
      predictionTimestamp: '2026-04-20T00:00:00Z',
      scoringVersion: 'wicps-explainable-baseline-v1.0',
    });

    const summary = summarizePredictedRiskZones([
      baseZone('z1', 20, 'Low'),
      baseZone('z2', 62, 'High'),
      baseZone('z3', 84, 'Critical'),
    ]);
    assert.equal(summary.criticalCount, 1);
    assert.equal(summary.highCount, 1);
    assert.equal(summary.lowCount, 1);
    assert.equal(summary.highestZone?.zoneId, 'z3');
  });

  it('updates patrol recommendation status and prepends audit entry locally', () => {
    const rec: PatrolRecommendation = {
      recommendationKey: 'PREC-24H-1',
      zoneId: 'grid:1_2',
      zoneName: 'Dudhwa Buffer North',
      horizonHours: 24,
      priority: 'High',
      riskScore: 68,
      riskCategory: 'High',
      centerLat: 28.5,
      centerLng: 80.6,
      recommendedWindow: 'Next 24h',
      rationale: 'High risk',
      supportingEvidence: {
        historicalIncidentsCount: 2,
        severeIncidentsCount: 1,
        confirmedSightingsCount: 2,
        provisionalSightingsCount: 0,
        nearbyVillagesCount: 1,
        recentIncidentCodes: [],
        recentAnimalCodes: [],
      },
      advisoryNotice: 'Advisory only',
      status: 'pending',
      actionHistory: [],
    };

    const updated = applyPatrolRecommendationActionLocally([rec], 'PREC-24H-1', {
      id: 'act-1',
      status: 'acknowledged',
      actedBy: 'Range Officer Singh',
      actedAt: '2026-04-20T08:00:00Z',
      reason: 'Scheduled beat briefing',
    });

    assert.equal(updated[0].status, 'acknowledged');
    assert.equal(updated[0].actedBy, 'Range Officer Singh');
    assert.equal(updated[0].actionHistory.length, 1);
  });
});
