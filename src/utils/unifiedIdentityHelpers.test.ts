import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildAnimalRegistryQueryParams,
  filterDetectionHistoryBySource,
  formatSourceBreakdown,
  getDetectionSourceMeta,
  getEligibleMergeTargets,
  normalizeDetectionSource,
  sortDetectionHistoryChronological,
  validateMergeSelection,
} from './unifiedIdentityHelpers';
import { AnimalIdentitySummary, UnifiedDetectionHistoryItem } from '../types';

function makeAnimal(overrides: Partial<AnimalIdentitySummary> = {}): AnimalIdentitySummary {
  return {
    id: 'id-1',
    animalCode: 'TIG-001',
    species: 'Bengal Tiger',
    scientificName: 'Panthera tigris',
    speciesPrefix: 'TIG',
    status: 'active',
    verificationStatus: 'confirmed',
    firstSeenAt: '2026-04-01T06:00:00Z',
    lastSeenAt: '2026-04-04T18:00:00Z',
    totalSightings: 3,
    referenceImageCount: 3,
    detectionSources: ['image', 'video', 'cctv'],
    sourceCounts: { image: 1, video: 1, cctv: 1 },
    totalDetectionEvents: 3,
    createdAt: '2026-04-01T06:00:00Z',
    updatedAt: '2026-04-04T18:00:00Z',
    ...overrides,
  };
}

test('normalizeDetectionSource and getDetectionSourceMeta handle all 3 sources and fallbacks', () => {
  assert.equal(normalizeDetectionSource('VIDEO'), 'video');
  assert.equal(normalizeDetectionSource('cctv'), 'cctv');
  assert.equal(normalizeDetectionSource('unknown'), 'image');
  assert.equal(getDetectionSourceMeta('video').label, 'Uploaded Video');
  assert.equal(getDetectionSourceMeta('cctv').shortLabel, 'CCTV');
  assert.equal(getDetectionSourceMeta('image').shortLabel, 'Image');
});

test('formatSourceBreakdown formats canonical multi-source summary cleanly', () => {
  assert.equal(formatSourceBreakdown({ cctv: 2, image: 1, video: 3 }), '1 Image · 3 Video · 2 CCTV');
  assert.equal(formatSourceBreakdown({ video: 2 }), '2 Video');
  assert.equal(formatSourceBreakdown({}), 'No recorded events');
});

test('sortDetectionHistoryChronological and filterDetectionHistoryBySource order newest first', () => {
  const items: UnifiedDetectionHistoryItem[] = [
    { id: '1', sourceType: 'image', observedAt: '2026-04-01T08:00:00Z', species: 'Bengal Tiger' },
    { id: '2', sourceType: 'cctv', observedAt: '2026-04-03T19:30:00Z', species: 'Bengal Tiger' },
    { id: '3', sourceType: 'video', observedAt: '2026-04-02T12:15:00Z', species: 'Bengal Tiger' },
  ];
  const sorted = sortDetectionHistoryChronological(items);
  assert.deepEqual(
    sorted.map((i) => i.sourceType),
    ['cctv', 'video', 'image']
  );

  const onlyVideo = filterDetectionHistoryBySource(items, 'video');
  assert.equal(onlyVideo.length, 1);
  assert.equal(onlyVideo[0].id, '3');
});

test('getEligibleMergeTargets and validateMergeSelection enforce same-species & non-merged rules', () => {
  const tiger1 = makeAnimal({ id: 't1', animalCode: 'TIG-001', species: 'Bengal Tiger' });
  const tiger2 = makeAnimal({ id: 't2', animalCode: 'TIG-002', species: 'Panthera tigris' });
  const tigerMerged = makeAnimal({ id: 't3', animalCode: 'TIG-003', status: 'merged' });
  const leopard1 = makeAnimal({
    id: 'l1',
    animalCode: 'LEO-001',
    species: 'Indian Leopard',
    scientificName: 'Panthera pardus',
  });

  const targets = getEligibleMergeTargets(tiger1, [tiger1, tiger2, tigerMerged, leopard1]);
  assert.deepEqual(
    targets.map((t) => t.id),
    ['t2']
  );

  assert.equal(validateMergeSelection(tiger1, tiger2).valid, true);
  assert.equal(validateMergeSelection(tiger1, tiger1).valid, false);
  assert.equal(validateMergeSelection(tiger1, leopard1).valid, false);
  assert.equal(validateMergeSelection(tiger1, tigerMerged).valid, false);

  const grayWolf = makeAnimal({
    id: 'w1',
    animalCode: 'WLF-001',
    species: 'Gray Wolf',
    scientificName: 'Canis lupus',
  });
  const domesticDog = makeAnimal({
    id: 'd1',
    animalCode: 'DOG-001',
    species: 'Domestic Dog',
    scientificName: 'Canis lupus familiaris',
  });
  const asianElephant = makeAnimal({
    id: 'e1',
    animalCode: 'ELP-001',
    species: 'Asian Elephant',
    scientificName: 'Elephas maximus',
  });
  const africanElephant = makeAnimal({
    id: 'e2',
    animalCode: 'AEL-001',
    species: 'African Savanna Elephant',
    scientificName: 'Loxodonta africana',
  });
  assert.equal(validateMergeSelection(grayWolf, domesticDog).valid, false);
  assert.equal(validateMergeSelection(asianElephant, africanElephant).valid, false);
  assert.deepEqual(getEligibleMergeTargets(grayWolf, [grayWolf, domesticDog]), []);
});

test('buildAnimalRegistryQueryParams encodes source, location, and inclusive date_to', () => {
  const qs = buildAnimalRegistryQueryParams({
    page: 2,
    pageSize: 20,
    species: 'Bengal Tiger',
    source: 'video',
    location: 'Bandipur',
    dateFrom: '2026-04-01',
    dateTo: '2026-04-05',
    search: 'TIG-001',
  });
  assert.equal(qs.get('page'), '2');
  assert.equal(qs.get('source'), 'video');
  assert.equal(qs.get('location'), 'Bandipur');
  assert.equal(qs.get('search'), 'TIG-001');
  assert.ok((qs.get('date_to') || '').includes('23:59:59.999Z'));
});
