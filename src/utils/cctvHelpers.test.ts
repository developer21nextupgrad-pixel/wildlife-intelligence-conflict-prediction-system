import test from 'node:test';
import assert from 'node:assert/strict';

import {
  CctvCameraFormValues,
  getCctvConnectionBadge,
  mapCctvCameraFromApi,
  mapCctvEventFromApi,
  validateCctvCameraForm,
} from './cctvHelpers';

const VALID_FORM: CctvCameraFormValues = {
  cameraCode: 'CCTV-BP-01',
  name: 'Mangala Corridor Cam 1',
  locationName: 'Mangala East Fence',
  forestRange: 'Bandipur',
  district: 'Chamarajanagar',
  villageId: '',
  latitude: '11.6643',
  longitude: '76.6291',
  rtspUrl: 'rtsp://10.24.1.15:554/stream1',
  streamUsername: 'ranger',
  streamPassword: 'secret',
  enabled: true,
  confidenceThreshold: '0.45',
  frameIntervalSeconds: '1.5',
  inputWidth: '640',
  detectionCooldownSeconds: '45',
  reconnectIntervalSeconds: '10',
  countryCode: 'IND',
};

test('validateCctvCameraForm accepts valid create and edit payloads', () => {
  assert.equal(validateCctvCameraForm(VALID_FORM, { isEdit: false }).valid, true);
  // Edit allows blank RTSP URL to keep existing encrypted stream
  assert.equal(
    validateCctvCameraForm({ ...VALID_FORM, rtspUrl: '' }, { isEdit: true }).valid,
    true
  );
});

test('validateCctvCameraForm rejects non-RTSP URLs, invalid coordinates, and out-of-range params', () => {
  assert.equal(
    validateCctvCameraForm({ ...VALID_FORM, rtspUrl: 'http://example.com/live' }, { isEdit: false })
      .valid,
    false
  );
  assert.equal(
    validateCctvCameraForm({ ...VALID_FORM, latitude: '95.0' }, { isEdit: false }).valid,
    false
  );
  assert.equal(
    validateCctvCameraForm({ ...VALID_FORM, confidenceThreshold: '1.5' }, { isEdit: false }).valid,
    false
  );
  assert.equal(
    validateCctvCameraForm({ ...VALID_FORM, frameIntervalSeconds: '0.1' }, { isEdit: false }).valid,
    false
  );
});

test('getCctvConnectionBadge maps statuses to clear labels', () => {
  assert.equal(getCctvConnectionBadge('online').label, 'Online');
  assert.equal(getCctvConnectionBadge('reconnecting').label, 'Reconnecting');
  assert.equal(getCctvConnectionBadge('error').label, 'Stream Error');
  assert.equal(getCctvConnectionBadge('offline').label, 'Offline');
});

test('mapCctvCameraFromApi and mapCctvEventFromApi map snake_case DTOs cleanly', () => {
  const cam = mapCctvCameraFromApi(
    {
      id: 'cam-1',
      camera_code: 'CCTV-BP-01',
      name: 'Mangala Gate',
      location_name: 'Mangala East',
      forest_range: 'Bandipur',
      district: 'Chamarajanagar',
      latitude: 11.664,
      longitude: 76.629,
      stream_protocol: 'rtsp',
      masked_stream_hint: 'rtsp://[protected-camera]:554/stream1',
      has_credentials: true,
      enabled: true,
      monitoring_desired: true,
      connection_status: 'online',
      worker_status: 'running',
      worker_alive: true,
      confidence_threshold: 0.45,
      frame_interval_seconds: 1.5,
      input_width: 640,
      detection_cooldown_seconds: 45,
      reconnect_interval_seconds: 10,
      total_detections_count: 7,
      active_tracks_count: 1,
      frames_processed: 42,
      frames_dropped: 2,
      reconnect_attempts: 0,
      preview_url: '/api/v1/cctv/cameras/cam-1/preview.jpg',
      stream_url: '/api/v1/cctv/cameras/cam-1/stream',
      created_at: '2026-12-06T12:00:00Z',
      updated_at: '2026-12-06T12:05:00Z',
    },
    '/api/v1'
  );
  assert.equal(cam.cameraCode, 'CCTV-BP-01');
  assert.equal(cam.workerAlive, true);
  assert.equal(cam.previewUrl, '/api/v1/cctv/cameras/cam-1/preview.jpg');

  const ev = mapCctvEventFromApi(
    {
      id: 'ev-1',
      cctv_camera_id: 'cam-1',
      camera_code: 'CCTV-BP-01',
      camera_name: 'Mangala Gate',
      track_id: 3,
      category: 'animal',
      species_label: 'Asian Elephant',
      detector_confidence: 0.95,
      species_confidence: 0.91,
      detected_at: '2026-12-06T12:04:00Z',
      latitude: 11.664,
      longitude: 76.629,
      location_name: 'Mangala East',
      forest_range: 'Bandipur',
      snapshot_url: '/api/v1/cctv/events/ev-1/snapshot',
      crop_image_url: '/api/v1/cctv/events/ev-1/crop',
      generated_sighting_id: 'sight-1',
      generated_alert_ids: ['alert-1'],
      alert_triggered: true,
      created_at: '2026-12-06T12:04:01Z',
    },
    '/api/v1'
  );
  assert.equal(ev.trackId, 3);
  assert.equal(ev.alertTriggered, true);
  assert.equal(ev.snapshotUrl, '/api/v1/cctv/events/ev-1/snapshot');
  assert.equal(ev.cropImageUrl, '/api/v1/cctv/events/ev-1/crop');
});
