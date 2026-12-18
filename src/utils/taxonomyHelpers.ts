export interface TaxonomicHierarchyMap {
  kingdom?: string | null;
  phylum?: string | null;
  class?: string | null;
  order?: string | null;
  family?: string | null;
  genus?: string | null;
  species?: string | null;
  subspecies?: string | null;
  taxonomy_id?: string | null;
  taxonomic_rank?: string | null;
  [key: string]: string | null | undefined;
}

export interface ClassificationStatusMeta {
  key: string;
  label: string;
  explanation: string;
  textClass: string;
  badgeClasses: string;
}

const RANK_LABELS: Record<string, string> = {
  subspecies: 'Subspecies',
  species: 'Species',
  genus: 'Genus rollup',
  family: 'Family rollup',
  order: 'Order rollup',
  class: 'Class rollup',
  phylum: 'Phylum rollup',
  kingdom: 'Kingdom rollup',
  non_wildlife: 'Non-wildlife',
  unknown: 'Unclassified',
};

export function formatTaxonomicRankLabel(rank?: string | null): string {
  const key = (rank || '').trim().toLowerCase();
  if (!key) return 'Species';
  return RANK_LABELS[key] || `${key.slice(0, 1).toUpperCase()}${key.slice(1)}`;
}

export function getClassificationStatusMeta(status?: string | null): ClassificationStatusMeta {
  const key = (status || '').trim().toLowerCase();
  switch (key) {
    case 'subspecies_confirmed':
      return {
        key,
        label: 'Subspecies confirmed',
        explanation: 'High-confidence subspecies classification supported by visual evidence.',
        textClass: 'text-emerald-300',
        badgeClasses: 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70',
      };
    case 'species_confirmed':
      return {
        key,
        label: 'Species confirmed',
        explanation: 'High-confidence species identification above margin and crop checks.',
        textClass: 'text-emerald-300',
        badgeClasses: 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70',
      };
    case 'genus_uncertain':
      return {
        key,
        label: 'Genus uncertain',
        explanation: 'Close species candidates in the same genus; rolled up to shared genus.',
        textClass: 'text-amber-300',
        badgeClasses: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
      };
    case 'family_fallback':
      return {
        key,
        label: 'Family fallback',
        explanation: 'Ambiguity spans multiple genera; rolled up to shared taxonomic family.',
        textClass: 'text-amber-300',
        badgeClasses: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
      };
    case 'needs_review':
      return {
        key,
        label: 'Needs review',
        explanation: 'Insufficient classifier support or degraded crop requires verification.',
        textClass: 'text-amber-300',
        badgeClasses: 'bg-amber-950/80 text-amber-300 border-amber-700/70',
      };
    case 'non_wildlife':
      return {
        key,
        label: 'Non-wildlife',
        explanation: 'Localized human or vehicle object rather than wildlife.',
        textClass: 'text-slate-300',
        badgeClasses: 'bg-slate-800 text-slate-300 border-slate-700',
      };
    case 'unknown':
    default:
      return {
        key: key || 'unknown',
        label: 'Unknown taxon',
        explanation: 'Species-level identification could not be reliably verified.',
        textClass: 'text-slate-400',
        badgeClasses: 'bg-slate-900 text-slate-300 border-slate-700',
      };
  }
}

export function formatTaxonomicBreadcrumb(
  hierarchy?: Record<string, string | null | undefined> | null,
  rank?: string | null
): string | null {
  if (!hierarchy) return null;
  const orderKeys = ['class', 'order', 'family', 'genus', 'species', 'subspecies'];
  const values: string[] = [];
  for (const k of orderKeys) {
    const raw = hierarchy[k];
    if (typeof raw === 'string' && raw.trim()) {
      const clean = raw.trim();
      if (!values.includes(clean)) {
        values.push(clean);
      }
    }
  }
  if (values.length === 0) return null;
  const cleanRank = (rank || '').trim().toLowerCase();
  if (cleanRank === 'non_wildlife') return null;
  if (values.length > 4) {
    return values.slice(values.length - 4).join(' · ');
  }
  return values.join(' · ');
}

export interface SeparatedConfidenceDisplay {
  detectorText: string;
  detectorPct: number | null;
  speciesText: string;
  speciesValue: number | null;
  hasClassifierScore: boolean;
}

export function formatSeparatedConfidences(
  detectorConfidence?: number | null,
  classificationConfidence?: number | null,
  legacySpeciesConfidence?: number | null
): SeparatedConfidenceDisplay {
  const detVal =
    typeof detectorConfidence === 'number' && Number.isFinite(detectorConfidence)
      ? detectorConfidence
      : null;
  const detPct = detVal !== null ? Number((detVal * 100).toFixed(1)) : null;
  const detectorText = detPct !== null ? `${detPct.toFixed(1)}%` : '—';

  // Strict honesty: explicit null means no classifier score was computed; never fall back to detectorConfidence
  let resolvedSpeciesVal: number | null = null;
  if (classificationConfidence !== undefined) {
    resolvedSpeciesVal =
      typeof classificationConfidence === 'number' && Number.isFinite(classificationConfidence)
        ? classificationConfidence
        : null;
  } else if (
    typeof legacySpeciesConfidence === 'number' &&
    Number.isFinite(legacySpeciesConfidence) &&
    legacySpeciesConfidence > 0
  ) {
    resolvedSpeciesVal = legacySpeciesConfidence;
  }

  const hasClassifierScore = resolvedSpeciesVal !== null;
  const speciesText = hasClassifierScore
    ? `${(resolvedSpeciesVal! * 100).toFixed(1)}%`
    : 'No classifier score';

  return {
    detectorText,
    detectorPct: detPct,
    speciesText,
    speciesValue: resolvedSpeciesVal,
    hasClassifierScore,
  };
}

const UNCERTAINTY_REASON_LABELS: Record<string, string> = {
  insufficient_visual_evidence:
    'Insufficient visual detail in crop (low resolution, heavy blur, or occlusion).',
  all_frames_unknown:
    'All sampled frames failed to reach minimum confidence for any species.',
  classifier_score_missing:
    'Classifier did not return a confidence score for this animal crop.',
  missing_classifier_score:
    'Classifier did not return a confidence score for this animal crop.',
  generic_or_blank_prediction:
    'Classifier returned only a generic animal label without a reliable species match.',
  below_min_species_confidence:
    'Top species score fell below the required confidence threshold.',
  low_confidence_species_uncertain:
    'Low classifier confidence for species-level confirmation; manual review recommended.',
  low_confidence_species_rolled_up_to_genus:
    'Low species confidence; safely rolled up to genus level.',
  low_confidence_higher_rank_prediction:
    'Low classifier confidence on a higher-rank taxonomy prediction.',
  medium_confidence_track_uncertain:
    'Track shows moderate classifier confidence; verify species label visually.',
  low_confidence_track_uncertain:
    'Track has low classifier confidence across sampled frames; manual review required.',
  majority_frames_flagged_needs_review:
    'Majority of sampled frames in this track were flagged for manual review.',
  no_observations:
    'No valid frame observations were recorded for this track.',
};

function humanizeUncertaintyReason(rawReason: string): string {
  const trimmed = rawReason.trim();
  const normalized = trimmed.toLowerCase();
  if (UNCERTAINTY_REASON_LABELS[normalized]) {
    return UNCERTAINTY_REASON_LABELS[normalized];
  }
  const rollupPatterns: Array<[RegExp, (rank: string) => string]> = [
    [
      /^track_conflicting_frames_rolled_up_to_([a-z]+)$/,
      (rank) => `Competing frame predictions within track were safely rolled up to ${rank} level.`,
    ],
    [
      /^track_rolled_up_to_([a-z]+)$/,
      (rank) => `Track consensus could not confirm species and rolled up to ${rank} level.`,
    ],
    [
      /^generic_ensemble_rolled_up_to_([a-z]+)$/,
      (rank) => `Generic ensemble output was rolled up to the common ${rank} ancestor.`,
    ],
    [
      /^taxonomy_rolled_up_to_([a-z]+)$/,
      (rank) => `Ambiguous species candidates were safely rolled up to ${rank} level.`,
    ],
    [
      /^competing_.*_rolled_up_to_([a-z]+)$/,
      (rank) => `Competing species candidates were safely rolled up to ${rank} level.`,
    ],
  ];
  for (const [pattern, formatter] of rollupPatterns) {
    const match = normalized.match(pattern);
    if (match?.[1]) {
      return formatter(match[1]);
    }
  }
  if (/^[a-z0-9_]+$/.test(trimmed)) {
    const words = trimmed.replace(/_/g, ' ');
    return words.charAt(0).toUpperCase() + words.slice(1) + '.';
  }
  return trimmed;
}

export function formatUncertaintyReason(
  reason?: string | null,
  originalPrediction?: string | null,
  originalPredictionConfidence?: number | null
): string | null {
  const parts: string[] = [];
  if (reason && reason.trim()) {
    parts.push(humanizeUncertaintyReason(reason));
  }
  if (originalPrediction && originalPrediction.trim()) {
    const confStr =
      typeof originalPredictionConfidence === 'number' &&
      Number.isFinite(originalPredictionConfidence)
        ? ` (${(originalPredictionConfidence * 100).toFixed(1)}%)`
        : '';
    parts.push(`Top raw candidate: ${originalPrediction.trim()}${confStr}`);
  }
  return parts.length > 0 ? parts.join(' — ') : null;
}

const CANONICAL_SPECIES_KEY_MAP: Record<string, string> = {
  // Felids
  'bengal tiger': 'panthera_tigris',
  'royal bengal tiger': 'panthera_tigris',
  'siberian tiger': 'panthera_tigris',
  'amur tiger': 'panthera_tigris',
  tiger: 'panthera_tigris',
  'panthera tigris': 'panthera_tigris',
  'panthera tigris tigris': 'panthera_tigris',

  'indian leopard': 'panthera_pardus',
  'african leopard': 'panthera_pardus',
  leopard: 'panthera_pardus',
  'panthera pardus': 'panthera_pardus',

  'snow leopard': 'panthera_uncia',
  'panthera uncia': 'panthera_uncia',
  'uncia uncia': 'panthera_uncia',

  'clouded leopard': 'neofelis_nebulosa',
  'neofelis nebulosa': 'neofelis_nebulosa',

  'asiatic lion': 'panthera_leo',
  'african lion': 'panthera_leo',
  lion: 'panthera_leo',
  'panthera leo': 'panthera_leo',

  jaguar: 'panthera_onca',
  'panthera onca': 'panthera_onca',
  cheetah: 'acinonyx_jubatus',
  'acinonyx jubatus': 'acinonyx_jubatus',
  cougar: 'puma_concolor',
  puma: 'puma_concolor',
  'mountain lion': 'puma_concolor',
  'puma concolor': 'puma_concolor',

  'jungle cat': 'felis_chaus',
  'felis chaus': 'felis_chaus',
  'leopard cat': 'prionailurus_bengalensis',
  'prionailurus bengalensis': 'prionailurus_bengalensis',
  'domestic cat': 'felis_catus',
  cat: 'felis_catus',
  'felis catus': 'felis_catus',

  // Canids (kept strictly distinct)
  'gray wolf': 'canis_lupus',
  'grey wolf': 'canis_lupus',
  'indian wolf': 'canis_lupus',
  'timber wolf': 'canis_lupus',
  wolf: 'canis_lupus',
  'canis lupus': 'canis_lupus',
  'canis lupus pallipes': 'canis_lupus',

  'domestic dog': 'canis_lupus_familiaris',
  dog: 'canis_lupus_familiaris',
  'feral dog': 'canis_lupus_familiaris',
  'free-ranging dog': 'canis_lupus_familiaris',
  'canis lupus familiaris': 'canis_lupus_familiaris',
  'canis familiaris': 'canis_lupus_familiaris',

  'golden jackal': 'canis_aureus',
  'indian jackal': 'canis_aureus',
  jackal: 'canis_aureus',
  'canis aureus': 'canis_aureus',

  'black-backed jackal': 'lupulella_mesomelas',
  'lupulella mesomelas': 'lupulella_mesomelas',

  coyote: 'canis_latrans',
  'canis latrans': 'canis_latrans',

  dhole: 'cuon_alpinus',
  'asiatic wild dog': 'cuon_alpinus',
  'indian wild dog': 'cuon_alpinus',
  'cuon alpinus': 'cuon_alpinus',

  'red fox': 'vulpes_vulpes',
  fox: 'vulpes_vulpes',
  'vulpes vulpes': 'vulpes_vulpes',
  'bengal fox': 'vulpes_bengalensis',
  'indian fox': 'vulpes_bengalensis',
  'vulpes bengalensis': 'vulpes_bengalensis',

  // Elephants (kept strictly distinct)
  'asian elephant': 'elephas_maximus',
  'indian elephant': 'elephas_maximus',
  'elephas maximus': 'elephas_maximus',
  'elephas maximus indicus': 'elephas_maximus',

  'african savanna elephant': 'loxodonta_africana',
  'african bush elephant': 'loxodonta_africana',
  'african elephant': 'loxodonta_africana',
  'loxodonta africana': 'loxodonta_africana',

  'african forest elephant': 'loxodonta_cyclotis',
  'loxodonta cyclotis': 'loxodonta_cyclotis',

  // Bears
  'sloth bear': 'melursus_ursinus',
  'melursus ursinus': 'melursus_ursinus',
  'asiatic black bear': 'ursus_thibetanus',
  'himalayan black bear': 'ursus_thibetanus',
  'ursus thibetanus': 'ursus_thibetanus',
  'american black bear': 'ursus_americanus',
  'ursus americanus': 'ursus_americanus',
  'brown bear': 'ursus_arctos',
  'grizzly bear': 'ursus_arctos',
  'ursus arctos': 'ursus_arctos',
  'sun bear': 'helarctos_malayanus',
  'helarctos malayanus': 'helarctos_malayanus',

  // Bovids / Cervids / Ungulates / Rhinos
  gaur: 'bos_gaurus',
  'indian gaur': 'bos_gaurus',
  'indian bison': 'bos_gaurus',
  'bos gaurus': 'bos_gaurus',
  'wild water buffalo': 'bubalus_arnee',
  'bubalus arnee': 'bubalus_arnee',
  'domestic cattle': 'bos_taurus',
  cattle: 'bos_taurus',
  'bos taurus': 'bos_taurus',

  'wild boar': 'sus_scrofa',
  'eurasian wild boar': 'sus_scrofa',
  'sus scrofa': 'sus_scrofa',

  sambar: 'rusa_unicolor',
  'sambar deer': 'rusa_unicolor',
  'rusa unicolor': 'rusa_unicolor',
  'spotted deer': 'axis_axis',
  chital: 'axis_axis',
  cheetal: 'axis_axis',
  'axis axis': 'axis_axis',
  'barking deer': 'muntiacus_muntjak',
  'indian muntjac': 'muntiacus_muntjak',
  'muntiacus muntjak': 'muntiacus_muntjak',
  nilgai: 'boselaphus_tragocamelus',
  'boselaphus tragocamelus': 'boselaphus_tragocamelus',
  blackbuck: 'antilope_cervicapra',
  'antilope cervicapra': 'antilope_cervicapra',

  'greater one-horned rhinoceros': 'rhinoceros_unicornis',
  'indian rhinoceros': 'rhinoceros_unicornis',
  'rhinoceros unicornis': 'rhinoceros_unicornis',
  'white rhinoceros': 'ceratotherium_simum',
  'ceratotherium simum': 'ceratotherium_simum',
  'black rhinoceros': 'diceros_bicornis',
  'diceros bicornis': 'diceros_bicornis',

  // Primates / Birds / Reptiles
  'rhesus macaque': 'macaca_mulatta',
  'macaca mulatta': 'macaca_mulatta',
  'bonnet macaque': 'macaca_radiata',
  'macaca radiata': 'macaca_radiata',
  'northern plains gray langur': 'semnopithecus_entellus',
  'hanuman langur': 'semnopithecus_entellus',
  'gray langur': 'semnopithecus_entellus',
  'semnopithecus entellus': 'semnopithecus_entellus',

  'indian peafowl': 'pavo_cristatus',
  peacock: 'pavo_cristatus',
  'pavo cristatus': 'pavo_cristatus',
  'great hornbill': 'buceros_bicornis',
  'buceros bicornis': 'buceros_bicornis',
  'mugger crocodile': 'crocodylus_palustris',
  'crocodylus palustris': 'crocodylus_palustris',
  'indian python': 'python_molurus',
  'python molurus': 'python_molurus',
  'king cobra': 'ophiophagus_hannah',
  'ophiophagus hannah': 'ophiophagus_hannah',
};

export function normalizeUniversalTaxonFamilyKey(
  speciesLabel: string,
  scientificName?: string | null,
  hierarchy?: Record<string, string | null | undefined> | null,
  speciesFamily?: string | null
): string {
  if (speciesFamily && speciesFamily.trim()) {
    return speciesFamily
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_|_$/g, '');
  }

  const candidates = [
    scientificName,
    hierarchy?.subspecies,
    hierarchy?.species,
    speciesLabel,
    hierarchy?.genus,
    hierarchy?.family,
  ];

  for (const raw of candidates) {
    if (!raw || !raw.trim()) continue;
    const clean = raw
      .trim()
      .toLowerCase()
      .replace(/[_-]+/g, ' ')
      .replace(/\s+/g, ' ');
    if (CANONICAL_SPECIES_KEY_MAP[clean]) {
      return CANONICAL_SPECIES_KEY_MAP[clean];
    }
  }

  const fallbackRaw = (scientificName || speciesLabel || '').trim().toLowerCase();
  return fallbackRaw.replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'unknown';
}

export function getSpeciesDisplayTitle(
  commonName?: string | null,
  speciesLabel?: string | null,
  taxonomicRank?: string | null
): string {
  const base = (commonName || speciesLabel || 'Unknown / Needs Review').trim();
  const rank = (taxonomicRank || '').trim().toLowerCase();
  if (rank === 'genus' && !base.toLowerCase().includes('genus') && !base.toLowerCase().includes('uncertain')) {
    return `${base} (genus)`;
  }
  if (rank === 'family' && !base.toLowerCase().includes('family')) {
    return `${base} (family)`;
  }
  return base;
}
