import test from 'node:test';
import assert from 'node:assert/strict';

import {
  canCancelVideoJob,
  canRetryVideoJob,
  formatProcessingStageLabel,
  formatVideoDuration,
  formatVideoFileSize,
  formatVideoTimestamp,
  getVideoStatusBadge,
  isActiveVideoJobStatus,
  isTerminalVideoJobStatus,
  mapVideoJobFromApi,
  mapVideoStatusFromApi,
  resolveVideoApiMediaUrl,
  shouldPollVideoJob,
  validateVideoUploadFile,
} from './videoDetectionHelpers';

test('validateVideoUploadFile accepts MP4, MOV, and AVI within size cap', () => {
  assert.equal(
    validateVideoUploadFile({ name: 'bandipur.mp4', size: 1024 * 500, type: 'video/mp4' }).valid,
    true
  );
  assert.equal(
    validateVideoUploadFile({ name: 'corridor.MOV', size: 1024 * 800, type: 'video/quicktime' })
      .valid,
    true
  );
  assert.equal(
    validateVideoUploadFile({ name: 'trap_01.avi', size: 1024 * 100, type: 'video/x-msvideo' })
      .valid,
    true
  );
});

test('validateVideoUploadFile rejects unsupported extensions, wrong MIME, empty, and oversized files', () => {
  assert.equal(
    validateVideoUploadFile({ name: 'photo.jpg', size: 5000, type: 'image/jpeg' }).valid,
    false
  );
  assert.equal(
    validateVideoUploadFile({ name: 'clip.mp4', size: 5000, type: 'text/plain' }).valid,
    false
  );
  assert.equal(
    validateVideoUploadFile({ name: 'empty.mp4', size: 0, type: 'video/mp4' }).valid,
    false
  );
  assert.equal(
    validateVideoUploadFile({ name: 'huge.mp4', size: 150 * 1024 * 1024, type: 'video/mp4' }).valid,
    false
  );
});

test('time and file size formatters format cleanly', () => {
  assert.equal(formatVideoDuration(0), '0:00');
  assert.equal(formatVideoDuration(65.4), '1:05');
  assert.equal(formatVideoDuration(3661), '1:01:01');
  assert.equal(formatVideoTimestamp(12.37), '00:12.3');
  assert.equal(formatVideoTimestamp(125.92), '02:05.9');
  assert.equal(formatVideoFileSize(512), '512 B');
  assert.equal(formatVideoFileSize(2048), '2.0 KB');
  assert.equal(formatVideoFileSize(5 * 1024 * 1024), '5.00 MB');
});

test('stage labels, status badges, polling rules, and media URLs resolve accurately', () => {
  assert.match(formatProcessingStageLabel('extracting_and_detecting'), /ByteTrack/i);
  assert.match(formatProcessingStageLabel('rendering_annotated_video'), /Rendering annotated/i);
  assert.match(formatProcessingStageLabel('uploading_output'), /Uploading validated/i);
  assert.match(formatProcessingStageLabel('cancel_requested'), /Stopping active/i);
  assert.equal(getVideoStatusBadge('completed').label, 'Completed');
  assert.equal(getVideoStatusBadge('failed').label, 'Failed');
  assert.equal(getVideoStatusBadge('cancel_requested').label, 'Cancelling...');
  assert.equal(getVideoStatusBadge('cancelled').label, 'Cancelled');

  assert.equal(isActiveVideoJobStatus('queued'), true);
  assert.equal(isActiveVideoJobStatus('processing'), true);
  assert.equal(isActiveVideoJobStatus('cancel_requested'), true);
  assert.equal(isActiveVideoJobStatus('cancelled'), false);
  assert.equal(isActiveVideoJobStatus('completed'), false);
  assert.equal(isActiveVideoJobStatus('failed'), false);

  assert.equal(isTerminalVideoJobStatus('completed'), true);
  assert.equal(isTerminalVideoJobStatus('failed'), true);
  assert.equal(isTerminalVideoJobStatus('cancelled'), true);
  assert.equal(isTerminalVideoJobStatus('cancel_requested'), false);

  // Polling stays active during cancel_requested until backend confirms cancelled, then stops
  assert.equal(shouldPollVideoJob('queued'), true);
  assert.equal(shouldPollVideoJob('processing'), true);
  assert.equal(shouldPollVideoJob('cancel_requested'), true);
  assert.equal(shouldPollVideoJob('cancelled'), false);
  assert.equal(shouldPollVideoJob('completed'), false);
  assert.equal(shouldPollVideoJob('failed'), false);

  assert.equal(canCancelVideoJob({ status: 'queued', canCancel: true }), true);
  assert.equal(canCancelVideoJob({ status: 'processing', canCancel: true }), true);
  assert.equal(canCancelVideoJob({ status: 'cancel_requested', canCancel: true }), false);
  assert.equal(canCancelVideoJob({ status: 'completed', canCancel: true }), false);
  assert.equal(canCancelVideoJob({ status: 'processing', canCancel: false }), false);

  assert.equal(canRetryVideoJob({ status: 'failed', canRetry: true }), true);
  assert.equal(canRetryVideoJob({ status: 'cancelled', canRetry: true }), true);
  assert.equal(canRetryVideoJob({ status: 'processing', canRetry: true }), false);
  assert.equal(canRetryVideoJob({ status: 'completed', canRetry: true }), false);
  assert.equal(canRetryVideoJob({ status: 'cancelled', canRetry: false }), false);

  assert.equal(
    resolveVideoApiMediaUrl(
      '/api/v1/detections/videos/123/video?variant=processed',
      'https://api.wicps.example/api/v1'
    ),
    'https://api.wicps.example/api/v1/detections/videos/123/video?variant=processed'
  );
  assert.equal(
    resolveVideoApiMediaUrl('/api/v1/detections/videos/123/thumbnail', '/api/v1'),
    '/api/v1/detections/videos/123/thumbnail'
  );
});

test('mapVideoStatusFromApi maps cancellation, heartbeat, and execution attempt metadata', () => {
  const mapped = mapVideoStatusFromApi(
    {
      id: 'job-cancel-1',
      status: 'cancelled',
      progress_percent: 78,
      current_stage: 'cancelled',
      frames_processed: 12,
      sampled_frames_count: 12,
      unique_tracks_count: 1,
      unique_animals_count: 1,
      total_detection_events: 4,
      processing_duration_ms: 9100,
      processed_video_ready: false,
      cancellation_requested_at: '2026-12-15T01:00:00Z',
      cancelled_at: '2026-12-15T01:00:02Z',
      cancellation_reason: 'Cancelled by user',
      last_heartbeat_at: '2026-12-15T01:00:02Z',
      last_progress_at: '2026-12-15T00:59:58Z',
      execution_attempt: 2,
      can_cancel: false,
      can_retry: true,
      updated_at: '2026-12-15T01:00:02Z',
    },
    '/api/v1'
  );

  assert.equal(mapped.status, 'cancelled');
  assert.equal(mapped.cancelledAt, '2026-12-15T01:00:02Z');
  assert.equal(mapped.cancellationReason, 'Cancelled by user');
  assert.equal(mapped.executionAttempt, 2);
  assert.equal(mapped.canCancel, false);
  assert.equal(mapped.canRetry, true);
});

test('mapVideoJobFromApi maps snake_case backend response to typed VideoDetectionJob', () => {
  const mapped = mapVideoJobFromApi(
    {
      id: 'job-1',
      source_filename: 'elephants.mp4',
      content_type: 'video/mp4',
      file_size_bytes: 1048576,
      storage_backend: 'filesystem',
      source_video_url: '/api/v1/detections/videos/job-1/video?variant=source',
      processed_video_ready: true,
      processed_video_url: '/api/v1/detections/videos/job-1/video?variant=processed',
      thumbnail_url: '/api/v1/detections/videos/job-1/thumbnail',
      duration_seconds: 10.5,
      source_fps: 24,
      width: 1280,
      height: 720,
      total_frames: 252,
      sample_fps: 2,
      sampled_frames_count: 21,
      frames_processed: 21,
      status: 'completed',
      progress_percent: 100,
      current_stage: 'completed',
      execution_attempt: 1,
      processing_duration_ms: 4200,
      total_detection_events: 12,
      unique_tracks_count: 2,
      unique_animals_count: 2,
      primary_species: 'Asian Elephant',
      primary_confidence: 0.94,
      species_summary: [
        {
          species_label: 'Asian Elephant',
          common_name: 'Asian Elephant',
          scientific_name: 'Elephas maximus',
          unique_count: 2,
          total_appearances: 12,
          avg_confidence: 0.91,
          max_confidence: 0.94,
          first_seen_seconds: 0.5,
          last_seen_seconds: 9.5,
          track_ids: [1, 2],
        },
      ],
      tracks_summary: [
        {
          track_id: 1,
          category: 'animal',
          species_label: 'Asian Elephant',
          first_seen_seconds: 0.5,
          last_seen_seconds: 9.5,
          duration_seconds: 9.0,
          frame_count: 8,
          avg_confidence: 0.92,
          max_confidence: 0.94,
          best_frame_index: 24,
          best_timestamp_seconds: 1.0,
        },
      ],
      events: [
        {
          id: 'ev-1',
          job_id: 'job-1',
          track_id: 1,
          frame_index: 12,
          timestamp_seconds: 0.5,
          category: 'animal',
          species_label: 'Asian Elephant',
          detector_confidence: 0.96,
          species_confidence: 0.93,
          bbox: {
            xmin: 0.1,
            ymin: 0.2,
            width: 0.3,
            height: 0.4,
            pixel_xmin: 128,
            pixel_ymin: 144,
            pixel_width: 384,
            pixel_height: 288,
          },
          is_track_first_seen: true,
        },
      ],
      detector_model: 'MegaDetector v5a',
      classifier_model: 'Google SpeciesNet',
      tracker_name: 'ByteTrack (constant-velocity IoU + Hungarian)',
      can_cancel: false,
      can_retry: false,
      can_delete: true,
      is_deleted: false,
      created_at: '2026-12-06T12:00:00Z',
      updated_at: '2026-12-06T12:00:05Z',
    },
    '/api/v1'
  );

  assert.equal(mapped.id, 'job-1');
  assert.equal(mapped.uniqueAnimalsCount, 2);
  assert.equal(mapped.speciesSummary.length, 1);
  assert.deepEqual(mapped.speciesSummary[0].trackIds, [1, 2]);
  assert.equal(mapped.tracksSummary[0].bestTimestampSeconds, 1.0);
  assert.equal(mapped.events[0].isTrackFirstSeen, true);
  assert.equal(mapped.executionAttempt, 1);
  assert.equal(mapped.canCancel, false);
  assert.equal(mapped.canRetry, false);
  assert.equal(mapped.canDelete, true);
});
