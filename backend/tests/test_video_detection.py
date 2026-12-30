"""Comprehensive backend tests for Phase 1 Uploaded Video-Based Animal Detection.

Covers:
- Video validation (extension, magic bytes, empty/corrupted, max size, max duration, invalid sample_fps)
- Video upload & metadata extraction (duration, FPS, resolution, sampled frames, idempotency)
- Configurable frame sampling & bounded micro-batch inference reusing AnimalDetectionPipeline
- ByteTrack two-stage tracking & deduplication (no double-counting across frames, low-conf occlusion recovery)
- Background worker processing status progression & non-blocking 202 Accepted response
- Timestamp-wise detection events retrieval & species/track_id filtering
- Processed annotated video streaming & HTTP Range 206 Partial Content + thumbnail retrieval
- API authentication (401) & RBAC delete authorization (403 for non-owner operator, 200 for owner/admin)
- Failure handling & job retry endpoint
- Backward-compatible Alembic migration 0008 upgrade/downgrade on SQLite
"""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
import time
from typing import Any
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import cv2
from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.api.routes import video_detections as video_routes
from app.core.config import get_settings
from app.core.database import Base, get_db
from app.main import create_application
from app.services.storage import FilesystemObjectStorage, get_storage_backend
from app.services.video_detection import (
    VideoDetectionWorkerManager,
    compute_sampled_frame_indices,
    process_video_detection_job,
    validate_and_probe_video_file,
)
from app.services.video_tracker import ByteTrackWildlifeTracker
from tests.conftest import auth_headers, make_test_settings


def _create_synthetic_video_bytes(
    tmp_dir: Path,
    *,
    filename: str = "wildlife_clip.mp4",
    width: int = 320,
    height: int = 240,
    fps: float = 10.0,
    num_frames: int = 20,
) -> bytes:
    """Generates a valid synthetic MP4 or AVI video with moving bright wildlife-like rectangles."""
    ext = Path(filename).suffix.lower()
    out_path = tmp_dir / filename
    fourcc_str = "MJPG" if ext == ".avi" else "mp4v"
    writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*fourcc_str), fps, (width, height))
    assert writer.isOpened(), f"Failed to create synthetic video {filename}"
    try:
        for i in range(num_frames):
            frame = np.full((height, width, 3), (24, 48, 32), dtype=np.uint8)
            # Moving blob 1 (simulating Asian Elephant moving right)
            x1 = 20 + i * 5
            cv2.rectangle(frame, (x1, 70), (x1 + 70, 150), (190, 210, 220), -1)
            # Moving blob 2 (simulating Indian Leopard in frames 4..18)
            if 4 <= i <= 18:
                x2 = 220 - (i - 4) * 4
                cv2.rectangle(frame, (x2, 140), (x2 + 50, 195), (40, 180, 235), -1)
            writer.write(frame)
    finally:
        writer.release()

    data = out_path.read_bytes()
    assert len(data) > 256
    return data


class FakeVideoAnimalPipeline:
    """Deterministic fake matching AnimalDetectionPipeline.analyze_image_batch() contract."""

    detector_model_name = "MegaDetector v5a (test)"
    classifier_model_name = "SpeciesNet v4.0.3a (test)"

    def __init__(self, *, fail_on_call: bool = False) -> None:
        self.fail_on_call = fail_on_call
        self.batch_sizes: list[int] = []
        self.total_frames_seen = 0

    def analyze_image_batch(
        self,
        items: list[tuple[str, Any]],
        *,
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> list[dict[str, Any]]:
        if self.fail_on_call:
            raise RuntimeError("Simulated inference crash for failure handling test")

        self.batch_sizes.append(len(items))
        outputs: list[dict[str, Any]] = []
        for idx_in_batch, (image_key, pil_img) in enumerate(items):
            self.total_frames_seen += 1
            w, h = pil_img.size
            # Parse frame index from image_key "...#frame=N"
            frame_num = 0
            if "#frame=" in image_key:
                try:
                    frame_num = int(image_key.split("#frame=")[-1])
                except ValueError:
                    frame_num = idx_in_batch

            shift_x = min(0.45, 0.08 + frame_num * 0.015)
            dets: list[dict[str, Any]] = [
                {
                    "index": 1,
                    "category": "animal",
                    # Simulate one low-confidence occlusion dip on frame 10 (ByteTrack Stage 2 recovery!)
                    "detector_confidence": 0.31 if frame_num == 10 else 0.91,
                    "bbox": {
                        "xmin": round(shift_x, 4),
                        "ymin": 0.28,
                        "width": 0.24,
                        "height": 0.34,
                        "pixel_xmin": int(round(shift_x * w)),
                        "pixel_ymin": int(round(0.28 * h)),
                        "pixel_width": int(round(0.24 * w)),
                        "pixel_height": int(round(0.34 * h)),
                    },
                    "species_label": "Asian Elephant",
                    "common_name": "Asian Elephant",
                    "scientific_name": "Elephas maximus",
                    "taxonomic_level": "species",
                    "species_confidence": 0.93 if frame_num != 10 else 0.62,
                    "needs_review": False,
                }
            ]
            if frame_num >= 5:
                shift_x2 = max(0.42, 0.72 - (frame_num - 5) * 0.012)
                dets.append(
                    {
                        "index": 2,
                        "category": "animal",
                        "detector_confidence": 0.87,
                        "bbox": {
                            "xmin": round(shift_x2, 4),
                            "ymin": 0.56,
                            "width": 0.18,
                            "height": 0.25,
                            "pixel_xmin": int(round(shift_x2 * w)),
                            "pixel_ymin": int(round(0.56 * h)),
                            "pixel_width": int(round(0.18 * w)),
                            "pixel_height": int(round(0.25 * h)),
                        },
                        "species_label": "Indian Leopard",
                        "common_name": "Indian Leopard",
                        "scientific_name": "Panthera pardus",
                        "taxonomic_level": "species",
                        "species_confidence": 0.88,
                        "needs_review": False,
                    }
                )
            outputs.append(
                {
                    "processing_status": "completed",
                    "detection_count": len(dets),
                    "animal_count": len(dets),
                    "detector_model": self.detector_model_name,
                    "classifier_model": self.classifier_model_name,
                    "detections": dets,
                }
            )
        return outputs


class ImmediateTestWorker(VideoDetectionWorkerManager):
    """Runs background jobs synchronously in tests so assertions are deterministic and race-free."""

    def __init__(self, session_factory) -> None:
        super().__init__(max_workers=1)
        self._test_session_factory = session_factory

    def submit_job(
        self,
        job_id: uuid.UUID,
        *,
        session_factory=None,
        settings=None,
        storage=None,
        pipeline=None,
        expected_attempt: int | None = None,
    ) -> Future:
        fut: Future = Future()
        process_video_detection_job(
            job_id,
            session_factory=self._test_session_factory,
            settings=settings,
            storage=storage,
            pipeline=pipeline,
            expected_attempt=expected_attempt,
        )
        fut.set_result(None)
        return fut


@pytest.fixture()
def video_test_env(tmp_path: Path):
    db_file = tmp_path / "video_detection_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    storage = FilesystemObjectStorage(tmp_path / "storage")
    pipeline = FakeVideoAnimalPipeline()
    worker = ImmediateTestWorker(session_factory)
    settings = make_test_settings(
        video_detection_max_upload_mb=20,
        video_detection_default_sample_fps=2.0,
        video_detection_max_sample_fps=5.0,
        video_detection_max_duration_seconds=30.0,
        video_detection_max_sampled_frames=20,
        video_detection_batch_size=3,
        video_detection_max_workers=1,
        megadescriptor_enabled=False,
    )
    app = create_application(settings)

    def _override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_storage_backend] = lambda: storage
    app.dependency_overrides[video_routes._get_pipeline_dep] = lambda: pipeline
    app.dependency_overrides[video_routes._get_worker_dep] = lambda: worker

    yield {
        "app": app,
        "settings": settings,
        "storage": storage,
        "pipeline": pipeline,
        "worker": worker,
        "session_factory": session_factory,
        "tmp_path": tmp_path,
    }
    engine.dispose()


def test_frame_sampling_and_bytetrack_deduplication_unit() -> None:
    # Frame sampling skips intermediate frames and respects max_sampled_frames cap
    sampled = compute_sampled_frame_indices(
        total_frames=300,
        source_fps=30.0,
        sample_fps=2.0,
        max_sampled_frames=100,
    )
    assert len(sampled) == 20  # 10s * 2fps
    assert sampled[0] == 0
    assert sampled[1] == 15

    capped = compute_sampled_frame_indices(
        total_frames=1800,
        source_fps=30.0,
        sample_fps=5.0,
        max_sampled_frames=30,
    )
    assert len(capped) <= 30

    # ByteTrack unit test: 1 elephant moving across 5 frames (with 1 low-confidence occlusion dip)
    # + 1 leopard in frames 2..4 => MUST produce exactly 2 unique tracks (never 8!)
    tracker = ByteTrackWildlifeTracker(
        high_conf_threshold=0.45,
        low_conf_threshold=0.20,
        iou_threshold=0.25,
        max_lost_seconds=2.5,
    )
    all_events = []
    for i in range(5):
        dets = [
            {
                "category": "animal",
                "detector_confidence": 0.28 if i == 2 else 0.90,
                "species_confidence": 0.65 if i == 2 else 0.92,
                "species_label": "Asian Elephant",
                "common_name": "Asian Elephant",
                "scientific_name": "Elephas maximus",
                "needs_review": False,
                "bbox": {
                    "xmin": 0.10 + i * 0.03,
                    "ymin": 0.25,
                    "width": 0.25,
                    "height": 0.35,
                    "pixel_xmin": 32,
                    "pixel_ymin": 60,
                    "pixel_width": 80,
                    "pixel_height": 84,
                },
            }
        ]
        if i >= 2:
            dets.append(
                {
                    "category": "animal",
                    "detector_confidence": 0.86,
                    "species_confidence": 0.89,
                    "species_label": "Indian Leopard",
                    "common_name": "Indian Leopard",
                    "scientific_name": "Panthera pardus",
                    "needs_review": False,
                    "bbox": {
                        "xmin": 0.65 - (i - 2) * 0.02,
                        "ymin": 0.55,
                        "width": 0.18,
                        "height": 0.24,
                        "pixel_xmin": 200,
                        "pixel_ymin": 130,
                        "pixel_width": 58,
                        "pixel_height": 58,
                    },
                }
            )
        all_events.extend(tracker.update(frame_index=i * 5, timestamp_seconds=i * 0.5, detections=dets))

    tracks_summary, species_summary = tracker.finalize()
    assert len(all_events) == 8  # 5 elephant frames + 3 leopard frames
    assert len(tracks_summary) == 2  # Deduplicated to 2 unique tracked animals!
    by_species = {s["species_label"]: s for s in species_summary}
    assert by_species["Asian Elephant"]["unique_count"] == 1
    assert by_species["Asian Elephant"]["total_appearances"] == 5
    assert by_species["Indian Leopard"]["unique_count"] == 1
    assert by_species["Indian Leopard"]["total_appearances"] == 3


def test_bytetrack_rejects_species_conflict_for_same_bbox() -> None:
    tracker = ByteTrackWildlifeTracker(
        high_conf_threshold=0.45,
        low_conf_threshold=0.20,
        iou_threshold=0.25,
        max_lost_seconds=2.5,
    )
    bbox = {"xmin": 0.2, "ymin": 0.2, "width": 0.3, "height": 0.4,
             "pixel_xmin": 64, "pixel_ymin": 48, "pixel_width": 96, "pixel_height": 128}

    first = tracker.update(
        frame_index=1,
        timestamp_seconds=0.1,
        detections=[{"category": "animal", "detector_confidence": 0.95,
                     "species_confidence": 0.99, "species_label": "Red Fox",
                     "common_name": "Red Fox", "scientific_name": "Vulpes vulpes",
                     "needs_review": False, "bbox": bbox}],
    )
    second = tracker.update(
        frame_index=2,
        timestamp_seconds=0.2,
        detections=[{"category": "animal", "detector_confidence": 0.95,
                     "species_confidence": 0.99, "species_label": "Red Deer",
                     "common_name": "Red Deer", "scientific_name": "Cervus elaphus",
                     "needs_review": False, "bbox": bbox}],
    )

    assert first[0].track_id == 1
    assert second[0].track_id == 2


def test_video_endpoints_require_authentication(video_test_env) -> None:
    app = video_test_env["app"]
    fake_id = uuid.uuid4()
    with TestClient(app) as tc:
        assert tc.get("/api/v1/detections/videos").status_code == 401
        assert tc.get(f"/api/v1/detections/videos/{fake_id}").status_code == 401
        assert tc.get(f"/api/v1/detections/videos/{fake_id}/status").status_code == 401
        assert tc.get(f"/api/v1/detections/videos/{fake_id}/events").status_code == 401
        assert tc.get(f"/api/v1/detections/videos/{fake_id}/video").status_code == 401
        assert tc.post(f"/api/v1/detections/videos/{fake_id}/retry").status_code == 401
        assert tc.delete(f"/api/v1/detections/videos/{fake_id}").status_code == 401
        assert (
            tc.post(
                "/api/v1/detections/videos/upload",
                files={"file": ("clip.mp4", b"fake", "video/mp4")},
            ).status_code
            == 401
        )


def test_video_validation_rejects_bad_formats_magic_corrupt_and_duration(video_test_env) -> None:
    app = video_test_env["app"]
    settings = video_test_env["settings"]
    tmp_path: Path = video_test_env["tmp_path"]
    headers = auth_headers(settings, role="operator")

    with TestClient(app) as tc:
        # 1. Unsupported extension -> 415
        r_ext = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("notes.txt", b"hello world", "text/plain")},
            headers=headers,
        )
        assert r_ext.status_code == 415

        # 2. Fake MP4 (invalid magic bytes) -> 415
        r_magic = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("spoof.mp4", b"NOT_A_REAL_MP4_CONTAINER_HEADER", "video/mp4")},
            headers=headers,
        )
        assert r_magic.status_code == 415

        # 3. Corrupted MP4 (valid ftyp magic bytes, unreadable body) -> 422
        r_corrupt = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("broken.mp4", b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00corrupt", "video/mp4")},
            headers=headers,
        )
        assert r_corrupt.status_code == 422

        # 4. Invalid sample_fps -> 422
        valid_mp4 = _create_synthetic_video_bytes(tmp_path, filename="valid_for_fps.mp4", num_frames=10)
        r_fps = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("valid_for_fps.mp4", valid_mp4, "video/mp4")},
            data={"sample_fps": "99"},
            headers=headers,
        )
        assert r_fps.status_code == 422

    # 5. Duration limit check directly via probe helper
    long_video_path = tmp_path / "too_long.mp4"
    long_video_path.write_bytes(
        _create_synthetic_video_bytes(tmp_path, filename="long_src.mp4", fps=10.0, num_frames=40)
    )
    with pytest.raises(ValueError, match="duration"):
        validate_and_probe_video_file(
            long_video_path,
            "too_long.mp4",
            sample_fps=2.0,
            max_upload_mb=20,
            max_duration_seconds=2.0,
            max_sampled_frames=20,
        )


def test_video_upload_full_pipeline_tracking_streaming_and_rbac(video_test_env) -> None:
    app = video_test_env["app"]
    settings = video_test_env["settings"]
    pipeline: FakeVideoAnimalPipeline = video_test_env["pipeline"]
    tmp_path: Path = video_test_env["tmp_path"]

    owner_id = str(uuid.uuid4())
    other_operator_id = str(uuid.uuid4())
    owner_headers = auth_headers(settings, role="operator", subject=owner_id, email="ranger1@wicps.gov")
    other_headers = auth_headers(settings, role="operator", subject=other_operator_id, email="ranger2@wicps.gov")
    admin_headers = auth_headers(settings, role="admin", subject=str(uuid.uuid4()), email="admin@wicps.gov")

    mp4_bytes = _create_synthetic_video_bytes(
        tmp_path,
        filename="bandipur_elephants.mp4",
        width=320,
        height=240,
        fps=10.0,
        num_frames=20,
    )

    with TestClient(app) as tc:
        # Upload valid MP4 -> 202 Accepted
        upload_resp = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("bandipur_elephants.mp4", mp4_bytes, "video/mp4")},
            data={"sample_fps": "2.0", "country_code": "IND", "location_name": "Hediyala Waterhole"},
            headers={**owner_headers, "Idempotency-Key": "vid-idem-001"},
        )
        assert upload_resp.status_code == 202, upload_resp.text
        job = upload_resp.json()
        job_id = job["id"]
        assert job["width"] == 320
        assert job["height"] == 240
        assert job["source_fps"] == pytest.approx(10.0, abs=0.5)
        assert job["duration_seconds"] == pytest.approx(2.0, abs=0.2)
        assert job["sampled_frames_count"] == 4  # 20 frames @ 10fps, sampled @ 2fps => 4 frames

        # Verify bounded batch inference was used (batch_size=3 -> batches of [3, 1])
        assert pipeline.batch_sizes == [3, 1]

        # Idempotent retry with same Idempotency-Key returns 200 with same job_id
        dup_resp = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("bandipur_elephants.mp4", mp4_bytes, "video/mp4")},
            headers={**owner_headers, "Idempotency-Key": "vid-idem-001"},
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["id"] == job_id

        # Check status endpoint -> completed
        status_resp = tc.get(f"/api/v1/detections/videos/{job_id}/status", headers=owner_headers)
        assert status_resp.status_code == 200
        st = status_resp.json()
        assert st["status"] == "completed"
        assert st["progress_percent"] == 100
        assert st["frames_processed"] == 4
        assert st["unique_animals_count"] == 2  # 1 Elephant + 1 Leopard (deduplicated across 4 frames!)
        assert st["processed_video_ready"] is True
        assert st["processed_video_url"] == f"/api/v1/detections/videos/{job_id}/video?variant=processed"

        # Check full job detail + species summary + tracks summary + events
        detail_resp = tc.get(f"/api/v1/detections/videos/{job_id}", headers=owner_headers)
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["unique_animals_count"] == 2
        assert detail["total_detection_events"] == 7  # 4 elephant + 3 leopard frames (frames 5,10,15)
        species_map = {s["species_label"]: s for s in detail["species_summary"]}
        assert species_map["Asian Elephant"]["unique_count"] == 1
        assert species_map["Asian Elephant"]["total_appearances"] == 4
        assert species_map["Indian Leopard"]["unique_count"] == 1
        assert species_map["Indian Leopard"]["total_appearances"] == 3
        assert len(detail["tracks_summary"]) == 2
        assert len(detail["events"]) == 7

        # Filter events by species & track_id
        ev_resp = tc.get(
            f"/api/v1/detections/videos/{job_id}/events",
            params={"species": "Leopard"},
            headers=owner_headers,
        )
        assert ev_resp.status_code == 200
        ev_body = ev_resp.json()
        assert ev_body["total"] == 3
        assert all(item["species_label"] == "Indian Leopard" for item in ev_body["items"])

        # Stream processed video (full + HTTP Range 206 Partial Content)
        full_vid = tc.get(
            f"/api/v1/detections/videos/{job_id}/video",
            params={"variant": "processed"},
            headers=owner_headers,
        )
        assert full_vid.status_code == 200
        assert full_vid.headers["content-type"].startswith("video/mp4")
        assert full_vid.headers.get("accept-ranges") == "bytes"
        assert len(full_vid.content) > 512

        range_vid = tc.get(
            f"/api/v1/detections/videos/{job_id}/video",
            params={"variant": "processed"},
            headers={**owner_headers, "Range": "bytes=0-511"},
        )
        assert range_vid.status_code == 206
        assert len(range_vid.content) == 512
        assert range_vid.headers["content-range"].startswith("bytes 0-511/")

        # Thumbnail endpoint returns valid JPEG
        thumb = tc.get(f"/api/v1/detections/videos/{job_id}/thumbnail", headers=owner_headers)
        assert thumb.status_code == 200
        assert thumb.headers["content-type"].startswith("image/jpeg")
        assert thumb.content[:2] == b"\xff\xd8"

        # List endpoint includes the job and preserves existing photo detections route
        list_resp = tc.get("/api/v1/detections/videos", headers=owner_headers)
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1

        photo_list_resp = tc.get("/api/v1/detections", headers=owner_headers)
        assert photo_list_resp.status_code == 200

        # RBAC: non-owner operator cannot delete (403)
        del_forbidden = tc.delete(f"/api/v1/detections/videos/{job_id}", headers=other_headers)
        assert del_forbidden.status_code == 403

        # Admin (or owner) can delete and cleans stored video/thumbnail artifacts
        del_ok = tc.delete(f"/api/v1/detections/videos/{job_id}", headers=admin_headers)
        assert del_ok.status_code == 200
        assert del_ok.json()["status"] == "archived"
        assert del_ok.json()["storage_objects_cleaned"] >= 2
        assert tc.get(f"/api/v1/detections/videos/{job_id}", headers=admin_headers).status_code == 404


def test_video_failure_handling_and_retry_recovery_and_avi_support(video_test_env) -> None:
    app = video_test_env["app"]
    settings = video_test_env["settings"]
    pipeline: FakeVideoAnimalPipeline = video_test_env["pipeline"]
    tmp_path: Path = video_test_env["tmp_path"]
    headers = auth_headers(settings, role="operator")

    # Simulate inference failure on first run with an AVI video
    pipeline.fail_on_call = True
    avi_bytes = _create_synthetic_video_bytes(
        tmp_path,
        filename="camera_trap.avi",
        width=240,
        height=180,
        fps=10.0,
        num_frames=10,
    )

    with TestClient(app) as tc:
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("camera_trap.avi", avi_bytes, "video/x-msvideo")},
            headers=headers,
        )
        assert up.status_code == 202
        job_id = up.json()["id"]

        st_failed = tc.get(f"/api/v1/detections/videos/{job_id}/status", headers=headers)
        assert st_failed.status_code == 200
        assert st_failed.json()["status"] == "failed"
        assert "Simulated inference crash" in (st_failed.json()["error_message"] or "")

        # Now recover pipeline and call /retry
        pipeline.fail_on_call = False
        retry_resp = tc.post(f"/api/v1/detections/videos/{job_id}/retry", headers=headers)
        assert retry_resp.status_code == 202

        st_ok = tc.get(f"/api/v1/detections/videos/{job_id}/status", headers=headers)
        assert st_ok.status_code == 200
        assert st_ok.json()["status"] == "completed"
        assert st_ok.json()["processed_video_ready"] is True
        assert st_ok.json()["unique_animals_count"] >= 1


def test_alembic_migration_0008_upgrade_and_downgrade_on_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "alembic_0008_test.db"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    get_settings.cache_clear()

    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    try:
        alembic_command.upgrade(alembic_cfg, "head")
        engine = create_engine(f"sqlite:///{db_path}", future=True)
        tables_after_up = set(inspect(engine).get_table_names())
        assert "animal_detections" in tables_after_up
        assert "video_detection_jobs" in tables_after_up
        assert "video_detection_events" in tables_after_up
        engine.dispose()

        alembic_command.downgrade(alembic_cfg, "0007_auth_reset_and_det_archive")
        engine2 = create_engine(f"sqlite:///{db_path}", future=True)
        tables_after_down = set(inspect(engine2).get_table_names())
        assert "animal_detections" in tables_after_down
        assert "video_detection_jobs" not in tables_after_down
        assert "video_detection_events" not in tables_after_down
        engine2.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()
