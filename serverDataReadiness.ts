import crypto from 'node:crypto';
import express, { Request, Response } from 'express';
import zlib from 'node:zlib';

import {
  detectSuspiciousLocationJumps,
  evaluateDataReadiness,
  hasCsvFormulaInjection,
  neutralizeCsvFormula,
  validateGpsCoordinates,
} from './src/utils/dataReadinessHelpers';

export interface PreviewStoreRef {
  incidents: Array<Record<string, any>>;
  sightings: Array<Record<string, any>>;
  alerts: Array<Record<string, any>>;
  villages: Array<Record<string, any>>;
  riskZones: Array<Record<string, any>>;
}

interface ImportRowRecord {
  id: string;
  batch_id: string;
  row_number: number;
  row_status: 'valid' | 'warning' | 'invalid' | 'duplicate' | 'imported' | 'rolled_back';
  gps_valid: boolean;
  gps_flags: string[];
  errors: string[];
  warnings: string[];
  raw_payload: Record<string, unknown>;
  normalized_payload: Record<string, any> | null;
  content_fingerprint: string | null;
  duplicate_of_record_id: string | null;
  created_record_id: string | null;
}

interface ImportBatchRecord {
  id: string;
  batch_code: string;
  dataset_type: 'incidents' | 'sightings';
  original_source: string;
  original_filename: string;
  file_format: 'csv' | 'xlsx' | 'manual_bulk';
  file_size_bytes: number;
  file_sha256: string;
  status: 'preview' | 'committed' | 'rolled_back' | 'failed';
  total_rows: number;
  valid_rows: number;
  warning_rows: number;
  invalid_rows: number;
  duplicate_rows: number;
  imported_rows: number;
  invalid_gps_rows: number;
  validation_summary: Record<string, unknown>;
  submitted_by: string;
  committed_at: string | null;
  committed_by: string | null;
  rolled_back_at: string | null;
  rolled_back_by: string | null;
  rollback_reason: string | null;
  notes: string | null;
  is_demo: boolean;
  created_at: string;
  updated_at: string;
}

interface AuditLogRecord {
  id: string;
  record_type: string;
  record_id: string;
  record_code: string | null;
  action: string;
  previous_status: string | null;
  new_status: string | null;
  actor_name: string;
  actor_role: string | null;
  reason: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

const VALID_SPECIES: Record<string, string> = {
  elephant: 'Asian Elephant',
  'asian elephant': 'Asian Elephant',
  tiger: 'Bengal Tiger',
  'bengal tiger': 'Bengal Tiger',
  leopard: 'Indian Leopard',
  'indian leopard': 'Indian Leopard',
  'sloth bear': 'Sloth Bear',
  bear: 'Sloth Bear',
  'wild boar': 'Wild Boar',
  boar: 'Wild Boar',
  gaur: 'Gaur',
};

const VALID_INCIDENT_TYPES: Record<string, string> = {
  'crop depredation': 'Crop Depredation',
  'crop raiding': 'Crop Depredation',
  'crop damage': 'Crop Depredation',
  'human injury / attack': 'Human Injury / Attack',
  'human injury': 'Human Injury / Attack',
  'human attack': 'Human Injury / Attack',
  'livestock predation': 'Livestock Predation',
  'livestock loss': 'Livestock Predation',
  'property / house damage': 'Property / House Damage',
  'property damage': 'Property / House Damage',
  'village incursion': 'Village Incursion',
  'infrastructure breach': 'Infrastructure Breach',
};

const VALID_SEVERITIES: Record<string, string> = {
  low: 'Low',
  moderate: 'Moderate',
  medium: 'Moderate',
  high: 'High',
  critical: 'Critical',
};

const INCIDENT_CSV_TEMPLATE =
  'incident_code,date_time,species,incident_type,severity,latitude,longitude,village,district,' +
  'forest_range,human_injury,human_injuries_count,livestock_loss_count,' +
  'crop_damage_estimated_acres,crop_type,reported_by,original_source,description\n' +
  'UPFD-INC-2026-0001,2026-04-10T06:30:00Z,Asian Elephant,Crop Depredation,High,28.4744,80.6811,' +
  'Belrayan Fringe,Dudhwa Division,Belrayan Range,None,0,0,2.5,Sugarcane,' +
  'Forest Beat Guard,UP Forest Dept Field Register,' +
  'Elephant herd entered sugarcane plots near boundary pillar 14 before dawn.\n';

const SIGHTING_CSV_TEMPLATE =
  'sighting_code,timestamp,species,latitude,longitude,location_name,district,forest_range,' +
  'observation_source,observer_name,observer_role,herd_size,movement_direction,behavior,' +
  'juveniles_present,original_source,observation_details\n' +
  'UPFD-SGT-2026-0001,2026-04-10T05:45:00Z,Bengal Tiger,28.5120,80.6650,Dudhwa Corridor North,' +
  'Dudhwa Division,Dudhwa Range,camera_trap,Range Officer R. Verma,Range Forest Officer,1,' +
  'South-East,Moving towards village,false,UP Forest Dept Camera Trap Log,' +
  'Adult tiger photographed along fireline trail moving southeast toward river corridor.\n';

const METHODOLOGY =
  'Composite Data Quality Score (0–100) weighted across Verification Completeness (35%), ' +
  'GPS Coordinate Integrity (30%), Verified Dataset Volume (20%), and Source & Ecological Coverage (15%). ' +
  'Synthetic/demo records are strictly excluded from all production counts and scores.';

const ISOLATION_POLICY =
  'Synthetic/demo records (is_demo=true) are quarantined for sandbox testing only. They never enter ' +
  'Data Readiness metrics, production conflict forecasts, or real alert notifications.';

function parseCsvRows(text: string): Array<Record<string, string>> {
  const cleaned = text.replace(/^\uFEFF/, '');
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let inQuotes = false;

  for (let i = 0; i < cleaned.length; i += 1) {
    const ch = cleaned[i];
    if (inQuotes) {
      if (ch === '"' && cleaned[i + 1] === '"') {
        cell += '"';
        i += 1;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ',') {
      row.push(cell);
      cell = '';
    } else if (ch === '\r' && cleaned[i + 1] === '\n') {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = '';
      i += 1;
    } else if (ch === '\n' || ch === '\r') {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = '';
    } else {
      cell += ch;
    }
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }

  const nonEmpty = rows.filter((r) => r.some((c) => c.trim() !== ''));
  if (nonEmpty.length < 2) return [];
  const headers = nonEmpty[0].map((h) => h.trim());
  return nonEmpty.slice(1).map((values) => {
    const obj: Record<string, string> = {};
    headers.forEach((h, idx) => {
      if (h) obj[h] = (values[idx] ?? '').trim();
    });
    return obj;
  });
}

function parseMultipartFormData(
  bodyBuffer: Buffer,
  contentType: string
): { fields: Record<string, string>; file?: { filename: string; content: Buffer } } {
  const match = /boundary=(?:"([^"]+)"|([^;\s]+))/i.exec(contentType);
  if (!match) {
    return { fields: {} };
  }
  const boundary = `--${match[1] || match[2]}`;
  const boundaryBuf = Buffer.from(boundary);
  const fields: Record<string, string> = {};
  let file: { filename: string; content: Buffer } | undefined;

  let start = bodyBuffer.indexOf(boundaryBuf);
  while (start !== -1) {
    start += boundaryBuf.length;
    if (bodyBuffer[start] === 45 && bodyBuffer[start + 1] === 45) break; // -- closing
    if (bodyBuffer[start] === 13 && bodyBuffer[start + 1] === 10) start += 2;

    const next = bodyBuffer.indexOf(boundaryBuf, start);
    if (next === -1) break;

    let part = bodyBuffer.subarray(start, next);
    if (part.length >= 2 && part[part.length - 2] === 13 && part[part.length - 1] === 10) {
      part = part.subarray(0, part.length - 2);
    }

    const headerEnd = part.indexOf(Buffer.from('\r\n\r\n'));
    if (headerEnd === -1) {
      start = next;
      continue;
    }

    const headerText = part.subarray(0, headerEnd).toString('utf8');
    const content = part.subarray(headerEnd + 4);
    const nameMatch = /name="([^"]+)"/i.exec(headerText);
    const filenameMatch = /filename="([^"]*)"/i.exec(headerText);

    if (nameMatch) {
      if (filenameMatch) {
        file = {
          filename: filenameMatch[1] || 'upload.csv',
          content,
        };
      } else {
        fields[nameMatch[1]] = content.toString('utf8').trim();
      }
    }
    start = next;
  }

  return { fields, file };
}

function parseSimpleXlsx(rawBytes: Buffer): Array<Record<string, string>> {
  // Minimal ZIP local-file-header reader for OOXML .xlsx sheets (with XML entity guard)
  const files = new Map<string, string>();
  let offset = 0;
  let totalUncompressed = 0;
  const MAX_UNCOMPRESSED = 25 * 1024 * 1024;

  while (offset + 30 <= rawBytes.length) {
    if (rawBytes.readUInt32LE(offset) !== 0x04034b50) break;
    const method = rawBytes.readUInt16LE(offset + 8);
    const compSize = rawBytes.readUInt32LE(offset + 18);
    const nameLen = rawBytes.readUInt16LE(offset + 26);
    const extraLen = rawBytes.readUInt16LE(offset + 28);
    const nameStart = offset + 30;
    const dataStart = nameStart + nameLen + extraLen;
    const filename = rawBytes.subarray(nameStart, nameStart + nameLen).toString('utf8');
    const compressed = rawBytes.subarray(dataStart, dataStart + compSize);

    let data: Buffer;
    if (method === 0) {
      data = compressed;
    } else if (method === 8) {
      data = zlib.inflateRawSync(compressed);
    } else {
      offset = dataStart + compSize;
      continue;
    }

    totalUncompressed += data.length;
    if (totalUncompressed > MAX_UNCOMPRESSED) {
      throw new Error('Excel workbook exceeds maximum safe uncompressed size (25 MB).');
    }

    if (filename.endsWith('.xml')) {
      const xml = data.toString('utf8');
      if (/<!DOCTYPE|<!ENTITY/i.test(xml)) {
        throw new Error('Rejected unsafe XML declaration in Excel workbook.');
      }
      files.set(filename, xml);
    }
    offset = dataStart + compSize;
  }

  const sharedStringsXml = files.get('xl/sharedStrings.xml') || '';
  const sharedStrings: string[] = [];
  const siMatches = sharedStringsXml.matchAll(/<si[^>]*>([\s\S]*?)<\/si>/gi);
  for (const m of siMatches) {
    const tParts = Array.from(m[1].matchAll(/<t[^>]*>([\s\S]*?)<\/t>/gi)).map((x) =>
      x[1].replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"')
    );
    sharedStrings.push(tParts.join(''));
  }

  const sheetXml = files.get('xl/worksheets/sheet1.xml') || '';
  if (!sheetXml) {
    throw new Error('Excel workbook does not contain xl/worksheets/sheet1.xml.');
  }

  const colIndex = (ref: string): number => {
    const letters = ref.replace(/[^A-Z]/gi, '').toUpperCase();
    let idx = 0;
    for (let i = 0; i < letters.length; i += 1) {
      idx = idx * 26 + (letters.charCodeAt(i) - 64);
    }
    return Math.max(0, idx - 1);
  };

  const matrix: string[][] = [];
  for (const rowMatch of sheetXml.matchAll(/<row[^>]*>([\s\S]*?)<\/row>/gi)) {
    const rowArr: string[] = [];
    for (const cMatch of rowMatch[1].matchAll(/<c([^>]*)>([\s\S]*?)<\/c>/gi)) {
      const attrs = cMatch[1];
      const inner = cMatch[2];
      const refM = /r="([A-Z]+\d+)"/i.exec(attrs);
      const typeM = /t="([^"]+)"/i.exec(attrs);
      const cellType = typeM ? typeM[1] : '';
      let val = '';
      if (cellType === 'inlineStr') {
        val = Array.from(inner.matchAll(/<t[^>]*>([\s\S]*?)<\/t>/gi))
          .map((x) => x[1])
          .join('');
      } else {
        const vMatch = /<v[^>]*>([\s\S]*?)<\/v>/i.exec(inner);
        if (vMatch) {
          val = cellType === 's' ? sharedStrings[Number(vMatch[1])] ?? '' : vMatch[1];
        }
      }
      const idx = refM ? colIndex(refM[1]) : rowArr.length;
      rowArr[idx] = val.trim();
    }
    if (rowArr.some((v) => v && v.trim() !== '')) {
      matrix.push(rowArr);
    }
  }

  if (matrix.length < 2) return [];
  const headers = matrix[0].map((h) => (h || '').trim());
  return matrix.slice(1).map((vals) => {
    const obj: Record<string, string> = {};
    headers.forEach((h, i) => {
      if (h) obj[h] = (vals[i] ?? '').trim();
    });
    return obj;
  });
}

function normalizeHeader(h: string): string {
  return h
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

function getField(norm: Record<string, unknown>, keys: string[]): string {
  for (const k of keys) {
    const v = norm[k];
    if (v !== undefined && v !== null && String(v).trim() !== '') {
      return String(v).trim();
    }
  }
  return '';
}

function computeFingerprint(
  datasetType: string,
  species: string,
  isoTime: string,
  lat: number,
  lng: number,
  locationKey: string
): string {
  const tsMinute = isoTime.slice(0, 16);
  return crypto
    .createHash('sha256')
    .update(
      `${datasetType}|${species.toLowerCase()}|${tsMinute}|${lat.toFixed(4)}|${lng.toFixed(4)}|${locationKey.trim().toLowerCase()}`
    )
    .digest('hex');
}

function resolvePreviewActor(req: Request): { name: string; role: string } {
  const roleHeader = String(req.headers['x-wicps-role'] || '').trim().toLowerCase();
  const actorHeader = String(req.headers['x-wicps-actor'] || '').trim();
  if (roleHeader === 'operator') {
    return { name: actorHeader || 'Field Operator', role: 'operator' };
  }
  return {
    name: actorHeader || 'Range Forest Officer (Reviewer)',
    role: roleHeader === 'admin' ? 'admin' : 'reviewer',
  };
}

export function createDataReadinessPreviewRouter(store: PreviewStoreRef): {
  router: express.Router;
  computeReadinessSummary: () => Record<string, any>;
} {
  const router = express.Router();
  const batches: ImportBatchRecord[] = [];
  const rowsByBatch = new Map<string, ImportRowRecord[]>();
  const auditLogs: AuditLogRecord[] = [];

  function addAudit(entry: Omit<AuditLogRecord, 'id' | 'created_at'>): AuditLogRecord {
    const full: AuditLogRecord = {
      id: crypto.randomUUID(),
      created_at: new Date().toISOString(),
      ...entry,
    };
    auditLogs.unshift(full);
    return full;
  }

  function computeReadinessSummary(): Record<string, any> {
    const realInc = store.incidents.filter((i) => !i.is_demo);
    const realSgt = store.sightings.filter((s) => !s.is_demo);
    const demoIncCount = store.incidents.filter((i) => Boolean(i.is_demo)).length;
    const demoSgtCount = store.sightings.filter((s) => Boolean(s.is_demo)).length;
    const demoAlertCount = store.alerts.filter((a) => Boolean(a.is_demo)).length;

    const vInc = realInc.filter((i) => (i.verification_status || 'PENDING') === 'VERIFIED');
    const pInc = realInc.filter((i) => (i.verification_status || 'PENDING') === 'PENDING');
    const rInc = realInc.filter((i) => (i.verification_status || 'PENDING') === 'REJECTED');

    const vSgt = realSgt.filter((s) => (s.verification_status || 'PENDING') === 'VERIFIED');
    const pSgt = realSgt.filter((s) => (s.verification_status || 'PENDING') === 'PENDING');
    const rSgt = realSgt.filter((s) => (s.verification_status || 'PENDING') === 'REJECTED');

    let importInvalidGps = 0;
    for (const batch of batches) {
      if (batch.is_demo || (batch.status !== 'committed' && batch.status !== 'preview')) continue;
      const bRows = rowsByBatch.get(batch.id) || [];
      importInvalidGps += bRows.filter((r) => !r.gps_valid && r.row_status === 'invalid').length;
    }

    const validGps =
      realInc.filter((i) => i.gps_valid !== false).length +
      realSgt.filter((s) => s.gps_valid !== false).length;
    const invalidGps =
      realInc.filter((i) => i.gps_valid === false).length +
      realSgt.filter((s) => s.gps_valid === false).length +
      importInvalidGps;

    const anomalyFlagged = [...realInc, ...realSgt].filter((rec) =>
      Array.isArray(rec.validation_issues_json) &&
      rec.validation_issues_json.some((iss: string) =>
        /jump|outside_india/i.test(String(iss))
      )
    ).length;

    const divisions = Array.from(
      new Set(
        [...realInc.map((i) => i.district), ...realSgt.map((s) => s.district)]
          .map((d) => String(d || '').trim())
          .filter((d) => d && d.toLowerCase() !== 'unspecified division')
      )
    ).sort();

    const speciesCovered = Array.from(
      new Set(
        [...realInc.map((i) => i.species), ...realSgt.map((s) => s.species)]
          .map((s) => String(s || '').trim())
          .filter(Boolean)
      )
    ).sort();

    const sourceMap = new Map<string, any>();
    for (const inc of realInc) {
      const src = String(inc.original_source || 'manual_entry').trim();
      const key = `${src}|incidents`;
      const cur = sourceMap.get(key) || {
        source_name: src,
        record_type: 'incidents',
        total_records: 0,
        verified_records: 0,
        pending_records: 0,
        rejected_records: 0,
        latest_timestamp: null,
      };
      cur.total_records += 1;
      const vs = (inc.verification_status || 'PENDING').toUpperCase();
      if (vs === 'VERIFIED') cur.verified_records += 1;
      else if (vs === 'REJECTED') cur.rejected_records += 1;
      else cur.pending_records += 1;
      const ts = inc.updated_at || inc.created_at || inc.date_time;
      if (!cur.latest_timestamp || ts > cur.latest_timestamp) cur.latest_timestamp = ts;
      sourceMap.set(key, cur);
    }
    for (const sgt of realSgt) {
      const src = String(sgt.original_source || 'manual_entry').trim();
      const key = `${src}|sightings`;
      const cur = sourceMap.get(key) || {
        source_name: src,
        record_type: 'sightings',
        total_records: 0,
        verified_records: 0,
        pending_records: 0,
        rejected_records: 0,
        latest_timestamp: null,
      };
      cur.total_records += 1;
      const vs = (sgt.verification_status || 'PENDING').toUpperCase();
      if (vs === 'VERIFIED') cur.verified_records += 1;
      else if (vs === 'REJECTED') cur.rejected_records += 1;
      else cur.pending_records += 1;
      const ts = sgt.updated_at || sgt.created_at || sgt.timestamp;
      if (!cur.latest_timestamp || ts > cur.latest_timestamp) cur.latest_timestamp = ts;
      sourceMap.set(key, cur);
    }
    const sourceCoverage = Array.from(sourceMap.values()).sort(
      (a, b) => b.verified_records - a.verified_records || b.total_records - a.total_records
    );
    const verifiedSourcesCount = new Set(
      sourceCoverage.filter((s) => s.verified_records > 0).map((s) => s.source_name)
    ).size;

    const evaluated = evaluateDataReadiness({
      verifiedIncidents: vInc.length,
      pendingIncidents: pInc.length,
      rejectedIncidents: rInc.length,
      verifiedSightings: vSgt.length,
      pendingSightings: pSgt.length,
      rejectedSightings: rSgt.length,
      validGpsObservations: validGps,
      invalidGpsObservations: invalidGps,
      divisionsCount: divisions.length,
      speciesCount: speciesCovered.length,
      verifiedSourcesCount,
      demoIncidentsCount: demoIncCount,
      demoSightingsCount: demoSgtCount,
    });

    const timestamps = [...realInc, ...realSgt]
      .map((r) => r.updated_at || r.created_at)
      .filter(Boolean)
      .sort();

    return {
      readiness_status: evaluated.readinessStatus,
      is_ready_for_production_analysis: evaluated.isReadyForProductionAnalysis,
      status_explanation: evaluated.statusExplanation,
      blocking_reasons: evaluated.blockingReasons,
      data_quality_score: evaluated.dataQualityScore,
      data_quality_methodology: METHODOLOGY,
      quality_factors: evaluated.qualityFactors.map((f) => ({
        key: f.key,
        label: f.label,
        score: f.score,
        weight: f.weight,
        weighted_points: f.weightedPoints,
        detail: f.detail,
      })),
      requirements: evaluated.requirements.map((r) => ({
        key: r.key,
        label: r.label,
        met: r.met,
        current_value: r.currentValue,
        required_value: r.requiredValue,
        explanation: r.explanation,
      })),
      total_incidents: realInc.length,
      verified_incidents: vInc.length,
      pending_incidents: pInc.length,
      rejected_incidents: rInc.length,
      total_sightings: realSgt.length,
      verified_sightings: vSgt.length,
      pending_sightings: pSgt.length,
      rejected_sightings: rSgt.length,
      valid_gps_observations: validGps,
      invalid_gps_observations: invalidGps,
      gps_anomaly_flagged_count: anomalyFlagged,
      divisions_covered: divisions,
      species_covered: speciesCovered,
      source_coverage: sourceCoverage,
      latest_data_update: timestamps.length ? timestamps[timestamps.length - 1] : null,
      evaluated_at: new Date().toISOString(),
      synthetic_isolation: {
        demo_incidents_count: demoIncCount,
        demo_sightings_count: demoSgtCount,
        demo_alerts_count: demoAlertCount,
        demo_mixed_in_production: false,
        isolation_policy: ISOLATION_POLICY,
      },
    };
  }

  // --- Data Readiness Summary ---
  router.get('/data-readiness/summary', (_req: Request, res: Response) => {
    res.json(computeReadinessSummary());
  });

  // --- CSV Templates ---
  router.get('/data-readiness/templates/:datasetType', (req: Request, res: Response) => {
    const dt = req.params.datasetType;
    if (dt !== 'incidents' && dt !== 'sightings') {
      return res.status(422).json({ detail: "dataset_type must be 'incidents' or 'sightings'." });
    }
    res.setHeader('Content-Type', 'text/csv; charset=utf-8');
    res.setHeader(
      'Content-Disposition',
      `attachment; filename="wicps_${dt}_import_template.csv"`
    );
    res.send(dt === 'incidents' ? INCIDENT_CSV_TEMPLATE : SIGHTING_CSV_TEMPLATE);
  });

  // --- Bulk Import Preview (supports multipart/form-data CSV/XLSX and JSON fallback) ---
  router.post(
    '/data-readiness/imports/preview',
    express.raw({ type: 'multipart/form-data', limit: '12mb' }),
    (req: Request, res: Response) => {
      const actor = resolvePreviewActor(req);
      const ct = String(req.headers['content-type'] || '');
      let datasetType = '';
      let originalSource = 'UP Forest Dept Bulk Upload';
      let notes: string | null = null;
      let filename = 'upload.csv';
      let rawBuffer: Buffer;

      if (ct.includes('multipart/form-data') && Buffer.isBuffer(req.body)) {
        const parsed = parseMultipartFormData(req.body, ct);
        datasetType = (parsed.fields.dataset_type || '').trim();
        originalSource = (parsed.fields.original_source || originalSource).trim();
        notes = parsed.fields.notes || null;
        if (!parsed.file || parsed.file.content.length === 0) {
          return res.status(422).json({ detail: 'Uploaded file is empty or missing.' });
        }
        filename = parsed.file.filename;
        rawBuffer = parsed.file.content;
      } else {
        const body = (req.body || {}) as Record<string, any>;
        datasetType = String(body.dataset_type || '').trim();
        originalSource = String(body.original_source || originalSource).trim();
        notes = body.notes ? String(body.notes).trim() : null;
        filename = String(body.filename || 'upload.csv');
        rawBuffer = Buffer.from(String(body.csv_content || ''), 'utf8');
      }

      if (datasetType !== 'incidents' && datasetType !== 'sightings') {
        return res.status(422).json({ detail: "dataset_type must be 'incidents' or 'sightings'." });
      }
      if (rawBuffer.length === 0) {
        return res.status(422).json({ detail: 'Uploaded file is empty.' });
      }
      if (rawBuffer.length > 10 * 1024 * 1024) {
        return res.status(413).json({ detail: 'Upload exceeds maximum allowed size of 10 MB.' });
      }

      const ext = filename.toLowerCase().split('.').pop() || 'csv';
      if (ext !== 'csv' && ext !== 'xlsx') {
        return res.status(415).json({ detail: 'Unsupported file type. Upload a .csv or .xlsx file.' });
      }

      let rawRows: Array<Record<string, string>>;
      try {
        rawRows =
          ext === 'xlsx'
            ? parseSimpleXlsx(rawBuffer)
            : parseCsvRows(rawBuffer.toString('utf8'));
      } catch (err) {
        return res.status(422).json({
          detail: err instanceof Error ? err.message : 'Unable to parse uploaded file.',
        });
      }

      if (rawRows.length === 0) {
        return res.status(422).json({ detail: 'No data rows found in uploaded file.' });
      }
      if (rawRows.length > 5000) {
        return res.status(422).json({ detail: 'Upload exceeds maximum allowed 5,000 rows per batch.' });
      }

      const fileSha256 = crypto.createHash('sha256').update(rawBuffer).digest('hex');
      const existingCommitted = batches.find(
        (b) => b.dataset_type === datasetType && b.file_sha256 === fileSha256 && b.status === 'committed'
      );

      // Existing non-demo codes & fingerprints
      const existingCodes = new Set<string>();
      const existingFps = new Map<string, string>();
      if (datasetType === 'incidents') {
        for (const inc of store.incidents) {
          if (inc.is_demo) continue;
          existingCodes.add(String(inc.incident_code || '').toLowerCase());
          const fp =
            inc.content_fingerprint ||
            computeFingerprint('incidents', inc.species, inc.date_time, inc.latitude, inc.longitude, inc.village);
          existingFps.set(fp, inc.incident_code);
        }
      } else {
        for (const sgt of store.sightings) {
          if (sgt.is_demo) continue;
          existingCodes.add(String(sgt.sighting_code || '').toLowerCase());
          const fp =
            sgt.content_fingerprint ||
            computeFingerprint('sightings', sgt.species, sgt.timestamp, sgt.latitude, sgt.longitude, sgt.location_name);
          existingFps.set(fp, sgt.sighting_code);
        }
      }

      const batchId = crypto.randomUUID();
      const nowIso = new Date().toISOString();
      const seenFps = new Map<string, number>();
      const seenCodes = new Set<string>();
      const evaluatedRows: ImportRowRecord[] = [];
      const jumpCandidates: Array<{
        rowNumber: number;
        species: string;
        timestampMs: number;
        latitude: number;
        longitude: number;
      }> = [];

      rawRows.forEach((rawRow, i) => {
        const rowNumber = i + 1;
        const norm: Record<string, string> = {};
        for (const [k, v] of Object.entries(rawRow)) {
          norm[normalizeHeader(k)] = v;
        }
        const errors: string[] = [];
        const warnings: string[] = [];

        const rawTs = getField(
          norm,
          datasetType === 'incidents'
            ? ['date_time', 'datetime', 'timestamp', 'incident_date', 'date']
            : ['timestamp', 'observed_at', 'date_time', 'date']
        );
        const parsedMs = rawTs ? Date.parse(rawTs) : NaN;
        if (!Number.isFinite(parsedMs)) {
          errors.push('Missing or unparseable timestamp.');
        } else if (parsedMs > Date.now() + 24 * 3600 * 1000) {
          errors.push('Timestamp cannot be more than 24 hours in the future.');
        }

        const rawSpecies = getField(norm, ['species', 'animal_species', 'animal']);
        if (hasCsvFormulaInjection(rawSpecies)) warnings.push('Formula prefix neutralized in species field.');
        const speciesClean = neutralizeCsvFormula(rawSpecies).replace(/^'/, '');
        const canonicalSpecies = VALID_SPECIES[speciesClean.toLowerCase()] || '';
        if (!canonicalSpecies) {
          errors.push(`Invalid or missing animal species '${rawSpecies}'.`);
        }

        const rawLat = getField(norm, ['latitude', 'lat', 'gps_lat']);
        const rawLng = getField(norm, ['longitude', 'lng', 'lon', 'long', 'gps_lng', 'gps_lon']);
        const gps = validateGpsCoordinates(rawLat, rawLng);
        errors.push(...gps.errors);
        warnings.push(...gps.warnings);

        let normalized: Record<string, any> | null = null;
        let fingerprint: string | null = null;
        let externalCode = '';

        if (datasetType === 'incidents') {
          const rawType = getField(norm, ['incident_type', 'category', 'type']);
          const canonicalType = VALID_INCIDENT_TYPES[rawType.toLowerCase()] || '';
          if (!canonicalType) errors.push(`Invalid or missing incident category '${rawType}'.`);

          const rawVillage = getField(norm, ['village', 'location', 'location_name', 'site']);
          if (hasCsvFormulaInjection(rawVillage)) warnings.push('Formula prefix neutralized in village field.');
          const village = neutralizeCsvFormula(rawVillage);
          if (!village) errors.push('Missing required incident location / village.');

          const rawDistrict = getField(norm, ['district', 'division', 'forest_division']);
          const district = neutralizeCsvFormula(rawDistrict) || 'Unspecified Division';
          if (!rawDistrict) warnings.push("Division/district omitted; recorded as 'Unspecified Division'.");

          const rawRange = getField(norm, ['forest_range', 'range', 'beat']);
          const forestRange = neutralizeCsvFormula(rawRange) || 'Unspecified Range';

          const rawSev = getField(norm, ['severity', 'risk_level']);
          const severity = VALID_SEVERITIES[rawSev.toLowerCase()] || 'Moderate';
          if (!VALID_SEVERITIES[rawSev.toLowerCase()]) {
            warnings.push("Severity omitted or unrecognized; defaulted to 'Moderate'.");
          }

          const rawDesc = getField(norm, ['description', 'details', 'notes']);
          if (hasCsvFormulaInjection(rawDesc)) warnings.push('Formula prefix neutralized in description field.');
          const description =
            neutralizeCsvFormula(rawDesc) ||
            `${canonicalType || 'Incident'} involving ${canonicalSpecies || 'wildlife'} near ${village || 'site'}.`;

          const rawCode = getField(norm, ['incident_code', 'code', 'external_id']);
          if (hasCsvFormulaInjection(rawCode)) warnings.push('Formula prefix neutralized in incident_code.');
          externalCode = neutralizeCsvFormula(rawCode);

          if (errors.length === 0 && gps.latitude !== null && gps.longitude !== null) {
            const isoTime = new Date(parsedMs).toISOString();
            fingerprint = computeFingerprint(
              'incidents',
              canonicalSpecies,
              isoTime,
              gps.latitude,
              gps.longitude,
              village
            );
            normalized = {
              incident_code: externalCode || null,
              species: canonicalSpecies,
              date_time: isoTime,
              latitude: gps.latitude,
              longitude: gps.longitude,
              village,
              district,
              forest_range: forestRange,
              incident_type: canonicalType,
              severity,
              human_injury: getField(norm, ['human_injury']) || 'None',
              human_injuries_count: Math.max(0, Number(getField(norm, ['human_injuries_count']) || 0) || 0),
              livestock_loss_count: Math.max(0, Number(getField(norm, ['livestock_loss_count']) || 0) || 0),
              crop_damage_estimated_acres: Math.max(
                0,
                Number(getField(norm, ['crop_damage_estimated_acres']) || 0) || 0
              ),
              crop_type: neutralizeCsvFormula(getField(norm, ['crop_type'])) || null,
              description,
              reported_by: neutralizeCsvFormula(getField(norm, ['reported_by', 'reporter'])) || originalSource,
              original_source: neutralizeCsvFormula(getField(norm, ['original_source', 'source'])) || originalSource,
            };
          }
        } else {
          const rawObsSource = getField(norm, ['observation_source', 'source_type', 'source', 'method']);
          if (!rawObsSource) {
            errors.push('Missing required observation_source (e.g., field_patrol, camera_trap).');
          }
          const obsSource = neutralizeCsvFormula(rawObsSource) || 'field_patrol';
          const rawLoc = getField(norm, ['location_name', 'location', 'village', 'site']);
          if (hasCsvFormulaInjection(rawLoc)) warnings.push('Formula prefix neutralized in location_name.');
          const locationName =
            neutralizeCsvFormula(rawLoc) ||
            (gps.latitude !== null && gps.longitude !== null
              ? `GPS Site (${gps.latitude.toFixed(4)}, ${gps.longitude.toFixed(4)})`
              : 'Unspecified Location');

          const district = neutralizeCsvFormula(getField(norm, ['district', 'division'])) || 'Unspecified Division';
          const forestRange = neutralizeCsvFormula(getField(norm, ['forest_range', 'range'])) || 'Unspecified Range';
          const rawCode = getField(norm, ['sighting_code', 'code', 'external_id']);
          externalCode = neutralizeCsvFormula(rawCode);

          const rawDetails = getField(norm, ['observation_details', 'details', 'notes']);
          if (hasCsvFormulaInjection(rawDetails)) warnings.push('Formula prefix neutralized in observation_details.');

          if (errors.length === 0 && gps.latitude !== null && gps.longitude !== null) {
            const isoTime = new Date(parsedMs).toISOString();
            fingerprint = computeFingerprint(
              'sightings',
              canonicalSpecies,
              isoTime,
              gps.latitude,
              gps.longitude,
              locationName
            );
            normalized = {
              sighting_code: externalCode || null,
              species: canonicalSpecies,
              timestamp: isoTime,
              latitude: gps.latitude,
              longitude: gps.longitude,
              location_name: locationName,
              district,
              forest_range: forestRange,
              herd_size: Math.max(1, Number(getField(norm, ['herd_size', 'count']) || 1) || 1),
              movement_direction: getField(norm, ['movement_direction', 'direction']) || 'Stationary',
              bearing_degrees: 0,
              behavior: getField(norm, ['behavior', 'activity']) || 'Foraging',
              juveniles_present: /^(true|yes|1)$/i.test(getField(norm, ['juveniles_present'])),
              observation_details:
                neutralizeCsvFormula(rawDetails) || `${canonicalSpecies} sighting via ${obsSource}.`,
              observer_name: neutralizeCsvFormula(getField(norm, ['observer_name', 'observer'])) || 'Field Observer',
              observer_role: neutralizeCsvFormula(getField(norm, ['observer_role', 'role'])) || 'Forest Guard',
              observation_source: obsSource,
              original_source: neutralizeCsvFormula(getField(norm, ['original_source'])) || originalSource,
            };
          }
        }

        let rowStatus: ImportRowRecord['row_status'] =
          errors.length > 0 ? 'invalid' : warnings.length > 0 ? 'warning' : 'valid';
        let duplicateOf: string | null = null;

        if (rowStatus !== 'invalid') {
          const codeKey = externalCode.toLowerCase();
          if (codeKey && existingCodes.has(codeKey)) {
            rowStatus = 'duplicate';
            duplicateOf = externalCode;
            warnings.push(`Duplicate code '${externalCode}' already exists in database.`);
          } else if (codeKey && seenCodes.has(codeKey)) {
            rowStatus = 'duplicate';
            duplicateOf = `batch-code:${externalCode}`;
            warnings.push(`Duplicate code '${externalCode}' repeated within upload.`);
          } else if (fingerprint && existingFps.has(fingerprint)) {
            rowStatus = 'duplicate';
            duplicateOf = existingFps.get(fingerprint) || null;
            warnings.push(`Duplicate observation matches existing record ${duplicateOf}.`);
          } else if (fingerprint && seenFps.has(fingerprint)) {
            rowStatus = 'duplicate';
            duplicateOf = `row:${seenFps.get(fingerprint)}`;
            warnings.push(`Duplicate observation within file (matches row ${seenFps.get(fingerprint)}).`);
          } else {
            if (codeKey) seenCodes.add(codeKey);
            if (fingerprint) seenFps.set(fingerprint, rowNumber);
            if (gps.latitude !== null && gps.longitude !== null && Number.isFinite(parsedMs)) {
              jumpCandidates.push({
                rowNumber,
                species: canonicalSpecies,
                timestampMs: parsedMs,
                latitude: gps.latitude,
                longitude: gps.longitude,
              });
            }
          }
        }

        evaluatedRows.push({
          id: crypto.randomUUID(),
          batch_id: batchId,
          row_number: rowNumber,
          row_status: rowStatus,
          gps_valid: gps.gpsValid,
          gps_flags: [...gps.flags],
          errors,
          warnings,
          raw_payload: rawRow,
          normalized_payload: normalized,
          content_fingerprint: fingerprint,
          duplicate_of_record_id: duplicateOf,
          created_record_id: null,
        });
      });

      const jumpFlags = detectSuspiciousLocationJumps(jumpCandidates);
      for (const jf of jumpFlags) {
        const target = evaluatedRows.find((r) => r.row_number === jf.rowNumber);
        if (target) {
          if (!target.gps_flags.includes('suspicious_location_jump')) {
            target.gps_flags.push('suspicious_location_jump');
          }
          target.warnings.push(jf.message);
          if (target.row_status === 'valid') target.row_status = 'warning';
        }
      }

      const validRows = evaluatedRows.filter((r) => r.row_status === 'valid').length;
      const warningRows = evaluatedRows.filter((r) => r.row_status === 'warning').length;
      const invalidRows = evaluatedRows.filter((r) => r.row_status === 'invalid').length;
      const duplicateRows = evaluatedRows.filter((r) => r.row_status === 'duplicate').length;
      const invalidGpsRows = evaluatedRows.filter((r) => !r.gps_valid).length;

      const batch: ImportBatchRecord = {
        id: batchId,
        batch_code: `IMP-${datasetType.slice(0, 3).toUpperCase()}-${nowIso.slice(0, 10).replace(/-/g, '')}-${crypto
          .randomBytes(3)
          .toString('hex')
          .toUpperCase()}`,
        dataset_type: datasetType,
        original_source: originalSource,
        original_filename: filename.split(/[\\/]/).pop() || 'upload.csv',
        file_format: ext as 'csv' | 'xlsx',
        file_size_bytes: rawBuffer.length,
        file_sha256: fileSha256,
        status: 'preview',
        total_rows: evaluatedRows.length,
        valid_rows: validRows,
        warning_rows: warningRows,
        invalid_rows: invalidRows,
        duplicate_rows: duplicateRows,
        imported_rows: 0,
        invalid_gps_rows: invalidGpsRows,
        validation_summary: {
          suspicious_jump_rows: jumpFlags.length,
          duplicate_file_detected: Boolean(existingCommitted),
          duplicate_batch_code: existingCommitted?.batch_code || null,
        },
        submitted_by: actor.name,
        committed_at: null,
        committed_by: null,
        rolled_back_at: null,
        rolled_back_by: null,
        rollback_reason: null,
        notes,
        is_demo: false,
        created_at: nowIso,
        updated_at: nowIso,
      };

      batches.unshift(batch);
      rowsByBatch.set(batchId, evaluatedRows);
      addAudit({
        record_type: 'import_batch',
        record_id: batch.id,
        record_code: batch.batch_code,
        action: 'batch_previewed',
        previous_status: null,
        new_status: 'preview',
        actor_name: actor.name,
        actor_role: actor.role,
        reason: null,
        metadata: {
          dataset_type: datasetType,
          filename: batch.original_filename,
          total_rows: batch.total_rows,
          valid_rows: validRows,
          invalid_rows: invalidRows,
          duplicate_rows: duplicateRows,
        },
      });

      const canCommit = !existingCommitted && validRows + warningRows > 0;
      const commitNotice = existingCommitted
        ? `Duplicate bulk upload blocked: an identical file was already committed in batch ${existingCommitted.batch_code}.`
        : validRows + warningRows === 0
          ? 'No valid rows available to import. Resolve row validation errors before committing.'
          : `Ready to commit ${validRows + warningRows} eligible row(s) as PENDING verification. Imported records are never automatically marked VERIFIED.`;

      res.status(201).json({
        batch,
        duplicate_batch_detected: Boolean(existingCommitted),
        duplicate_batch_code: existingCommitted?.batch_code || null,
        can_commit: canCommit,
        commit_notice: commitNotice,
        rows: evaluatedRows.slice(0, 250),
        rows_truncated: evaluatedRows.length > 250,
      });
    }
  );

  // --- Commit Preview Batch ---
  router.post('/data-readiness/imports/:batchId/commit', (req: Request, res: Response) => {
    const actor = resolvePreviewActor(req);
    const batch = batches.find((b) => b.id === req.params.batchId);
    if (!batch) return res.status(404).json({ detail: 'Import batch not found.' });
    if (batch.status !== 'preview') {
      return res.status(409).json({ detail: `Import batch ${batch.batch_code} is already '${batch.status}'.` });
    }
    const dup = batches.find(
      (b) =>
        b.id !== batch.id &&
        b.dataset_type === batch.dataset_type &&
        b.file_sha256 === batch.file_sha256 &&
        b.status === 'committed'
    );
    if (dup) {
      return res.status(409).json({
        detail: `Duplicate bulk import rejected: identical file was already committed in batch ${dup.batch_code}.`,
      });
    }

    const includeWarnings = req.body?.include_warning_rows !== false;
    const notes = typeof req.body?.notes === 'string' ? req.body.notes.trim() : null;
    const rows = rowsByBatch.get(batch.id) || [];
    const eligible = new Set(includeWarnings ? ['valid', 'warning'] : ['valid']);
    const nowIso = new Date().toISOString();
    const createdIds: string[] = [];
    let skippedInvalid = 0;
    let skippedDup = 0;

    for (const row of rows) {
      if (row.row_status === 'duplicate') {
        skippedDup += 1;
        continue;
      }
      if (!eligible.has(row.row_status) || !row.normalized_payload) {
        skippedInvalid += 1;
        continue;
      }
      const p = row.normalized_payload;
      const issues = [...row.warnings, ...row.gps_flags];
      const newId = crypto.randomUUID();

      if (batch.dataset_type === 'incidents') {
        const code =
          p.incident_code ||
          `IMP-INC-${nowIso.slice(0, 10).replace(/-/g, '')}-${crypto.randomBytes(3).toString('hex').toUpperCase()}`;
        store.incidents.unshift({
          id: newId,
          incident_code: code,
          species: p.species,
          date_time: p.date_time,
          latitude: p.latitude,
          longitude: p.longitude,
          village_id: null,
          village: p.village,
          district: p.district,
          forest_range: p.forest_range,
          incident_type: p.incident_type,
          severity: p.severity,
          human_injury: p.human_injury || 'None',
          human_injuries_count: p.human_injuries_count || 0,
          livestock_loss_count: p.livestock_loss_count || 0,
          crop_damage_estimated_acres: p.crop_damage_estimated_acres || 0,
          crop_type: p.crop_type || null,
          description: p.description,
          image_url: null,
          status: 'Reported',
          reported_by: p.reported_by,
          assigned_officer: null,
          action_taken: null,
          is_demo: false,
          verification_status: 'PENDING',
          verified_by: null,
          verified_at: null,
          rejection_reason: null,
          original_source: p.original_source || batch.original_source,
          import_batch_id: batch.id,
          submitted_at: nowIso,
          submitted_by: actor.name,
          gps_valid: row.gps_valid,
          validation_issues_json: issues.length ? issues : null,
          raw_record_json: row.raw_payload,
          content_fingerprint: row.content_fingerprint,
          created_at: nowIso,
          updated_at: nowIso,
        });
      } else {
        const code =
          p.sighting_code ||
          `IMP-SGT-${nowIso.slice(0, 10).replace(/-/g, '')}-${crypto.randomBytes(3).toString('hex').toUpperCase()}`;
        store.sightings.unshift({
          id: newId,
          sighting_code: code,
          species: p.species,
          timestamp: p.timestamp,
          latitude: p.latitude,
          longitude: p.longitude,
          location_name: p.location_name,
          district: p.district,
          forest_range: p.forest_range,
          herd_size: p.herd_size || 1,
          movement_direction: p.movement_direction || 'Stationary',
          bearing_degrees: p.bearing_degrees || 0,
          behavior: p.behavior || 'Foraging',
          juveniles_present: Boolean(p.juveniles_present),
          observation_details: p.observation_details,
          observer_name: p.observer_name,
          observer_role: p.observer_role,
          verified_by_forest_guard: false,
          photo_url: null,
          is_demo: false,
          verification_status: 'PENDING',
          verified_by: null,
          verified_at: null,
          rejection_reason: null,
          original_source: p.original_source || batch.original_source,
          observation_source: p.observation_source || 'field_patrol',
          import_batch_id: batch.id,
          submitted_at: nowIso,
          submitted_by: actor.name,
          gps_valid: row.gps_valid,
          validation_issues_json: issues.length ? issues : null,
          raw_record_json: row.raw_payload,
          content_fingerprint: row.content_fingerprint,
          created_at: nowIso,
          updated_at: nowIso,
        });
      }

      row.created_record_id = newId;
      row.row_status = 'imported';
      createdIds.push(newId);
    }

    if (createdIds.length === 0) {
      return res.status(422).json({
        detail: 'No eligible rows remained to import after validation and duplicate checks.',
      });
    }

    batch.status = 'committed';
    batch.imported_rows = createdIds.length;
    batch.committed_at = nowIso;
    batch.committed_by = actor.name;
    batch.updated_at = nowIso;
    if (notes) batch.notes = notes;

    addAudit({
      record_type: 'import_batch',
      record_id: batch.id,
      record_code: batch.batch_code,
      action: 'batch_committed',
      previous_status: 'preview',
      new_status: 'committed',
      actor_name: actor.name,
      actor_role: actor.role,
      reason: notes,
      metadata: {
        imported_count: createdIds.length,
        skipped_invalid_count: skippedInvalid,
        skipped_duplicate_count: skippedDup,
        verification_status_assigned: 'PENDING',
      },
    });

    res.json({
      batch,
      imported_count: createdIds.length,
      skipped_invalid_count: skippedInvalid,
      skipped_duplicate_count: skippedDup,
      verification_status_assigned: 'PENDING',
      created_record_ids: createdIds,
      message: `Committed ${createdIds.length} ${batch.dataset_type} record(s) from batch ${batch.batch_code} with verification_status=PENDING. Reviewer authorization is required before production analysis.`,
    });
  });

  // --- Rollback Batch ---
  router.post('/data-readiness/imports/:batchId/rollback', (req: Request, res: Response) => {
    const actor = resolvePreviewActor(req);
    if (actor.role !== 'reviewer' && actor.role !== 'admin') {
      return res.status(403).json({ detail: 'Reviewer or admin role is required to roll back import batches.' });
    }
    const batch = batches.find((b) => b.id === req.params.batchId);
    if (!batch) return res.status(404).json({ detail: 'Import batch not found.' });
    if (batch.status !== 'committed') {
      return res.status(409).json({ detail: `Only committed batches can be rolled back (status: ${batch.status}).` });
    }
    const reason = String(req.body?.reason || '').trim();
    if (reason.length < 3) {
      return res.status(422).json({ detail: 'A rollback reason (at least 3 characters) is required.' });
    }

    let removed = 0;
    let retained = 0;
    const list = batch.dataset_type === 'incidents' ? store.incidents : store.sightings;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      const rec = list[i];
      if (rec.import_batch_id !== batch.id) continue;
      if ((rec.verification_status || 'PENDING') === 'VERIFIED') {
        retained += 1;
      } else {
        list.splice(i, 1);
        removed += 1;
      }
    }

    const rows = rowsByBatch.get(batch.id) || [];
    for (const r of rows) {
      if (r.row_status === 'imported') r.row_status = 'rolled_back';
    }

    const nowIso = new Date().toISOString();
    batch.status = 'rolled_back';
    batch.rolled_back_at = nowIso;
    batch.rolled_back_by = actor.name;
    batch.rollback_reason = reason;
    batch.updated_at = nowIso;

    addAudit({
      record_type: 'import_batch',
      record_id: batch.id,
      record_code: batch.batch_code,
      action: 'batch_rolled_back',
      previous_status: 'committed',
      new_status: 'rolled_back',
      actor_name: actor.name,
      actor_role: actor.role,
      reason,
      metadata: { removed_pending_count: removed, retained_verified_count: retained },
    });

    res.json({
      batch,
      removed_pending_count: removed,
      retained_verified_count: retained,
      message: `Rolled back batch ${batch.batch_code}: removed ${removed} unverified record(s)${
        retained > 0 ? ` and preserved ${retained} already-verified record(s).` : '.'
      }`,
    });
  });

  // --- List Import Batches ---
  router.get('/data-readiness/imports', (req: Request, res: Response) => {
    const dt = String(req.query.dataset_type || '');
    const st = String(req.query.status || '');
    const page = Math.max(1, Number(req.query.page || 1));
    const pageSize = Math.min(100, Math.max(1, Number(req.query.page_size || 25)));
    const filtered = batches.filter(
      (b) =>
        (!dt || dt === 'All' || b.dataset_type === dt) &&
        (!st || st === 'All' || b.status === st)
    );
    const start = (page - 1) * pageSize;
    res.json({
      items: filtered.slice(start, start + pageSize),
      total: filtered.length,
      page,
      page_size: pageSize,
      total_pages: Math.max(1, Math.ceil(filtered.length / pageSize)),
    });
  });

  // --- Batch Detail ---
  router.get('/data-readiness/imports/:batchId', (req: Request, res: Response) => {
    const batch = batches.find((b) => b.id === req.params.batchId);
    if (!batch) return res.status(404).json({ detail: 'Import batch not found.' });
    const rowStatus = String(req.query.row_status || '');
    const allRows = rowsByBatch.get(batch.id) || [];
    const filtered = allRows.filter(
      (r) => !rowStatus || rowStatus === 'All' || r.row_status === rowStatus
    );
    const dupDetected = Boolean(batch.validation_summary?.duplicate_file_detected);
    res.json({
      batch,
      duplicate_batch_detected: dupDetected,
      duplicate_batch_code: (batch.validation_summary?.duplicate_batch_code as string) || null,
      can_commit: batch.status === 'preview' && !dupDetected && batch.valid_rows + batch.warning_rows > 0,
      commit_notice: `Batch status: ${batch.status}. Imported: ${batch.imported_rows}, Invalid: ${batch.invalid_rows}, Duplicates: ${batch.duplicate_rows}.`,
      rows: filtered.slice(0, 250),
      rows_truncated: filtered.length > 250,
    });
  });

  // --- Verification Queue ---
  router.get('/data-readiness/verification-queue', (req: Request, res: Response) => {
    const rt = String(req.query.record_type || '');
    const vs = String(req.query.verification_status || 'PENDING');
    const search = String(req.query.search || '').trim().toLowerCase();
    const page = Math.max(1, Number(req.query.page || 1));
    const pageSize = Math.min(100, Math.max(1, Number(req.query.page_size || 25)));
    const targetStatus = vs && vs !== 'All' ? vs.toUpperCase() : null;

    const items: Array<Record<string, any>> = [];
    if (!rt || rt === 'All' || rt === 'incident' || rt === 'incidents') {
      for (const inc of store.incidents) {
        if (inc.is_demo) continue;
        const st = (inc.verification_status || 'PENDING').toUpperCase();
        if (targetStatus && st !== targetStatus) continue;
        const item = {
          record_type: 'incident',
          record_id: inc.id,
          record_code: inc.incident_code,
          species: inc.species,
          event_timestamp: inc.date_time,
          location_label: inc.village,
          district: inc.district,
          forest_range: inc.forest_range,
          latitude: inc.latitude,
          longitude: inc.longitude,
          gps_valid: inc.gps_valid !== false,
          verification_status: st,
          original_source: inc.original_source || 'manual_entry',
          import_batch_id: inc.import_batch_id || null,
          submitted_by: inc.submitted_by || inc.reported_by,
          submitted_at: inc.submitted_at || inc.created_at,
          verified_by: inc.verified_by || null,
          verified_at: inc.verified_at || null,
          rejection_reason: inc.rejection_reason || null,
          validation_issues: Array.isArray(inc.validation_issues_json) ? inc.validation_issues_json : [],
          raw_record: inc.raw_record_json || null,
          summary_text: `${inc.incident_type} (${inc.severity}) — ${String(inc.description || '').slice(0, 180)}`,
          is_demo: false,
        };
        if (search) {
          const hay = `${item.record_code} ${item.species} ${item.location_label} ${item.district} ${item.original_source} ${item.summary_text}`.toLowerCase();
          if (!hay.includes(search)) continue;
        }
        items.push(item);
      }
    }

    if (!rt || rt === 'All' || rt === 'sighting' || rt === 'sightings') {
      for (const sgt of store.sightings) {
        if (sgt.is_demo) continue;
        const st = (sgt.verification_status || 'PENDING').toUpperCase();
        if (targetStatus && st !== targetStatus) continue;
        const item = {
          record_type: 'sighting',
          record_id: sgt.id,
          record_code: sgt.sighting_code,
          species: sgt.species,
          event_timestamp: sgt.timestamp,
          location_label: sgt.location_name,
          district: sgt.district,
          forest_range: sgt.forest_range,
          latitude: sgt.latitude,
          longitude: sgt.longitude,
          gps_valid: sgt.gps_valid !== false,
          verification_status: st,
          original_source: sgt.original_source || 'manual_entry',
          import_batch_id: sgt.import_batch_id || null,
          submitted_by: sgt.submitted_by || sgt.observer_name,
          submitted_at: sgt.submitted_at || sgt.created_at,
          verified_by: sgt.verified_by || null,
          verified_at: sgt.verified_at || null,
          rejection_reason: sgt.rejection_reason || null,
          validation_issues: Array.isArray(sgt.validation_issues_json) ? sgt.validation_issues_json : [],
          raw_record: sgt.raw_record_json || null,
          summary_text: `Sighting (${sgt.observation_source || 'field_patrol'}, herd=${sgt.herd_size}) — ${String(sgt.observation_details || '').slice(0, 180)}`,
          is_demo: false,
        };
        if (search) {
          const hay = `${item.record_code} ${item.species} ${item.location_label} ${item.district} ${item.original_source} ${item.summary_text}`.toLowerCase();
          if (!hay.includes(search)) continue;
        }
        items.push(item);
      }
    }

    items.sort((a, b) => Date.parse(b.submitted_at || b.event_timestamp) - Date.parse(a.submitted_at || a.event_timestamp));
    const start = (page - 1) * pageSize;
    res.json({
      items: items.slice(start, start + pageSize),
      total: items.length,
      page,
      page_size: pageSize,
      total_pages: Math.max(1, Math.ceil(items.length / pageSize)),
    });
  });

  // --- Verify / Reject Record ---
  router.post('/data-readiness/verification/:recordType/:recordId', (req: Request, res: Response) => {
    const actor = resolvePreviewActor(req);
    if (actor.role !== 'reviewer' && actor.role !== 'admin') {
      return res.status(403).json({ detail: 'Reviewer or admin authorization required for record verification.' });
    }
    const { recordType, recordId } = req.params;
    const decision = String(req.body?.decision || '').toUpperCase();
    const reason = String(req.body?.reason || '').trim();

    if (recordType !== 'incident' && recordType !== 'sighting') {
      return res.status(422).json({ detail: "record_type must be 'incident' or 'sighting'." });
    }
    if (decision !== 'VERIFIED' && decision !== 'REJECTED') {
      return res.status(422).json({ detail: "decision must be 'VERIFIED' or 'REJECTED'." });
    }
    if (decision === 'REJECTED' && reason.length < 3) {
      return res.status(422).json({ detail: 'A rejection reason (at least 3 characters) is required.' });
    }

    const record =
      recordType === 'incident'
        ? store.incidents.find((i) => i.id === recordId)
        : store.sightings.find((s) => s.id === recordId);

    if (!record) return res.status(404).json({ detail: `${recordType} record not found.` });
    if (record.is_demo) {
      return res.status(409).json({
        detail: 'Synthetic/demo records cannot be verified or promoted as real Forest Department data.',
      });
    }
    const prevStatus = (record.verification_status || 'PENDING').toUpperCase();
    if (prevStatus !== 'PENDING') {
      return res.status(409).json({
        detail: `Record is already '${prevStatus}'. Only PENDING records can be verified or rejected.`,
      });
    }
    if (decision === 'VERIFIED' && record.gps_valid === false) {
      return res.status(409).json({
        detail: 'Record has invalid or out-of-bounds GPS coordinates and cannot be verified.',
      });
    }

    const nowIso = new Date().toISOString();
    record.verification_status = decision;
    record.verified_by = actor.name;
    record.verified_at = nowIso;
    record.rejection_reason = decision === 'REJECTED' ? reason : null;
    record.updated_at = nowIso;

    const recordCode = recordType === 'incident' ? record.incident_code : record.sighting_code;
    if (recordType === 'incident' && decision === 'VERIFIED' && record.status === 'Reported') {
      record.status = 'Verified';
    }
    if (recordType === 'sighting') {
      record.verified_by_forest_guard = decision === 'VERIFIED';
    }

    const audit = addAudit({
      record_type: recordType,
      record_id: record.id,
      record_code: recordCode,
      action: decision === 'VERIFIED' ? 'verified' : 'rejected',
      previous_status: prevStatus,
      new_status: decision,
      actor_name: actor.name,
      actor_role: actor.role,
      reason: reason || null,
      metadata: {
        original_source: record.original_source || 'manual_entry',
        import_batch_id: record.import_batch_id || null,
      },
    });

    res.json({
      record_type: recordType,
      record_id: record.id,
      record_code: recordCode,
      previous_status: prevStatus,
      new_status: decision,
      verified_by: actor.name,
      verified_at: nowIso,
      rejection_reason: record.rejection_reason,
      audit_log_id: audit.id,
    });
  });

  // --- Audit Logs ---
  router.get('/data-readiness/audit-logs', (req: Request, res: Response) => {
    const rt = String(req.query.record_type || '');
    const act = String(req.query.action || '');
    const page = Math.max(1, Number(req.query.page || 1));
    const pageSize = Math.min(200, Math.max(1, Number(req.query.page_size || 50)));
    const filtered = auditLogs.filter(
      (a) =>
        (!rt || rt === 'All' || a.record_type === rt) &&
        (!act || act === 'All' || a.action === act)
    );
    const start = (page - 1) * pageSize;
    res.json({
      items: filtered.slice(start, start + pageSize),
      total: filtered.length,
      page,
      page_size: pageSize,
      total_pages: Math.max(1, Math.ceil(filtered.length / pageSize)),
    });
  });

  // --- Conflict Prediction Fallback (Phase 4 Readiness Gate + Production vs Demo Isolation) ---
  router.get('/conflict-prediction/forecast', (req: Request, res: Response) => {
    const horizon = Number(req.query.horizon_hours || 24);
    if (![24, 48, 72].includes(horizon)) {
      return res.status(422).json({ detail: 'horizon_hours must be one of 24, 48, or 72.' });
    }
    const dataMode = String(req.query.data_mode || 'production') === 'demo' ? 'demo' : 'production';
    const speciesFilter = String(req.query.species || '');
    const readiness = computeReadinessSummary();
    const nowIso = new Date().toISOString();

    const eligibleInc =
      dataMode === 'demo'
        ? store.incidents.filter((i) => Boolean(i.is_demo))
        : store.incidents.filter(
            (i) => !i.is_demo && (i.verification_status || 'PENDING') === 'VERIFIED' && i.gps_valid !== false
          );
    const eligibleSgt =
      dataMode === 'demo'
        ? store.sightings.filter((s) => Boolean(s.is_demo))
        : store.sightings.filter(
            (s) => !s.is_demo && (s.verification_status || 'PENDING') === 'VERIFIED' && s.gps_valid !== false
          );

    const demoExcluded =
      dataMode === 'production'
        ? store.incidents.filter((i) => i.is_demo).length + store.sightings.filter((s) => s.is_demo).length
        : 0;
    const pendingCount = readiness.pending_incidents + readiness.pending_sightings;
    const isSynthetic = dataMode === 'demo';
    const suppressAlerts = isSynthetic || !readiness.is_ready_for_production_analysis;

    const warningBanner = isSynthetic
      ? 'SYNTHETIC / DEMO MODE ACTIVE — Displaying isolated synthetic demonstration records only. Never treat demo forecasts as real Uttar Pradesh Forest Department intelligence.'
      : !readiness.is_ready_for_production_analysis
        ? `Production Data Readiness: ${readiness.readiness_status} (Quality Score ${readiness.data_quality_score}/100). High/Critical automated risk alerts are suppressed until verified Forest Department datasets satisfy minimum thresholds.`
        : null;

    const dataReadinessInfo = {
      data_mode: dataMode,
      is_synthetic_demo: isSynthetic,
      readiness_status: readiness.readiness_status,
      is_production_ready: readiness.is_ready_for_production_analysis,
      data_quality_score: readiness.data_quality_score,
      verified_incidents_used: readiness.verified_incidents,
      verified_sightings_used: readiness.verified_sightings,
      excluded_unverified_count: pendingCount,
      excluded_synthetic_count: demoExcluded,
      high_critical_alerts_suppressed: suppressAlerts,
      warning_message: warningBanner,
      blocking_reasons: readiness.blocking_reasons,
    };

    const filteredInc = eligibleInc.filter(
      (i) => !speciesFilter || speciesFilter === 'All' || i.species === speciesFilter
    );
    const filteredSgt = eligibleSgt.filter(
      (s) => !speciesFilter || speciesFilter === 'All' || s.species === speciesFilter
    );

    if (filteredInc.length === 0 && filteredSgt.length === 0) {
      return res.json({
        horizon_hours: horizon,
        prediction_timestamp: nowIso,
        scoring_version: 'wicps-heuristic-v1.0',
        is_heuristic_score: true,
        calibrated_probability_available: false,
        calibration_note:
          'Scores are explainable heuristic risk indices (0–100), not calibrated statistical probabilities.',
        weather_data_available: false,
        weather_note: 'No external meteorological feed is configured.',
        data_freshness: readiness.latest_data_update,
        empty_state_reason:
          dataMode === 'production'
            ? `No verified real-world Forest Department incidents or sightings are available for production forecasting (${demoExcluded} synthetic demo records excluded, ${pendingCount} pending verification).`
            : 'No synthetic demo records matched the active filters.',
        summary: {
          total_zones: 0,
          critical_zones: 0,
          high_zones: 0,
          medium_zones: 0,
          low_zones: 0,
          total_incidents_evaluated: 0,
          total_confirmed_sightings_evaluated: 0,
          total_provisional_sightings_evaluated: 0,
          deduplicated_signals_count: 0,
        },
        risk_zones: [],
        overlays: [],
        data_readiness: dataReadinessInfo,
      });
    }

    const horizonBonus = horizon === 72 ? 4 : horizon === 48 ? 2 : 0;
    const zones = (dataMode === 'demo' ? store.riskZones : [])
      .filter((rz) => !speciesFilter || speciesFilter === 'All' || rz.dominant_species === speciesFilter)
      .map((rz) => {
        const score = Math.min(100, Math.round((rz.risk_score || 55) + horizonBonus));
        const category = score >= 80 ? 'Critical' : score >= 62 ? 'High' : score >= 40 ? 'Medium' : 'Low';
        return {
          zone_id: `rz:${rz.id}`,
          zone_name: rz.name,
          zone_source: 'registered_risk_zone',
          area_precision_note: 'Registered division risk zone polygon (SYNTHETIC / DEMO sandbox).',
          district: rz.district,
          forest_range: rz.forest_range,
          dominant_species: rz.dominant_species,
          species_breakdown: { [rz.dominant_species]: 1 },
          horizon_hours: horizon,
          risk_score: score,
          risk_category: category,
          is_heuristic_score: true,
          calibrated_probability: null,
          provisional_only_capped: false,
          center_lat: rz.center_lat,
          center_lng: rz.center_lng,
          polygon_coordinates: rz.polygon_coordinates,
          contributing_factors: [
            {
              factor_key: 'historical_incidents',
              label: 'Historical Conflict Density',
              weight: 0.35,
              contribution_points: Math.round(score * 0.35),
              raw_value: `${filteredInc.length} demo incident(s)`,
              explanation: 'Synthetic demo historical incidents used only in isolated sandbox mode.',
            },
            {
              factor_key: 'recent_sightings',
              label: 'Recent Wildlife Sightings',
              weight: 0.3,
              contribution_points: Math.round(score * 0.3),
              raw_value: `${filteredSgt.length} demo sighting(s)`,
              explanation: 'Synthetic demo sighting signals within sandbox corridor.',
            },
            {
              factor_key: 'horizon_exposure',
              label: `${horizon}h Forecast Exposure`,
              weight: 0.2,
              contribution_points: Math.round(score * 0.2),
              raw_value: `${horizon}h window`,
              explanation: `Cumulative risk exposure across the ${horizon}-hour advisory horizon.`,
            },
          ],
          supporting_evidence: {
            historical_incidents_count: filteredInc.length,
            severe_incidents_count: filteredInc.filter((i) => i.severity === 'Critical' || i.severity === 'High').length,
            confirmed_sightings_count: filteredSgt.length,
            provisional_sightings_count: 0,
            nearby_villages_count: store.villages.length,
            nearest_village_name: rz.name,
            nearest_village_distance_km: 1.4 as number | null,
            kde_intensity: 0.62 as number | null,
            recent_incident_codes: filteredInc.slice(0, 4).map((i) => i.incident_code),
            recent_animal_codes: [],
          },
          data_freshness: nowIso,
          prediction_timestamp: nowIso,
          scoring_version: 'wicps-heuristic-v1.0',
        };
      });

    // If production mode has verified real records, build transparent grid estimate zones from real verified points
    if (dataMode === 'production' && zones.length === 0) {
      const grouped = new Map<string, { latSum: number; lngSum: number; count: number; district: string; range: string; species: string; incCount: number; sgtCount: number }>();
      for (const inc of filteredInc) {
        const key = `${inc.district}|${inc.forest_range}`;
        const cur = grouped.get(key) || {
          latSum: 0,
          lngSum: 0,
          count: 0,
          district: inc.district,
          range: inc.forest_range,
          species: inc.species,
          incCount: 0,
          sgtCount: 0,
        };
        cur.latSum += inc.latitude;
        cur.lngSum += inc.longitude;
        cur.count += 1;
        cur.incCount += 1;
        grouped.set(key, cur);
      }
      for (const sgt of filteredSgt) {
        const key = `${sgt.district}|${sgt.forest_range}`;
        const cur = grouped.get(key) || {
          latSum: 0,
          lngSum: 0,
          count: 0,
          district: sgt.district,
          range: sgt.forest_range,
          species: sgt.species,
          incCount: 0,
          sgtCount: 0,
        };
        cur.latSum += sgt.latitude;
        cur.lngSum += sgt.longitude;
        cur.count += 1;
        cur.sgtCount += 1;
        grouped.set(key, cur);
      }

      for (const [key, g] of grouped.entries()) {
        const lat = g.latSum / g.count;
        const lng = g.lngSum / g.count;
        const rawScore = Math.min(readiness.is_ready_for_production_analysis ? 85 : 58, 22 + g.incCount * 10 + g.sgtCount * 6 + horizonBonus);
        const category = rawScore >= 80 ? 'Critical' : rawScore >= 62 ? 'High' : rawScore >= 40 ? 'Medium' : 'Low';
        zones.push({
          zone_id: `grid:${crypto.createHash('md5').update(key).digest('hex').slice(0, 8)}`,
          zone_name: `${g.range} (${g.district})`,
          zone_source: 'spatial_grid_estimate',
          area_precision_note: 'Derived from verified real-world Forest Department GPS observations.',
          district: g.district,
          forest_range: g.range,
          dominant_species: g.species,
          species_breakdown: { [g.species]: g.count },
          horizon_hours: horizon,
          risk_score: rawScore,
          risk_category: category,
          is_heuristic_score: true,
          calibrated_probability: null,
          provisional_only_capped: false,
          center_lat: lat,
          center_lng: lng,
          polygon_coordinates: [
            [lat + 0.015, lng - 0.015],
            [lat + 0.015, lng + 0.015],
            [lat - 0.015, lng + 0.015],
            [lat - 0.015, lng - 0.015],
          ],
          contributing_factors: [
            {
              factor_key: 'verified_incidents',
              label: 'Verified Historical Incidents',
              weight: 0.45,
              contribution_points: Math.round(rawScore * 0.45),
              raw_value: `${g.incCount} verified`,
              explanation: 'Only officer-verified non-demo incidents contribute to production scoring.',
            },
            {
              factor_key: 'verified_sightings',
              label: 'Verified Wildlife Sightings',
              weight: 0.35,
              contribution_points: Math.round(rawScore * 0.35),
              raw_value: `${g.sgtCount} verified`,
              explanation: 'Only officer-verified non-demo sightings with valid GPS contribute.',
            },
          ],
          supporting_evidence: {
            historical_incidents_count: g.incCount,
            severe_incidents_count: 0,
            confirmed_sightings_count: g.sgtCount,
            provisional_sightings_count: 0,
            nearby_villages_count: 0,
            nearest_village_name: g.range,
            nearest_village_distance_km: null,
            kde_intensity: null,
            recent_incident_codes: [],
            recent_animal_codes: [],
          },
          data_freshness: readiness.latest_data_update,
          prediction_timestamp: nowIso,
          scoring_version: 'wicps-heuristic-v1.0',
        });
      }
    }

    const overlays = [
      ...filteredInc.slice(0, 60).map((i) => ({
        id: i.id,
        layer: 'historical_incident',
        species: i.species,
        latitude: i.latitude,
        longitude: i.longitude,
        timestamp: i.date_time,
        label: `${i.incident_code}: ${i.species} (${i.village})`,
        severity_or_status: i.severity,
        location_name: i.village,
      })),
      ...filteredSgt.slice(0, 60).map((s) => ({
        id: s.id,
        layer: 'confirmed_sighting',
        species: s.species,
        latitude: s.latitude,
        longitude: s.longitude,
        timestamp: s.timestamp,
        label: `${s.sighting_code}: ${s.species} (${s.location_name})`,
        severity_or_status: s.verification_status || 'VERIFIED',
        location_name: s.location_name,
      })),
    ];

    res.json({
      horizon_hours: horizon,
      prediction_timestamp: nowIso,
      scoring_version: 'wicps-heuristic-v1.0',
      is_heuristic_score: true,
      calibrated_probability_available: false,
      calibration_note:
        'Scores are explainable heuristic risk indices (0–100), not calibrated statistical probabilities.',
      weather_data_available: false,
      weather_note: 'No external meteorological feed is configured.',
      data_freshness: readiness.latest_data_update || nowIso,
      empty_state_reason: null,
      summary: {
        total_zones: zones.length,
        critical_zones: zones.filter((z) => z.risk_category === 'Critical').length,
        high_zones: zones.filter((z) => z.risk_category === 'High').length,
        medium_zones: zones.filter((z) => z.risk_category === 'Medium').length,
        low_zones: zones.filter((z) => z.risk_category === 'Low').length,
        total_incidents_evaluated: filteredInc.length,
        total_confirmed_sightings_evaluated: filteredSgt.length,
        total_provisional_sightings_evaluated: 0,
        deduplicated_signals_count: 0,
      },
      risk_zones: zones,
      overlays,
      data_readiness: dataReadinessInfo,
    });
  });

  router.get('/conflict-prediction/patrol-recommendations', (req: Request, res: Response) => {
    const horizon = Number(req.query.horizon_hours || 24);
    if (![24, 48, 72].includes(horizon)) {
      return res.status(422).json({ detail: 'horizon_hours must be one of 24, 48, or 72.' });
    }
    const nowIso = new Date().toISOString();
    res.json({
      horizon_hours: horizon,
      prediction_timestamp: nowIso,
      scoring_version: 'wicps-heuristic-v1.0',
      advisory_notice:
        'Advisory patrol recommendations only — never auto-dispatches patrols. Production recommendations require verified Forest Department datasets.',
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      total_pages: 1,
    });
  });

  return { router, computeReadinessSummary };
}
