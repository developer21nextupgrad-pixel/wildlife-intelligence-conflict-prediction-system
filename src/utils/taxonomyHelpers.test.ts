import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formatSeparatedConfidences,
  formatTaxonomicBreadcrumb,
  formatTaxonomicRankLabel,
  formatUncertaintyReason,
  getClassificationStatusMeta,
  getSpeciesDisplayTitle,
  normalizeUniversalTaxonFamilyKey,
} from './taxonomyHelpers';

test('formatSeparatedConfidences never falls back to detector confidence when classificationConfidence is null', () => {
  const missingClassifier = formatSeparatedConfidences(0.94, null, 0.94);
  assert.equal(missingClassifier.detectorText, '94.0%');
  assert.equal(missingClassifier.hasClassifierScore, false);
  assert.equal(missingClassifier.speciesValue, null);
  assert.equal(missingClassifier.speciesText, 'No classifier score');

  const presentClassifier = formatSeparatedConfidences(0.94, 0.78, 0.78);
  assert.equal(presentClassifier.detectorText, '94.0%');
  assert.equal(presentClassifier.hasClassifierScore, true);
  assert.equal(presentClassifier.speciesText, '78.0%');
});

test('formatTaxonomicBreadcrumb and rank/status helpers format universal lineages cleanly', () => {
  assert.equal(formatTaxonomicRankLabel('genus'), 'Genus rollup');
  assert.equal(formatTaxonomicRankLabel('subspecies'), 'Subspecies');

  const statusMeta = getClassificationStatusMeta('genus_uncertain');
  assert.equal(statusMeta.label, 'Genus uncertain');
  assert.ok(statusMeta.explanation.includes('genus'));

  const crumb = formatTaxonomicBreadcrumb({
    class: 'Mammalia',
    order: 'Carnivora',
    family: 'Canidae',
    genus: 'Canis',
    species: 'Canis lupus',
  });
  assert.equal(crumb, 'Carnivora · Canidae · Canis · Canis lupus');
});

test('formatUncertaintyReason combines reason and preserved original prediction', () => {
  const msg = formatUncertaintyReason(
    'Close margin between sibling Canis species',
    'Gray Wolf',
    0.52
  );
  assert.ok(msg?.includes('Close margin between sibling Canis species'));
  assert.ok(msg?.includes('Gray Wolf (52.0%)'));

  const coded = formatUncertaintyReason('medium_confidence_track_uncertain', 'Red Fox', null);
  assert.ok(coded && !coded.includes('medium_confidence_track_uncertain'));
  assert.match(coded, /moderate classifier confidence/i);
  assert.ok(coded.includes('Top raw candidate: Red Fox'));

  const rolled = formatUncertaintyReason('track_conflicting_frames_rolled_up_to_genus', null, null);
  assert.match(rolled ?? '', /rolled up to genus level/i);
});

test('normalizeUniversalTaxonFamilyKey keeps distinct species isolated while matching synonyms', () => {
  assert.equal(
    normalizeUniversalTaxonFamilyKey('Bengal Tiger'),
    normalizeUniversalTaxonFamilyKey('Panthera tigris')
  );
  assert.notEqual(
    normalizeUniversalTaxonFamilyKey('Asian Elephant'),
    normalizeUniversalTaxonFamilyKey('African Savanna Elephant')
  );
  assert.notEqual(
    normalizeUniversalTaxonFamilyKey('Gray Wolf'),
    normalizeUniversalTaxonFamilyKey('Domestic Dog')
  );
  assert.notEqual(
    normalizeUniversalTaxonFamilyKey('Snow Leopard'),
    normalizeUniversalTaxonFamilyKey('Clouded Leopard')
  );
  assert.notEqual(
    normalizeUniversalTaxonFamilyKey('Sambar'),
    normalizeUniversalTaxonFamilyKey('Spotted Deer')
  );
  assert.equal(getSpeciesDisplayTitle('Canis', 'Canis', 'genus'), 'Canis (genus)');
});
