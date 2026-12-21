import express, { Request, Response, Router } from 'express';

function renderPreviewSvg(title: string, subtitle: string, accent = '#10b981', boxLabel?: string): string {
  const esc = (s: string) =>
    s
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="500" viewBox="0 0 800 500">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#07111a"/>
      <stop offset="100%" stop-color="#111d29"/>
    </linearGradient>
  </defs>
  <rect width="800" height="500" fill="url(#bg)"/>
  <g stroke="#1e293b" stroke-width="1" opacity="0.6">
    <line x1="0" y1="125" x2="800" y2="125"/>
    <line x1="0" y1="250" x2="800" y2="250"/>
    <line x1="0" y1="375" x2="800" y2="375"/>
    <line x1="200" y1="0" x2="200" y2="500"/>
    <line x1="400" y1="0" x2="400" y2="500"/>
    <line x1="600" y1="0" x2="600" y2="500"/>
  </g>
  ${
    boxLabel
      ? `<rect x="190" y="130" width="320" height="240" fill="none" stroke="${esc(accent)}" stroke-width="2.5" rx="6"/>
         <rect x="190" y="106" width="220" height="24" fill="${esc(accent)}" rx="4"/>
         <text x="200" y="122" fill="#020617" font-family="monospace" font-size="12" font-weight="bold">${esc(boxLabel)}</text>`
      : ''
  }
  <text x="772" y="38" text-anchor="end" fill="#f8fafc" font-family="monospace" font-size="17" font-weight="bold">${esc(title)}</text>
  <text x="772" y="60" text-anchor="end" fill="#94a3b8" font-family="monospace" font-size="12">${esc(subtitle)}</text>
  <text x="28" y="472" fill="#64748b" font-family="monospace" font-size="11">WICPS LOCAL PREVIEW FRAME (NON-PRODUCTION)</text>
</svg>`;
}

const REFERENCE_TAXA = [
  { taxonomy_id: 'spn:panthera_tigris', scientific_name: 'Panthera tigris', common_name: 'Bengal Tiger', taxonomic_rank: 'species', species_family: 'panthera_tigris', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera', species: 'Panthera tigris' }, aliases: ['Tiger', 'Bengal Tiger'] },
  { taxonomy_id: 'spn:panthera_pardus', scientific_name: 'Panthera pardus', common_name: 'Indian Leopard', taxonomic_rank: 'species', species_family: 'panthera_pardus', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera', species: 'Panthera pardus' }, aliases: ['Leopard', 'Indian Leopard'] },
  { taxonomy_id: 'spn:panthera_uncia', scientific_name: 'Panthera uncia', common_name: 'Snow Leopard', taxonomic_rank: 'species', species_family: 'panthera_uncia', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera', species: 'Panthera uncia' }, aliases: ['Snow Leopard'] },
  { taxonomy_id: 'spn:neofelis_nebulosa', scientific_name: 'Neofelis nebulosa', common_name: 'Clouded Leopard', taxonomic_rank: 'species', species_family: 'neofelis_nebulosa', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Neofelis', species: 'Neofelis nebulosa' }, aliases: ['Clouded Leopard'] },
  { taxonomy_id: 'spn:panthera_leo', scientific_name: 'Panthera leo', common_name: 'Asiatic Lion', taxonomic_rank: 'species', species_family: 'panthera_leo', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera', species: 'Panthera leo' }, aliases: ['Lion'] },
  { taxonomy_id: 'spn:canis_lupus', scientific_name: 'Canis lupus', common_name: 'Gray Wolf', taxonomic_rank: 'species', species_family: 'canis_lupus', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Canis', species: 'Canis lupus' }, aliases: ['Gray Wolf', 'Wolf'] },
  { taxonomy_id: 'spn:canis_lupus_familiaris', scientific_name: 'Canis lupus familiaris', common_name: 'Domestic Dog', taxonomic_rank: 'subspecies', species_family: 'canis_lupus_familiaris', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Canis', species: 'Canis lupus', subspecies: 'Canis lupus familiaris' }, aliases: ['Domestic Dog', 'Dog'] },
  { taxonomy_id: 'spn:canis_aureus', scientific_name: 'Canis aureus', common_name: 'Golden Jackal', taxonomic_rank: 'species', species_family: 'canis_aureus', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Canis', species: 'Canis aureus' }, aliases: ['Golden Jackal', 'Jackal'] },
  { taxonomy_id: 'spn:cuon_alpinus', scientific_name: 'Cuon alpinus', common_name: 'Dhole', taxonomic_rank: 'species', species_family: 'cuon_alpinus', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Cuon', species: 'Cuon alpinus' }, aliases: ['Dhole', 'Asiatic Wild Dog'] },
  { taxonomy_id: 'spn:vulpes_vulpes', scientific_name: 'Vulpes vulpes', common_name: 'Red Fox', taxonomic_rank: 'species', species_family: 'vulpes_vulpes', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Vulpes', species: 'Vulpes vulpes' }, aliases: ['Red Fox'] },
  { taxonomy_id: 'spn:elephas_maximus', scientific_name: 'Elephas maximus', common_name: 'Asian Elephant', taxonomic_rank: 'species', species_family: 'elephas_maximus', hierarchy: { class: 'Mammalia', order: 'Proboscidea', family: 'Elephantidae', genus: 'Elephas', species: 'Elephas maximus' }, aliases: ['Asian Elephant'] },
  { taxonomy_id: 'spn:loxodonta_africana', scientific_name: 'Loxodonta africana', common_name: 'African Savanna Elephant', taxonomic_rank: 'species', species_family: 'loxodonta_africana', hierarchy: { class: 'Mammalia', order: 'Proboscidea', family: 'Elephantidae', genus: 'Loxodonta', species: 'Loxodonta africana' }, aliases: ['African Elephant'] },
  { taxonomy_id: 'spn:melursus_ursinus', scientific_name: 'Melursus ursinus', common_name: 'Sloth Bear', taxonomic_rank: 'species', species_family: 'melursus_ursinus', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Ursidae', genus: 'Melursus', species: 'Melursus ursinus' }, aliases: ['Sloth Bear'] },
  { taxonomy_id: 'spn:ursus_thibetanus', scientific_name: 'Ursus thibetanus', common_name: 'Asiatic Black Bear', taxonomic_rank: 'species', species_family: 'ursus_thibetanus', hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Ursidae', genus: 'Ursus', species: 'Ursus thibetanus' }, aliases: ['Asiatic Black Bear'] },
  { taxonomy_id: 'spn:rusa_unicolor', scientific_name: 'Rusa unicolor', common_name: 'Sambar', taxonomic_rank: 'species', species_family: 'rusa_unicolor', hierarchy: { class: 'Mammalia', order: 'Cetartiodactyla', family: 'Cervidae', genus: 'Rusa', species: 'Rusa unicolor' }, aliases: ['Sambar Deer'] },
  { taxonomy_id: 'spn:axis_axis', scientific_name: 'Axis axis', common_name: 'Spotted Deer', taxonomic_rank: 'species', species_family: 'axis_axis', hierarchy: { class: 'Mammalia', order: 'Cetartiodactyla', family: 'Cervidae', genus: 'Axis', species: 'Axis axis' }, aliases: ['Chital'] },
  { taxonomy_id: 'spn:bos_gaurus', scientific_name: 'Bos gaurus', common_name: 'Gaur', taxonomic_rank: 'species', species_family: 'bos_gaurus', hierarchy: { class: 'Mammalia', order: 'Cetartiodactyla', family: 'Bovidae', genus: 'Bos', species: 'Bos gaurus' }, aliases: ['Gaur', 'Indian Bison'] },
  { taxonomy_id: 'spn:sus_scrofa', scientific_name: 'Sus scrofa', common_name: 'Wild Boar', taxonomic_rank: 'species', species_family: 'sus_scrofa', hierarchy: { class: 'Mammalia', order: 'Cetartiodactyla', family: 'Suidae', genus: 'Sus', species: 'Sus scrofa' }, aliases: ['Wild Boar'] },
  { taxonomy_id: 'spn:rhinoceros_unicornis', scientific_name: 'Rhinoceros unicornis', common_name: 'Greater One-horned Rhinoceros', taxonomic_rank: 'species', species_family: 'rhinoceros_unicornis', hierarchy: { class: 'Mammalia', order: 'Perissodactyla', family: 'Rhinocerotidae', genus: 'Rhinoceros', species: 'Rhinoceros unicornis' }, aliases: ['Indian Rhinoceros'] },
  { taxonomy_id: 'spn:macaca_mulatta', scientific_name: 'Macaca mulatta', common_name: 'Rhesus Macaque', taxonomic_rank: 'species', species_family: 'macaca_mulatta', hierarchy: { class: 'Mammalia', order: 'Primates', family: 'Cercopithecidae', genus: 'Macaca', species: 'Macaca mulatta' }, aliases: ['Rhesus Macaque'] },
  { taxonomy_id: 'spn:semnopithecus_entellus', scientific_name: 'Semnopithecus entellus', common_name: 'Northern Plains Gray Langur', taxonomic_rank: 'species', species_family: 'semnopithecus_entellus', hierarchy: { class: 'Mammalia', order: 'Primates', family: 'Cercopithecidae', genus: 'Semnopithecus', species: 'Semnopithecus entellus' }, aliases: ['Hanuman Langur'] },
  { taxonomy_id: 'spn:pavo_cristatus', scientific_name: 'Pavo cristatus', common_name: 'Indian Peafowl', taxonomic_rank: 'species', species_family: 'pavo_cristatus', hierarchy: { class: 'Aves', order: 'Galliformes', family: 'Phasianidae', genus: 'Pavo', species: 'Pavo cristatus' }, aliases: ['Peacock'] },
  { taxonomy_id: 'spn:crocodylus_palustris', scientific_name: 'Crocodylus palustris', common_name: 'Mugger Crocodile', taxonomic_rank: 'species', species_family: 'crocodylus_palustris', hierarchy: { class: 'Reptilia', order: 'Crocodylia', family: 'Crocodylidae', genus: 'Crocodylus', species: 'Crocodylus palustris' }, aliases: ['Mugger Crocodile'] },
];

const PREVIEW_DETECTIONS = [
  {
    id: 'det-wolf-canid-001',
    source_filename: 'bandipur_canid_pair_ir.jpg',
    content_type: 'image/jpeg',
    file_size_bytes: 412890,
    width: 1280,
    height: 720,
    image_object_key: 'preview/bandipur_canid_pair_ir.jpg',
    image_url: '/api/v1/detections/det-wolf-canid-001/image',
    storage_backend: 'local',
    processing_status: 'completed',
    detection_count: 2,
    animal_count: 2,
    primary_species: 'Gray Wolf',
    primary_common_name: 'Gray Wolf',
    primary_scientific_name: 'Canis lupus',
    primary_confidence: 0.89,
    primary_taxonomic_rank: 'species',
    primary_classification_status: 'species_confirmed',
    primary_taxonomy_id: 'spn:canis_lupus',
    primary_hierarchy: {
      class: 'Mammalia',
      order: 'Carnivora',
      family: 'Canidae',
      genus: 'Canis',
      species: 'Canis lupus',
    },
    country_code: 'IND',
    admin1_region: 'KA',
    latitude: 11.664,
    longitude: 76.628,
    location_name: 'Mangala Corridor Trap 04',
    generated_sighting_id: 's-wolf-001',
    sighting_integration_status: 'created',
    generated_alert_ids: [],
    generated_alerts: [],
    detector_model: 'MegaDetector v5a',
    classifier_model: 'SpeciesNet v4.0.3a',
    inference_duration_ms: 428,
    model_metadata: {
      detector_model: 'MegaDetector v5a',
      classifier_model: 'SpeciesNet v4.0.3a',
      speciesnet_version: '4.0.3a',
      geofence_enabled: true,
      country_code: 'IND',
      min_detection_confidence: 0.2,
      min_species_confidence: 0.5,
      thermal_imagery_supported: false,
      imagery_notice: 'Calibrated for RGB and IR trap imagery.',
      reid_enabled: true,
      reid_model: 'BVRA/MegaDescriptor-T-224',
      reid_license: 'CC-BY-NC-4.0',
      reid_match_threshold: 0.72,
      reid_ambiguous_threshold: 0.62,
    },
    detections: [
      {
        index: 1,
        category: 'animal',
        detector_confidence: 0.94,
        bbox: {
          xmin: 0.18,
          ymin: 0.24,
          width: 0.34,
          height: 0.48,
          pixel_xmin: 230,
          pixel_ymin: 173,
          pixel_width: 435,
          pixel_height: 345,
        },
        species_label: 'Gray Wolf',
        common_name: 'Gray Wolf',
        scientific_name: 'Canis lupus',
        taxonomic_level: 'species',
        taxonomic_rank: 'species',
        classification_status: 'species_confirmed',
        classification_confidence: 0.89,
        taxonomy_raw: 'mammalia;carnivora;canidae;canis;lupus;gray wolf',
        taxonomy_id: 'spn:canis_lupus',
        taxonomic_hierarchy: {
          class: 'Mammalia',
          order: 'Carnivora',
          family: 'Canidae',
          genus: 'Canis',
          species: 'Canis lupus',
        },
        species_confidence: 0.89,
        prediction_source: 'speciesnet_ensemble',
        needs_review: false,
        top_candidates: [
          { species_label: 'Gray Wolf', common_name: 'Gray Wolf', scientific_name: 'Canis lupus', confidence: 0.89, taxonomic_rank: 'species' },
          { species_label: 'Golden Jackal', common_name: 'Golden Jackal', scientific_name: 'Canis aureus', confidence: 0.065, taxonomic_rank: 'species' },
          { species_label: 'Domestic Dog', common_name: 'Domestic Dog', scientific_name: 'Canis lupus familiaris', confidence: 0.03, taxonomic_rank: 'subspecies' },
        ],
        individual_reid_status: 'matched_existing',
        animal_identity_id: 'anim-wolf-001',
        animal_code: 'WLF-001',
        reid_decision: 'matched',
        reid_review_status: 'confirmed',
        reid_similarity_score: 0.87,
        crop_image_url: '/api/v1/detections/det-wolf-canid-001/crops/1',
        crop_quality: {
          passed: true,
          width: 435,
          height: 345,
          blur_score: 84.2,
          quality_score: 0.91,
          area_ratio: 0.163,
          edge_clipped: false,
          is_blurry: false,
          is_low_light: false,
          is_low_resolution: false,
          reasons: [],
        },
      },
      {
        index: 2,
        category: 'animal',
        detector_confidence: 0.88,
        bbox: {
          xmin: 0.57,
          ymin: 0.3,
          width: 0.28,
          height: 0.42,
          pixel_xmin: 730,
          pixel_ymin: 216,
          pixel_width: 358,
          pixel_height: 302,
        },
        species_label: 'Canis',
        common_name: 'Canis (genus)',
        scientific_name: 'Canis',
        taxonomic_level: 'genus',
        taxonomic_rank: 'genus',
        classification_status: 'genus_uncertain',
        classification_confidence: 0.51,
        taxonomy_raw: 'mammalia;carnivora;canidae;canis;;canis',
        taxonomy_id: 'spn:genus:canis',
        taxonomic_hierarchy: {
          class: 'Mammalia',
          order: 'Carnivora',
          family: 'Canidae',
          genus: 'Canis',
        },
        original_prediction: 'Gray Wolf',
        original_prediction_confidence: 0.51,
        uncertainty_reason: 'Close margin between Canis lupus and Canis lupus familiaris on low-light blurry crop — rolled up to Canis genus.',
        species_confidence: 0.51,
        prediction_source: 'speciesnet_lca_rollup',
        needs_review: true,
        top_candidates: [
          { species_label: 'Gray Wolf', common_name: 'Gray Wolf', scientific_name: 'Canis lupus', confidence: 0.51, taxonomic_rank: 'species', regional_boost_applied: true },
          { species_label: 'Domestic Dog', common_name: 'Domestic Dog', scientific_name: 'Canis lupus familiaris', confidence: 0.46, taxonomic_rank: 'subspecies' },
          { species_label: 'Golden Jackal', common_name: 'Golden Jackal', scientific_name: 'Canis aureus', confidence: 0.02, taxonomic_rank: 'species' },
        ],
        individual_reid_status: 'needs_review',
        reid_decision: 'needs_review',
        reid_review_status: 'pending',
        reid_review_reason: 'Degraded motion-blurred crop; held for human confirmation.',
        crop_image_url: '/api/v1/detections/det-wolf-canid-001/crops/2',
        crop_quality: {
          passed: false,
          reason: 'Motion blur & low illumination',
          width: 358,
          height: 302,
          blur_score: 18.4,
          quality_score: 0.34,
          area_ratio: 0.118,
          edge_clipped: false,
          is_blurry: true,
          is_low_light: true,
          is_low_resolution: false,
          reasons: ['blurry', 'low_light'],
        },
      },
    ],
    can_delete: false,
    created_at: '2026-12-15T18:20:00Z',
    updated_at: '2026-12-15T18:20:01Z',
  },
  {
    id: 'det-detector-only-002',
    source_filename: 'distant_silhouette_ridge.jpg',
    content_type: 'image/jpeg',
    file_size_bytes: 198420,
    width: 1280,
    height: 720,
    image_object_key: 'preview/distant_silhouette_ridge.jpg',
    image_url: '/api/v1/detections/det-detector-only-002/image',
    storage_backend: 'local',
    processing_status: 'needs_review',
    detection_count: 1,
    animal_count: 1,
    primary_species: 'Unknown / Needs Review',
    primary_common_name: 'Unknown / Needs Review',
    primary_scientific_name: null,
    primary_confidence: null,
    primary_taxonomic_rank: 'unknown',
    primary_classification_status: 'needs_review',
    country_code: 'IND',
    location_name: 'Hediyala Boundary Sector 2',
    generated_alert_ids: [],
    generated_alerts: [],
    detector_model: 'MegaDetector v5a',
    classifier_model: 'SpeciesNet v4.0.3a',
    inference_duration_ms: 312,
    model_metadata: {
      detector_model: 'MegaDetector v5a',
      classifier_model: 'SpeciesNet v4.0.3a',
      speciesnet_version: '4.0.3a',
      geofence_enabled: true,
      country_code: 'IND',
      min_detection_confidence: 0.2,
      min_species_confidence: 0.5,
      thermal_imagery_supported: false,
      imagery_notice: 'Calibrated for RGB and IR trap imagery.',
    },
    detections: [
      {
        index: 1,
        category: 'animal',
        detector_confidence: 0.87,
        bbox: {
          xmin: 0.4,
          ymin: 0.35,
          width: 0.14,
          height: 0.16,
          pixel_xmin: 512,
          pixel_ymin: 252,
          pixel_width: 179,
          pixel_height: 115,
        },
        species_label: 'Unknown / Needs Review',
        common_name: 'Unknown / Needs Review',
        scientific_name: null,
        taxonomic_level: 'unknown',
        taxonomic_rank: 'unknown',
        classification_status: 'needs_review',
        classification_confidence: null,
        uncertainty_reason: 'SpeciesNet returned no score above abstention floor; detector localization (87.0%) is never used as species certainty.',
        species_confidence: 0.0,
        prediction_source: 'detector_only_abstained',
        needs_review: true,
        top_candidates: [],
        individual_reid_status: 'skipped_low_quality',
        crop_quality: {
          passed: false,
          reason: 'Low resolution far-field crop',
          width: 179,
          height: 115,
          blur_score: 21.0,
          quality_score: 0.28,
          is_low_resolution: true,
          reasons: ['low_resolution'],
        },
      },
    ],
    can_delete: false,
    created_at: '2026-12-15T16:10:00Z',
    updated_at: '2026-12-15T16:10:01Z',
  },
];

const PREVIEW_VIDEO_JOB = {
  id: 'vid-snow-leopard-001',
  source_filename: 'spiti_ridge_felid_patrol.mp4',
  content_type: 'video/mp4',
  file_size_bytes: 8420100,
  storage_backend: 'local',
  source_video_url: '/api/v1/detections/videos/vid-snow-leopard-001/video?variant=source',
  processed_video_ready: false,
  processed_video_url: null,
  thumbnail_url: '/api/v1/detections/videos/vid-snow-leopard-001/thumbnail',
  duration_seconds: 12.0,
  source_fps: 30.0,
  width: 1920,
  height: 1080,
  total_frames: 360,
  sample_fps: 2,
  sampled_frames_count: 24,
  frames_processed: 24,
  status: 'completed',
  progress_percent: 100,
  current_stage: 'completed',
  processing_duration_ms: 4120,
  total_detection_events: 4,
  unique_tracks_count: 2,
  unique_animals_count: 2,
  primary_species: 'Snow Leopard',
  primary_confidence: 0.91,
  primary_taxonomic_rank: 'species',
  primary_classification_status: 'species_confirmed',
  primary_taxonomy_id: 'spn:panthera_uncia',
  primary_hierarchy: {
    class: 'Mammalia',
    order: 'Carnivora',
    family: 'Felidae',
    genus: 'Panthera',
    species: 'Panthera uncia',
  },
  species_summary: [
    {
      species_label: 'Snow Leopard',
      common_name: 'Snow Leopard',
      scientific_name: 'Panthera uncia',
      taxonomic_rank: 'species',
      classification_status: 'species_confirmed',
      taxonomy_id: 'spn:panthera_uncia',
      taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera', species: 'Panthera uncia' },
      unique_count: 1,
      total_appearances: 2,
      avg_confidence: 0.88,
      max_confidence: 0.91,
      first_seen_seconds: 2.0,
      last_seen_seconds: 4.0,
      track_ids: [1],
    },
    {
      species_label: 'Panthera',
      common_name: 'Panthera (genus)',
      scientific_name: 'Panthera',
      taxonomic_rank: 'genus',
      classification_status: 'genus_uncertain',
      taxonomy_id: 'spn:genus:panthera',
      taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera' },
      unique_count: 1,
      total_appearances: 2,
      avg_confidence: 0.54,
      max_confidence: 0.58,
      first_seen_seconds: 8.5,
      last_seen_seconds: 10.0,
      track_ids: [2],
    },
  ],
  tracks_summary: [
    {
      track_id: 1,
      category: 'animal',
      species_label: 'Snow Leopard',
      common_name: 'Snow Leopard',
      scientific_name: 'Panthera uncia',
      taxonomic_rank: 'species',
      classification_status: 'species_confirmed',
      taxonomy_id: 'spn:panthera_uncia',
      detector_confidence: 0.95,
      classification_confidence: 0.88,
      first_seen_seconds: 2.0,
      last_seen_seconds: 4.0,
      duration_seconds: 2.0,
      frame_count: 2,
      avg_confidence: 0.88,
      max_confidence: 0.91,
      needs_review: false,
      best_frame_index: 8,
      best_timestamp_seconds: 4.0,
      animal_identity_id: 'anim-snl-001',
      animal_code: 'SNL-001',
      reid_decision: 'matched',
      reid_review_status: 'confirmed',
      reid_similarity_score: 0.84,
    },
    {
      track_id: 2,
      category: 'animal',
      species_label: 'Panthera',
      common_name: 'Panthera (genus)',
      scientific_name: 'Panthera',
      taxonomic_rank: 'genus',
      classification_status: 'genus_uncertain',
      taxonomy_id: 'spn:genus:panthera',
      original_prediction: 'Indian Leopard',
      uncertainty_reason: 'Temporal quality-weighted voting split between Panthera pardus and Panthera uncia across shadowed frames -> genus rollup.',
      detector_confidence: 0.86,
      classification_confidence: 0.54,
      first_seen_seconds: 8.5,
      last_seen_seconds: 10.0,
      duration_seconds: 1.5,
      frame_count: 2,
      avg_confidence: 0.54,
      max_confidence: 0.58,
      needs_review: true,
      best_frame_index: 20,
      best_timestamp_seconds: 10.0,
    },
  ],
  events: [
    {
      id: 'vev-1a',
      job_id: 'vid-snow-leopard-001',
      track_id: 1,
      frame_index: 4,
      timestamp_seconds: 2.0,
      category: 'animal',
      species_label: 'Snow Leopard',
      common_name: 'Snow Leopard',
      scientific_name: 'Panthera uncia',
      detector_confidence: 0.92,
      species_confidence: 0.88,
      classification_confidence: 0.88,
      taxonomic_rank: 'species',
      classification_status: 'species_confirmed',
      needs_review: false,
      bbox: { xmin: 0.21, ymin: 0.31, width: 0.29, height: 0.39 },
      is_track_first_seen: true,
      animal_identity_id: 'anim-snl-001',
      animal_code: 'SNL-001',
    },
    {
      id: 'vev-1',
      job_id: 'vid-snow-leopard-001',
      track_id: 1,
      frame_index: 8,
      timestamp_seconds: 4.0,
      category: 'animal',
      species_label: 'Snow Leopard',
      common_name: 'Snow Leopard',
      scientific_name: 'Panthera uncia',
      detector_confidence: 0.95,
      species_confidence: 0.88,
      classification_confidence: 0.88,
      taxonomic_rank: 'species',
      classification_status: 'species_confirmed',
      needs_review: false,
      bbox: { xmin: 0.25, ymin: 0.3, width: 0.3, height: 0.4 },
      is_track_first_seen: false,
      animal_identity_id: 'anim-snl-001',
      animal_code: 'SNL-001',
    },
    {
      id: 'vev-2a',
      job_id: 'vid-snow-leopard-001',
      track_id: 2,
      frame_index: 17,
      timestamp_seconds: 8.5,
      category: 'animal',
      species_label: 'Panthera',
      common_name: 'Panthera (genus)',
      scientific_name: 'Panthera',
      detector_confidence: 0.84,
      species_confidence: 0.54,
      classification_confidence: 0.54,
      taxonomic_rank: 'genus',
      classification_status: 'genus_uncertain',
      original_prediction: 'Indian Leopard',
      uncertainty_reason: 'track_conflicting_frames_rolled_up_to_genus',
      needs_review: true,
      bbox: { xmin: 0.58, ymin: 0.43, width: 0.17, height: 0.24 },
      is_track_first_seen: true,
    },
    {
      id: 'vev-2',
      job_id: 'vid-snow-leopard-001',
      track_id: 2,
      frame_index: 20,
      timestamp_seconds: 10.0,
      category: 'animal',
      species_label: 'Panthera',
      common_name: 'Panthera (genus)',
      scientific_name: 'Panthera',
      detector_confidence: 0.86,
      species_confidence: 0.54,
      classification_confidence: 0.54,
      taxonomic_rank: 'genus',
      classification_status: 'genus_uncertain',
      original_prediction: 'Indian Leopard',
      uncertainty_reason: 'track_conflicting_frames_rolled_up_to_genus',
      needs_review: true,
      bbox: { xmin: 0.6, ymin: 0.42, width: 0.18, height: 0.25 },
      is_track_first_seen: false,
    },
  ],
  detector_model: 'MegaDetector v5a',
  classifier_model: 'SpeciesNet v4.0.3a',
  tracker_name: 'ByteTrack',
  country_code: 'IND',
  location_name: 'Kibber Alpine Ridge',
  can_cancel: false,
  can_retry: false,
  can_delete: false,
  is_deleted: false,
  created_at: '2026-12-15T14:00:00Z',
  updated_at: '2026-12-15T14:00:08Z',
};

const PREVIEW_CCTV_CAMERAS = [
  {
    id: 'cctv-cam-01',
    camera_code: 'CAM-BNP-01',
    name: 'Mangala Corridor Gate 1',
    location_name: 'Mangala Fringe',
    forest_range: 'Bandipur Range',
    district: 'Chamarajanagar',
    latitude: 11.664,
    longitude: 76.628,
    stream_protocol: 'rtsp',
    masked_stream_hint: 'rtsp://***:***@10.24.8.12:554/stream1',
    has_credentials: true,
    enabled: true,
    monitoring_desired: true,
    connection_status: 'online',
    worker_status: 'running',
    worker_alive: true,
    confidence_threshold: 0.45,
    frame_interval_seconds: 2,
    input_width: 960,
    detection_cooldown_seconds: 30,
    reconnect_interval_seconds: 10,
    country_code: 'IND',
    last_connected_at: '2026-12-15T20:00:00Z',
    last_heartbeat_at: '2026-12-15T20:10:00Z',
    last_detection_at: '2026-12-15T20:09:42Z',
    last_detected_species: 'Dhole',
    total_detections_count: 14,
    active_tracks_count: 1,
    frames_processed: 4180,
    frames_dropped: 3,
    reconnect_attempts: 0,
    preview_url: '/api/v1/cctv/cameras/cctv-cam-01/preview.jpg',
    stream_url: '/api/v1/cctv/cameras/cctv-cam-01/stream',
    created_at: '2026-11-20T08:00:00Z',
    updated_at: '2026-12-15T20:10:00Z',
  },
];

const PREVIEW_CCTV_EVENTS = [
  {
    id: 'cctv-ev-01',
    cctv_camera_id: 'cctv-cam-01',
    camera_code: 'CAM-BNP-01',
    camera_name: 'Mangala Corridor Gate 1',
    track_id: 4,
    category: 'animal',
    species_label: 'Dhole',
    common_name: 'Dhole',
    scientific_name: 'Cuon alpinus',
    detector_confidence: 0.93,
    species_confidence: 0.86,
    classification_confidence: 0.86,
    taxonomic_rank: 'species',
    classification_status: 'species_confirmed',
    taxonomy_id: 'spn:cuon_alpinus',
    taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Cuon', species: 'Cuon alpinus' },
    needs_review: false,
    bbox: { xmin: 0.3, ymin: 0.4, width: 0.25, height: 0.3 },
    detected_at: '2026-12-15T20:09:42Z',
    latitude: 11.664,
    longitude: 76.628,
    location_name: 'Mangala Fringe',
    forest_range: 'Bandipur Range',
    snapshot_url: '/api/v1/cctv/events/cctv-ev-01/snapshot',
    generated_sighting_id: 's-dhole-01',
    generated_alert_ids: [],
    alert_triggered: false,
    animal_identity_id: 'anim-dhl-001',
    animal_code: 'DHL-001',
    reid_decision: 'matched',
    reid_similarity_score: 0.81,
    created_at: '2026-12-15T20:09:42Z',
  },
  {
    id: 'cctv-ev-02',
    cctv_camera_id: 'cctv-cam-01',
    camera_code: 'CAM-BNP-01',
    camera_name: 'Mangala Corridor Gate 1',
    track_id: 5,
    category: 'animal',
    species_label: 'Canis',
    common_name: 'Canis (genus)',
    scientific_name: 'Canis',
    detector_confidence: 0.84,
    species_confidence: 0.0,
    classification_confidence: null,
    taxonomic_rank: 'genus',
    classification_status: 'genus_uncertain',
    taxonomy_id: 'spn:genus:canis',
    taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Canis' },
    original_prediction: 'Golden Jackal',
    uncertainty_reason: 'IR frame motion blur blocked confident distinction between Canis aureus and Canis lupus.',
    needs_review: true,
    bbox: { xmin: 0.55, ymin: 0.45, width: 0.2, height: 0.26 },
    detected_at: '2026-12-15T19:41:10Z',
    latitude: 11.664,
    longitude: 76.628,
    location_name: 'Mangala Fringe',
    forest_range: 'Bandipur Range',
    snapshot_url: '/api/v1/cctv/events/cctv-ev-02/snapshot',
    generated_alert_ids: [],
    alert_triggered: false,
    created_at: '2026-12-15T19:41:10Z',
  },
];

const PREVIEW_ANIMALS = [
  {
    id: 'anim-wolf-001',
    animal_code: 'WLF-001',
    species: 'Gray Wolf',
    scientific_name: 'Canis lupus',
    species_family: 'canis_lupus',
    taxonomic_rank: 'species',
    taxonomy_id: 'spn:canis_lupus',
    taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Canis', species: 'Canis lupus' },
    species_prefix: 'WLF',
    status: 'active',
    verification_status: 'confirmed',
    primary_crop_url: '/api/v1/detections/det-wolf-canid-001/crops/1',
    first_seen_at: '2026-12-02T05:15:00Z',
    last_seen_at: '2026-12-15T18:20:00Z',
    total_sightings: 4,
    reference_image_count: 3,
    detection_sources: ['image', 'cctv'],
    source_counts: { image: 2, cctv: 2 },
    total_detection_events: 4,
    last_location: 'Mangala Corridor Trap 04',
    can_delete: false,
    created_at: '2026-12-02T05:15:00Z',
    updated_at: '2026-12-15T18:20:00Z',
  },
  {
    id: 'anim-snl-001',
    animal_code: 'SNL-001',
    species: 'Snow Leopard',
    scientific_name: 'Panthera uncia',
    species_family: 'panthera_uncia',
    taxonomic_rank: 'species',
    taxonomy_id: 'spn:panthera_uncia',
    taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Felidae', genus: 'Panthera', species: 'Panthera uncia' },
    species_prefix: 'SNL',
    status: 'active',
    verification_status: 'confirmed',
    primary_crop_url: '/api/v1/detections/videos/vid-snow-leopard-001/thumbnail',
    first_seen_at: '2026-12-10T06:40:00Z',
    last_seen_at: '2026-12-15T14:00:00Z',
    total_sightings: 2,
    reference_image_count: 2,
    detection_sources: ['video'],
    source_counts: { video: 2 },
    total_detection_events: 2,
    last_location: 'Kibber Alpine Ridge',
    can_delete: false,
    created_at: '2026-12-10T06:40:00Z',
    updated_at: '2026-12-15T14:00:00Z',
  },
  {
    id: 'anim-ele-001',
    animal_code: 'ELE-001',
    species: 'Asian Elephant',
    scientific_name: 'Elephas maximus',
    species_family: 'elephas_maximus',
    taxonomic_rank: 'species',
    taxonomy_id: 'spn:elephas_maximus',
    taxonomic_hierarchy: { class: 'Mammalia', order: 'Proboscidea', family: 'Elephantidae', genus: 'Elephas', species: 'Elephas maximus' },
    species_prefix: 'ELE',
    status: 'active',
    verification_status: 'confirmed',
    primary_crop_url: '/api/v1/detections/det-wolf-canid-001/image',
    first_seen_at: '2026-11-28T21:10:00Z',
    last_seen_at: '2026-12-14T22:30:00Z',
    total_sightings: 6,
    reference_image_count: 5,
    detection_sources: ['image', 'video', 'cctv'],
    source_counts: { image: 2, video: 2, cctv: 2 },
    total_detection_events: 6,
    last_location: 'Hediyala Salt Lick',
    can_delete: false,
    created_at: '2026-11-28T21:10:00Z',
    updated_at: '2026-12-14T22:30:00Z',
  },
  {
    id: 'anim-dhl-001',
    animal_code: 'DHL-001',
    species: 'Dhole',
    scientific_name: 'Cuon alpinus',
    species_family: 'cuon_alpinus',
    taxonomic_rank: 'species',
    taxonomy_id: 'spn:cuon_alpinus',
    taxonomic_hierarchy: { class: 'Mammalia', order: 'Carnivora', family: 'Canidae', genus: 'Cuon', species: 'Cuon alpinus' },
    species_prefix: 'DHL',
    status: 'active',
    verification_status: 'provisional',
    primary_crop_url: '/api/v1/cctv/events/cctv-ev-01/snapshot',
    first_seen_at: '2026-12-14T16:20:00Z',
    last_seen_at: '2026-12-15T20:09:42Z',
    total_sightings: 2,
    reference_image_count: 1,
    detection_sources: ['cctv'],
    source_counts: { cctv: 2 },
    total_detection_events: 2,
    last_location: 'Mangala Fringe',
    can_delete: false,
    created_at: '2026-12-14T16:20:00Z',
    updated_at: '2026-12-15T20:09:42Z',
  },
];

export function createWildlifePreviewRouter(): Router {
  const router = express.Router();

  router.get('/detections', (req: Request, res: Response) => {
    const statusFilter = String(req.query.processing_status || '').trim();
    const search = String(req.query.search || '').trim().toLowerCase();
    const filtered = PREVIEW_DETECTIONS.filter((item) => {
      if (statusFilter && statusFilter !== 'All' && item.processing_status !== statusFilter) {
        return false;
      }
      if (
        search &&
        !item.source_filename.toLowerCase().includes(search) &&
        !(item.primary_species || '').toLowerCase().includes(search)
      ) {
        return false;
      }
      return true;
    });
    res.json({
      items: filtered,
      total: filtered.length,
      page: 1,
      page_size: 25,
      total_pages: 1,
      eligible_clear_count: 0,
    });
  });

  router.get('/detections/videos', (_req: Request, res: Response) => {
    res.json({
      items: [PREVIEW_VIDEO_JOB],
      total: 1,
      page: 1,
      page_size: 10,
      total_pages: 1,
    });
  });

  router.get('/detections/videos/:jobId', (req: Request, res: Response) => {
    if (req.params.jobId !== PREVIEW_VIDEO_JOB.id) {
      return res.status(404).json({ detail: 'Video job not found' });
    }
    return res.json(PREVIEW_VIDEO_JOB);
  });

  router.get('/detections/videos/:jobId/events', (req: Request, res: Response) => {
    const sp = String(req.query.species || '').trim();
    const track = String(req.query.track_id || '').trim();
    const filtered = PREVIEW_VIDEO_JOB.events.filter((ev) => {
      if (sp && sp !== 'All' && ev.species_label !== sp) return false;
      if (track && track !== 'All' && String(ev.track_id) !== track) return false;
      return true;
    });
    res.json({
      job_id: PREVIEW_VIDEO_JOB.id,
      items: filtered,
      total: filtered.length,
      page: 1,
      page_size: 25,
      total_pages: 1,
    });
  });

  router.get('/detections/videos/:jobId/thumbnail', (_req: Request, res: Response) => {
    res.type('image/svg+xml').send(renderPreviewSvg('Snow Leopard (Panthera uncia)', 'Video Keyframe · Track #1 · 91% Classifier', '#10b981', 'Snow Leopard 91%'));
  });

  router.get('/detections/:detectionId', (req: Request, res: Response) => {
    const found = PREVIEW_DETECTIONS.find((d) => d.id === req.params.detectionId);
    if (!found) return res.status(404).json({ detail: 'Detection not found' });
    return res.json(found);
  });

  router.get('/detections/:detectionId/image', (req: Request, res: Response) => {
    const found = PREVIEW_DETECTIONS.find((d) => d.id === req.params.detectionId);
    const title = found?.primary_species || 'Wildlife Trap Image';
    const sub = found ? `${found.source_filename} · ${found.location_name || 'Reserve Trap'}` : 'Trap Frame';
    res.type('image/svg+xml').send(renderPreviewSvg(title, sub, '#10b981', title));
  });

  router.get('/detections/:detectionId/crops/:idx', (req: Request, res: Response) => {
    const title = `Crop #${req.params.idx}`;
    res.type('image/svg+xml').send(renderPreviewSvg(title, 'MegaDetector Normalized Animal Crop', '#38bdf8'));
  });

  router.get('/cctv/cameras', (_req: Request, res: Response) => {
    res.json({
      items: PREVIEW_CCTV_CAMERAS,
      total: PREVIEW_CCTV_CAMERAS.length,
      active_workers: 1,
      max_active_cameras: 4,
      worker_mode: 'preview',
    });
  });

  router.get('/cctv/cameras/:id/preview.jpg', (_req: Request, res: Response) => {
    res.type('image/svg+xml').send(renderPreviewSvg('CAM-BNP-01 Live Feed', 'Mangala Corridor Gate 1 · Online', '#10b981', 'Dhole (Cuon alpinus)'));
  });

  router.get('/cctv/events', (req: Request, res: Response) => {
    const cam = String(req.query.camera_id || '').trim();
    const sp = String(req.query.species || '').trim().toLowerCase();
    const filtered = PREVIEW_CCTV_EVENTS.filter((ev) => {
      if (cam && ev.cctv_camera_id !== cam) return false;
      if (sp && !ev.species_label.toLowerCase().includes(sp) && !(ev.scientific_name || '').toLowerCase().includes(sp)) {
        return false;
      }
      return true;
    });
    res.json({
      items: filtered,
      total: filtered.length,
      page: 1,
      page_size: 25,
      total_pages: 1,
    });
  });

  router.get('/cctv/events/:id/snapshot', (req: Request, res: Response) => {
    const ev = PREVIEW_CCTV_EVENTS.find((e) => e.id === req.params.id);
    const label = ev ? `${ev.species_label} (${ev.scientific_name || ''})` : 'CCTV Snapshot';
    res.type('image/svg+xml').send(renderPreviewSvg(label, 'CCTV Frame Snapshot', '#f59e0b', ev?.species_label));
  });

  router.get('/cctv/workers/health', (_req: Request, res: Response) => {
    res.json({
      worker_mode: 'preview',
      active_workers: 1,
      max_active_cameras: 4,
      workers: [],
    });
  });

  router.get('/cameras', (_req: Request, res: Response) => {
    res.json({ items: [], total: 0 });
  });

  router.get('/animal-intelligence/taxonomy/taxa', (_req: Request, res: Response) => {
    res.json({
      items: REFERENCE_TAXA,
      total: REFERENCE_TAXA.length,
    });
  });

  router.get('/animal-intelligence/animals', (req: Request, res: Response) => {
    const species = String(req.query.species || '').trim().toLowerCase();
    const search = String(req.query.search || '').trim().toLowerCase();
    const filtered = PREVIEW_ANIMALS.filter((a) => {
      if (species && species !== 'all' && a.species.toLowerCase() !== species && !(a.scientific_name || '').toLowerCase().includes(species)) {
        return false;
      }
      if (
        search &&
        !a.animal_code.toLowerCase().includes(search) &&
        !a.species.toLowerCase().includes(search) &&
        !(a.scientific_name || '').toLowerCase().includes(search)
      ) {
        return false;
      }
      return true;
    });
    res.json({
      items: filtered,
      total: filtered.length,
      page: 1,
      page_size: 50,
      total_pages: 1,
    });
  });

  router.get('/animal-intelligence/animals/:id', (req: Request, res: Response) => {
    const a = PREVIEW_ANIMALS.find((x) => x.id === req.params.id);
    if (!a) return res.status(404).json({ detail: 'Animal identity not found' });
    return res.json({
      ...a,
      images: [],
      matches: [],
      review_logs: [],
      detection_history: [
        {
          id: `hist-${a.id}-1`,
          source_type: a.detection_sources[0] || 'image',
          observed_at: a.last_seen_at,
          species: a.species,
          confidence: 0.89,
          location_name: a.last_location,
          crop_image_url: a.primary_crop_url,
          source_media_url: a.primary_crop_url,
        },
      ],
      merged_from_codes: [],
    });
  });

  router.get('/animal-intelligence/animals/:id/movement', (req: Request, res: Response) => {
    const a = PREVIEW_ANIMALS.find((x) => x.id === req.params.id);
    if (!a) return res.status(404).json({ detail: 'Animal identity not found' });
    const obs = [
      {
        observation_id: `obs-${a.id}-1`,
        animal_id: a.id,
        animal_code: a.animal_code,
        species: a.species,
        source_type: a.detection_sources[0] || 'image',
        confidence_category: a.verification_status === 'confirmed' ? 'confirmed' : 'provisional',
        review_status: a.verification_status,
        observed_at: a.first_seen_at,
        latitude: 11.658,
        longitude: 76.615,
        has_valid_coordinates: true,
        location_name: 'Hediyala Boundary Trap 02',
        confidence_score: 0.89,
        similarity_score: 0.85,
        reid_decision: 'matched',
        crop_image_url: a.primary_crop_url,
        source_media_url: a.primary_crop_url,
      },
      {
        observation_id: `obs-${a.id}-2`,
        animal_id: a.id,
        animal_code: a.animal_code,
        species: a.species,
        source_type: a.detection_sources[a.detection_sources.length - 1] || 'cctv',
        confidence_category: a.verification_status === 'confirmed' ? 'confirmed' : 'provisional',
        review_status: a.verification_status,
        observed_at: a.last_seen_at,
        latitude: 11.664,
        longitude: 76.628,
        has_valid_coordinates: true,
        location_name: a.last_location,
        confidence_score: 0.91,
        similarity_score: 0.88,
        reid_decision: 'matched',
        crop_image_url: a.primary_crop_url,
        source_media_url: a.primary_crop_url,
      },
    ];
    const isConfirmed = a.verification_status === 'confirmed';
    res.json({
      animal_id: a.id,
      animal_code: a.animal_code,
      species: a.species,
      scientific_name: a.scientific_name,
      verification_status: a.verification_status,
      status: a.status,
      profile_image_url: a.primary_crop_url,
      first_seen_at: a.first_seen_at,
      last_seen_at: a.last_seen_at,
      confirmed_observations_count: isConfirmed ? obs.length : 0,
      confirmed_mapped_count: isConfirmed ? obs.length : 0,
      provisional_observations_count: isConfirmed ? 0 : obs.length,
      provisional_mapped_count: isConfirmed ? 0 : obs.length,
      rejected_or_uncertain_excluded_count: 0,
      invalid_coordinates_excluded_count: 0,
      deduplicated_events_count: 0,
      source_counts: a.source_counts,
      sources: a.detection_sources,
      route_label: 'Inferred displacement between observations (not verified GPS tracking)',
      insufficient_observations: false,
      total_inferred_displacement_km: 1.56,
      last_confirmed_observation: isConfirmed ? obs[1] : null,
      last_provisional_observation: isConfirmed ? null : obs[1],
      confirmed_points: isConfirmed ? obs : [],
      provisional_points: isConfirmed ? [] : obs,
      trajectory_segments: [
        {
          from_observation_id: obs[0].observation_id,
          to_observation_id: obs[1].observation_id,
          from_observed_at: obs[0].observed_at,
          to_observed_at: obs[1].observed_at,
          from_lat: obs[0].latitude,
          from_lng: obs[0].longitude,
          to_lat: obs[1].latitude,
          to_lng: obs[1].longitude,
          distance_km: 1.56,
          elapsed_hours: 24.0,
          apparent_displacement_kmh: 0.065,
          label: 'Inferred Corridor Displacement',
          flags: [],
        },
      ],
      flagged_anomalies: [],
      movement_state_estimate: {
        evaluated: false,
        advisory_only: true,
        affects_identity_verification: false,
        min_transitions_required: 5,
        valid_transitions_available: 1,
        dominant_state: null,
        states: [],
        note: 'At least 5 transitions are required for HMM behavioral state estimation.',
      },
      spatial_extent: {
        min_lat: 11.658,
        max_lat: 11.664,
        min_lng: 76.615,
        max_lng: 76.628,
        center_lat: 11.661,
        center_lng: 76.6215,
      },
      timeline: {
        items: obs,
        total: obs.length,
        page: 1,
        page_size: 50,
        total_pages: 1,
      },
    });
  });

  router.get('/animal-intelligence/movement/observations', (_req: Request, res: Response) => {
    const items = PREVIEW_ANIMALS.map((a, idx) => ({
      observation_id: `mov-obs-${a.id}`,
      animal_id: a.id,
      animal_code: a.animal_code,
      species: a.species,
      source_type: a.detection_sources[0] || 'image',
      confidence_category: a.verification_status === 'confirmed' ? 'confirmed' : 'provisional',
      review_status: a.verification_status,
      observed_at: a.last_seen_at,
      latitude: 11.664 + idx * 0.008,
      longitude: 76.628 - idx * 0.006,
      has_valid_coordinates: true,
      location_name: a.last_location,
      confidence_score: 0.89,
      similarity_score: 0.85,
      reid_decision: 'matched',
      crop_image_url: a.primary_crop_url,
      source_media_url: a.primary_crop_url,
    }));
    res.json({
      items,
      total: items.length,
      confirmed_total: items.filter((i) => i.confidence_category === 'confirmed').length,
      provisional_total: items.filter((i) => i.confidence_category === 'provisional').length,
      deduplicated_count: 0,
      page: 1,
      page_size: 25,
      total_pages: 1,
    });
  });

  router.get('/animal-intelligence/matches', (_req: Request, res: Response) => {
    res.json({ items: [], total: 0, page: 1, page_size: 50, total_pages: 1 });
  });

  router.get('/animal-intelligence/alert-rules', (_req: Request, res: Response) => {
    res.json({ items: [], total: 0, page: 1, page_size: 100, total_pages: 1 });
  });

  router.get('/animal-intelligence/deliveries', (_req: Request, res: Response) => {
    res.json({ items: [], total: 0, page: 1, page_size: 100, total_pages: 1 });
  });

  router.get('/ingest/frames', (_req: Request, res: Response) => {
    res.json({ items: [], total: 0, page: 1, page_size: 25, total_pages: 1 });
  });

  router.get('/ingest/frames/:frameId/image', (req: Request, res: Response) => {
    res.type('image/svg+xml').send(renderPreviewSvg(`Thermal Frame ${req.params.frameId}`, 'Thermal Ingestion Preview', '#f97316'));
  });

  router.get('/iot/events', (_req: Request, res: Response) => {
    res.json({ items: [], total: 0, page: 1, page_size: 100, total_pages: 1 });
  });

  router.post('/cameras', (req: Request, res: Response) => {
    const b = req.body || {};
    const id = `therm-cam-${Date.now()}`;
    const now = new Date().toISOString();
    res.status(201).json({
      camera: {
        id,
        camera_code: b.camera_code || `THM-${Math.floor(100 + Math.random() * 900)}`,
        name: b.name || 'Thermal Node',
        forest_range: b.forest_range || 'Hediyala Range',
        district: b.district || 'Bandipur Division',
        latitude: Number(b.latitude || 11.664),
        longitude: Number(b.longitude || 76.628),
        status: 'active',
        stream_protocol: b.stream_protocol || 'rtsp',
        created_at: now,
        updated_at: now,
      },
      api_key: `cam_preview_${Date.now()}`,
    });
  });

  router.patch('/cameras/:id', (req: Request, res: Response) => {
    res.json({ id: req.params.id, status: req.body?.status || 'active', updated_at: new Date().toISOString() });
  });

  router.delete('/cameras/:id', (req: Request, res: Response) => {
    res.json({ status: 'deleted', id: req.params.id, preserved_frames: 0 });
  });

  router.post('/cctv/cameras/test-connection', (_req: Request, res: Response) => {
    res.json({
      reachable: false,
      latency_ms: 0,
      message: 'Live RTSP probing is unavailable in standalone Node.js preview mode.',
    });
  });

  router.post('/cctv/cameras', (req: Request, res: Response) => {
    const b = req.body || {};
    const now = new Date().toISOString();
    const cam = {
      ...PREVIEW_CCTV_CAMERAS[0],
      id: `cctv-cam-${Date.now()}`,
      camera_code: b.camera_code || `CAM-${Date.now().toString().slice(-4)}`,
      name: b.name || 'New CCTV Camera',
      location_name: b.location_name || 'Reserve Boundary',
      forest_range: b.forest_range || 'Bandipur Range',
      district: b.district || 'Bandipur Division',
      latitude: Number(b.latitude || 11.664),
      longitude: Number(b.longitude || 76.628),
      enabled: b.enabled !== false,
      created_at: now,
      updated_at: now,
    };
    PREVIEW_CCTV_CAMERAS.unshift(cam);
    res.status(201).json(cam);
  });

  router.patch('/cctv/cameras/:id', (req: Request, res: Response) => {
    const cam = PREVIEW_CCTV_CAMERAS.find((c) => c.id === req.params.id);
    if (!cam) return res.status(404).json({ detail: 'CCTV camera not found' });
    Object.assign(cam, req.body || {}, { updated_at: new Date().toISOString() });
    res.json(cam);
  });

  router.delete('/cctv/cameras/:id', (req: Request, res: Response) => {
    const idx = PREVIEW_CCTV_CAMERAS.findIndex((c) => c.id === req.params.id);
    if (idx === -1) return res.status(404).json({ detail: 'CCTV camera not found' });
    const [removed] = PREVIEW_CCTV_CAMERAS.splice(idx, 1);
    res.json({ status: 'deleted', id: removed.id, camera_code: removed.camera_code });
  });

  router.post('/cctv/cameras/:id/start', (req: Request, res: Response) => {
    const cam = PREVIEW_CCTV_CAMERAS.find((c) => c.id === req.params.id);
    if (!cam) return res.status(404).json({ detail: 'CCTV camera not found' });
    cam.monitoring_desired = true;
    cam.worker_status = 'running';
    cam.connection_status = 'online';
    cam.updated_at = new Date().toISOString();
    res.json(cam);
  });

  router.post('/cctv/cameras/:id/stop', (req: Request, res: Response) => {
    const cam = PREVIEW_CCTV_CAMERAS.find((c) => c.id === req.params.id);
    if (!cam) return res.status(404).json({ detail: 'CCTV camera not found' });
    cam.monitoring_desired = false;
    cam.worker_status = 'stopped';
    cam.connection_status = 'offline';
    cam.updated_at = new Date().toISOString();
    res.json(cam);
  });

  router.get('/cctv/cameras/:id/stream', (_req: Request, res: Response) => {
    res.type('image/svg+xml').send(renderPreviewSvg('CAM-BNP-01 Live Stream', 'Preview Stream Frame', '#10b981', 'Dhole (Cuon alpinus)'));
  });

  router.post('/iot/events/dev-test', (req: Request, res: Response) => {
    const b = req.body || {};
    const now = new Date().toISOString();
    res.status(201).json({
      id: `iot-ev-${Date.now()}`,
      device_id: b.device_id || 'LORAWAN-NODE-01',
      event_type: b.event_type || 'fence_breach',
      severity: b.severity || 'High',
      latitude: Number(b.latitude || 11.664),
      longitude: Number(b.longitude || 76.628),
      acknowledged: false,
      status: 'received',
      created_at: now,
    });
  });

  router.post('/detections/upload', (_req: Request, res: Response) => {
    res.status(503).json({
      detail: 'On-device PyTorch MegaDetector/SpeciesNet inference requires the Python FastAPI ML sidecar.',
    });
  });

  router.post('/detections/videos/upload', (_req: Request, res: Response) => {
    res.status(503).json({
      detail: 'Video frame extraction & MegaDetector tracking requires the Python FastAPI ML sidecar.',
    });
  });

  router.post('/ingest/dev-sample', (_req: Request, res: Response) => {
    res.status(503).json({
      detail: 'Thermal video frame extraction requires the Python FastAPI ML sidecar.',
    });
  });

  router.post('/ingest/rtsp/test-pull', (_req: Request, res: Response) => {
    res.status(503).json({
      detail: 'RTSP thermal frame pull requires the Python FastAPI ML sidecar.',
    });
  });

  return router;
}
