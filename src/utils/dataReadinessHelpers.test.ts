import test from 'node:test';
import assert from 'node:assert/strict';

import {
  canReviewOrRollback,
  detectSuspiciousLocationJumps,
  escapeSafeCsvCell,
  evaluateDataReadiness,
  hasCsvFormulaInjection,
  neutralizeCsvFormula,
  validateGpsCoordinates,
} from './dataReadinessHelpers';

test('CSV formula injection detection and neutralization blocks spreadsheet formulas while keeping numbers', () => {
  assert.equal(hasCsvFormulaInjection('=CMD|"/C calc"!A0'), true);
  assert.equal(hasCsvFormulaInjection('@SUM(A1:A10)'), true);
  assert.equal(hasCsvFormulaInjection('+2+5'), true);
  assert.equal(hasCsvFormulaInjection('Asian Elephant'), false);

  assert.equal(neutralizeCsvFormula('=HYPERLINK("http://evil")'), '\'=HYPERLINK("http://evil")');
  assert.equal(neutralizeCsvFormula('@SUM(1,2)'), "'@SUM(1,2)");
  assert.equal(neutralizeCsvFormula('-12.50'), '-12.50');
  assert.equal(neutralizeCsvFormula('+28.4744'), '+28.4744');
  assert.equal(escapeSafeCsvCell('=1+1'), `"'=1+1"`);
});

test('GPS validation catches missing, non-numeric, out-of-range, null-island, and outside-India coordinates', () => {
  const missing = validateGpsCoordinates('', '80.68');
  assert.equal(missing.gpsValid, false);
  assert.ok(missing.flags.includes('missing_coordinates'));

  const outOfRange = validateGpsCoordinates('95.2', '80.68');
  assert.equal(outOfRange.gpsValid, false);
  assert.ok(outOfRange.flags.includes('out_of_wgs84_range'));

  const nullIsland = validateGpsCoordinates('0', '0');
  assert.equal(nullIsland.gpsValid, false);
  assert.ok(nullIsland.flags.includes('null_island_0_0'));

  const outsideIndia = validateGpsCoordinates('51.5074', '-0.1278');
  assert.equal(outsideIndia.gpsValid, false);
  assert.ok(outsideIndia.flags.includes('outside_india_bounds'));
  assert.equal(outsideIndia.errors.length, 0);
  assert.equal(outsideIndia.warnings.length, 1);

  const validUp = validateGpsCoordinates('28.4744', '80.6811');
  assert.equal(validUp.gpsValid, true);
  assert.equal(validUp.errors.length, 0);
  assert.equal(validUp.flags.length, 0);
});

test('Suspicious GPS jump detector flags impossible speed jumps for same species', () => {
  const t0 = Date.parse('2026-04-10T06:00:00Z');
  const t1 = Date.parse('2026-04-10T07:00:00Z'); // 1 hour later
  const t2 = Date.parse('2026-04-10T07:30:00Z'); // 30 minutes later, nearby

  const jumps = detectSuspiciousLocationJumps([
    { rowNumber: 1, species: 'Tiger', timestampMs: t0, latitude: 28.47, longitude: 80.68 },
    // ~240 km jump in 1 hour (Lucknow -> Dudhwa range scale)
    { rowNumber: 2, species: 'Tiger', timestampMs: t1, latitude: 26.85, longitude: 80.95 },
    // Realistic 1.5 km move in 30 mins
    { rowNumber: 3, species: 'Tiger', timestampMs: t2, latitude: 26.86, longitude: 80.96 },
  ]);

  assert.equal(jumps.length, 1);
  assert.equal(jumps[0].rowNumber, 2);
  assert.equal(jumps[0].previousRowNumber, 1);
  assert.ok(jumps[0].speedKmh > 150);
});

test('Data readiness never claims READY FOR ANALYSIS when only synthetic demo data exists', () => {
  const result = evaluateDataReadiness({
    verifiedIncidents: 0,
    pendingIncidents: 0,
    rejectedIncidents: 0,
    verifiedSightings: 0,
    pendingSightings: 0,
    rejectedSightings: 0,
    validGpsObservations: 0,
    invalidGpsObservations: 0,
    divisionsCount: 0,
    speciesCount: 0,
    verifiedSourcesCount: 0,
    demoIncidentsCount: 18,
    demoSightingsCount: 24,
  });

  assert.equal(result.readinessStatus, 'INSUFFICIENT DATA');
  assert.equal(result.isReadyForProductionAnalysis, false);
  assert.equal(result.dataQualityScore, 0);
  assert.ok(result.blockingReasons.some((r) => r.includes('synthetic demo')));
});

test('Data readiness transitions accurately across DATA VALIDATION REQUIRED, DATA COLLECTION IN PROGRESS, and READY FOR ANALYSIS', () => {
  const pendingState = evaluateDataReadiness({
    verifiedIncidents: 0,
    pendingIncidents: 10,
    rejectedIncidents: 0,
    verifiedSightings: 0,
    pendingSightings: 5,
    rejectedSightings: 0,
    validGpsObservations: 15,
    invalidGpsObservations: 0,
    divisionsCount: 1,
    speciesCount: 2,
    verifiedSourcesCount: 0,
    demoIncidentsCount: 12,
    demoSightingsCount: 10,
  });
  assert.equal(pendingState.readinessStatus, 'DATA VALIDATION REQUIRED');
  assert.equal(pendingState.isReadyForProductionAnalysis, false);

  const inProgress = evaluateDataReadiness({
    verifiedIncidents: 8,
    pendingIncidents: 0,
    rejectedIncidents: 0,
    verifiedSightings: 12,
    pendingSightings: 0,
    rejectedSightings: 0,
    validGpsObservations: 20,
    invalidGpsObservations: 0,
    divisionsCount: 2,
    speciesCount: 3,
    verifiedSourcesCount: 2,
    demoIncidentsCount: 12,
    demoSightingsCount: 10,
  });
  assert.equal(inProgress.readinessStatus, 'DATA COLLECTION IN PROGRESS');
  assert.equal(inProgress.isReadyForProductionAnalysis, false);

  const ready = evaluateDataReadiness({
    verifiedIncidents: 25,
    pendingIncidents: 1,
    rejectedIncidents: 2,
    verifiedSightings: 35,
    pendingSightings: 1,
    rejectedSightings: 1,
    validGpsObservations: 63,
    invalidGpsObservations: 2,
    divisionsCount: 3,
    speciesCount: 4,
    verifiedSourcesCount: 3,
    demoIncidentsCount: 12,
    demoSightingsCount: 10,
  });
  assert.equal(ready.readinessStatus, 'READY FOR ANALYSIS');
  assert.equal(ready.isReadyForProductionAnalysis, true);
  assert.ok(ready.dataQualityScore >= 85);
});

test('RBAC helper restricts verification and rollback strictly to reviewer and admin roles', () => {
  assert.equal(canReviewOrRollback(['operator']), false);
  assert.equal(canReviewOrRollback([]), false);
  assert.equal(canReviewOrRollback(['reviewer']), true);
  assert.equal(canReviewOrRollback(['admin']), true);
  assert.equal(canReviewOrRollback(['operator', 'reviewer']), true);
});
