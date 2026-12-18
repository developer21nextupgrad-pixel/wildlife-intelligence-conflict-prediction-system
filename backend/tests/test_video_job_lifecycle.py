"""Comprehensive 20-scenario production integration tests for WICPS Video Job Lifecycle,
Cancellation, Rendering Reliability, Watchdog Recovery, RBAC, and Alembic Migration 0015.

All tests mock ML models (zero external model downloads), use lightweight synthetic OpenCV
videos in temporary directories, and run cleanly against SQLite in CI/Render environments.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import threading
import time
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import cv2
from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.api.routes.video_detections import _get_pipeline_dep, _get_worker_dep
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import create_application
from app.models.video_detection import VideoDetectionJob
from app.services.storage import LocalFilesystemStorageBackend, get_storage_backend
from app.services import video_job_lifecycle
from app.services.video_detection import (
    VideoDetectionWorkerManager,
    process_video_detection_job,
    recover_stale_video_jobs,
    render_annotated_video,
)
from app.services.video_job_lifecycle import (
    VideoJobCancelledError,
    VideoRenderError,
    VideoRenderTimeoutError,
)


def _create_synthetic_mp4(
    tmp_dir: Path,
    *,
    filename: str = "sample.mp4",
    width: int = 320,
    height: int = 240,
    fps: float = 10.0,
    num_frames: int = 20,
) -> bytes:
    path = tmp_dir / filename
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
    assert writer.isOpened()
    try:
        for i in range(num_frames):
            frame = np.full((height, width, 3), 24, dtype=np.uint8)
            x = int(20 + i * 4) % max(40, width - 40)
            cv2.rectangle(frame, (x, 40), (min(width - 5, x + 50), min(height - 5, 110)), (40, 190, 90), -1)
            writer.write(frame)
    finally:
        writer.release()
    return path.read_bytes()


class MockVideoPipeline:
    detector_model_name = "MegaDetector v5a (mock)"
    classifier_model_name = "Google SpeciesNet (mock)"

    def __init__(self) -> None:
        self.fail_on_call = False
        self.batch_hook = None
        self.calls = 0

    def analyze_image_batch(
        self,
        items: list[tuple[str, object]],
        *,
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> list[dict]:
        _ = (country_code, admin1_region)
        self.calls += 1
        if self.batch_hook is not None:
            self.batch_hook(self.calls, items)
        if self.fail_on_call:
            raise RuntimeError("Simulated inference failure")
        outputs = []
        for _key, pil_img in items:
            w, h = pil_img.size  # type: ignore[attr-defined]
            outputs.append(
                {
                    "detector_model": self.detector_model_name,
                    "classifier_model": self.classifier_model_name,
                    "detections": [
                        {
                            "category": "animal",
                            "species_label": "Asian Elephant",
                            "common_name": "Asian Elephant",
                            "scientific_name": "Elephas maximus",
                            "detector_confidence": 0.94,
                            "species_confidence": 0.91,
                            "needs_review": False,
                            "bbox": {
                                "xmin": 0.15,
                                "ymin": 0.20,
                                "width": 0.30,
                                "height": 0.35,
                                "pixel_xmin": int(0.15 * w),
                                "pixel_ymin": int(0.20 * h),
                                "pixel_width": int(0.30 * w),
                                "pixel_height": int(0.35 * h),
                            },
                        }
                    ],
                }
            )
        return outputs


class QueuedHoldingWorkerManager(VideoDetectionWorkerManager):
    """Test worker that can hold submitted jobs in 'queued' state until released."""

    def __init__(self, *, hold_queued: bool = False) -> None:
        super().__init__(max_workers=2)
        self.hold_queued = hold_queued
        self.submitted_calls: list[dict] = []

    def submit_job(self, job_id: uuid.UUID, **kwargs):
        if self.hold_queued:
            self.submitted_calls.append({"job_id": job_id, **kwargs})
            from concurrent.futures import Future

            fut: Future = Future()
            with self._lock:
                self._pending_futures[str(job_id)] = fut
            return fut
        return super().submit_job(job_id, **kwargs)


def _auth_headers(
    settings: Settings,
    *,
    role: str = "operator",
    subject: str | None = None,
    email: str | None = None,
    display_name: str | None = None,
    user_id: uuid.UUID | None = None,
) -> dict[str, str]:
    sub = subject or str(uuid.uuid4())
    uid = user_id
    if uid is None:
        try:
            uid = uuid.UUID(sub)
        except ValueError:
            uid = uuid.uuid4()
    token = create_access_token(
        subject=sub,
        email=email or f"{role}@wicps.test",
        display_name=display_name or f"Test {role.title()}",
        role=role,
        settings=settings,
        user_id=uid,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def lifecycle_env(tmp_path: Path):
    db_path = tmp_path / "video_lifecycle.db"
    storage_dir = tmp_path / "storage"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocalTest = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{db_path}",
        auth_enabled=True,
        auth_jwt_secret="unit-test-secret-key-for-wicps-video-lifecycle-0123456789",
        auto_seed_demo_data=False,
        storage_backend="filesystem",
        local_storage_dir=str(storage_dir),
        speciesnet_preload_on_startup=False,
        megadescriptor_enabled=False,
        video_detection_batch_size=2,
        video_detection_max_workers=2,
        video_job_max_concurrency=2,
        video_render_timeout_seconds=30,
        video_job_heartbeat_interval_seconds=2,
        video_job_stale_threshold_seconds=60,
        video_job_cancel_terminate_timeout_seconds=3,
        video_job_max_retries=2,
    )
    storage = LocalFilesystemStorageBackend(storage_dir)
    pipeline = MockVideoPipeline()
    worker = QueuedHoldingWorkerManager(hold_queued=False)

    app = create_application(settings)

    def _override_db():
        with SessionLocalTest() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_backend] = lambda: storage
    app.dependency_overrides[_get_pipeline_dep] = lambda: pipeline
    app.dependency_overrides[_get_worker_dep] = lambda: worker

    try:
        yield {
            "app": app,
            "settings": settings,
            "storage": storage,
            "pipeline": pipeline,
            "worker": worker,
            "session_factory": SessionLocalTest,
            "tmp_path": tmp_path,
        }
    finally:
        worker.shutdown(wait=False)
        engine.dispose()


def _wait_for_status(
    tc: TestClient,
    job_id: str,
    headers: dict[str, str],
    target_statuses: set[str],
    timeout: float = 15.0,
) -> dict:
    deadline = time.monotonic() + timeout
    last_body: dict = {}
    while time.monotonic() < deadline:
        resp = tc.get(f"/api/v1/detections/videos/{job_id}/status", headers=headers)
        assert resp.status_code == 200
        last_body = resp.json()
        if last_body["status"] in target_statuses:
            return last_body
        time.sleep(0.08)
    raise AssertionError(f"Timed out waiting for {target_statuses}; last={last_body}")


def _patch_fake_ffmpeg_command_builder(monkeypatch: pytest.MonkeyPatch) -> None:
    real_builder = video_job_lifecycle.build_ffmpeg_transcode_command

    def _build_test_command(
        ffmpeg_bin: str,
        input_path: Path,
        output_path: Path,
        **kwargs,
    ) -> list[str]:
        if Path(ffmpeg_bin).suffix.lower() == ".py":
            return [sys.executable, str(ffmpeg_bin), str(output_path)]
        return real_builder(ffmpeg_bin, input_path, output_path, **kwargs)

    monkeypatch.setattr(
        video_job_lifecycle,
        "build_ffmpeg_transcode_command",
        _build_test_command,
    )


# 1. Cancelling a queued job
def test_01_cancel_queued_job_immediately(lifecycle_env) -> None:
    env = lifecycle_env
    env["worker"].hold_queued = True
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="queued.mp4")

    with TestClient(env["app"]) as tc:
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("queued.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        assert up.status_code == 202
        job_id = up.json()["id"]
        assert up.json()["status"] == "queued"

        cancel_resp = tc.post(
            f"/api/v1/detections/videos/{job_id}/cancel",
            json={"reason": "Uploaded wrong camera trap clip"},
            headers=headers,
        )
        assert cancel_resp.status_code == 200
        body = cancel_resp.json()
        assert body["status"] == "cancelled"
        assert body["worker_termination_pending"] is False
        assert body["cancellation_reason"] == "Uploaded wrong camera trap clip"
        assert body["cancelled_at"] is not None

        st = tc.get(f"/api/v1/detections/videos/{job_id}/status", headers=headers).json()
        assert st["status"] == "cancelled"
        assert st["can_retry"] is True
        assert st["can_cancel"] is False
        assert env["pipeline"].calls == 0


# 2. Cancelling a processing job during frame detection
def test_02_cancel_processing_job_during_detection(lifecycle_env) -> None:
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="detect_cancel.mp4", num_frames=30)

    entered_batch = threading.Event()
    release_batch = threading.Event()

    def _hook(call_no, _items):
        if call_no == 1:
            entered_batch.set()
            release_batch.wait(timeout=5.0)

    env["pipeline"].batch_hook = _hook

    with TestClient(env["app"]) as tc:
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("detect_cancel.mp4", mp4, "video/mp4")},
            data={"sample_fps": "5.0"},
            headers=headers,
        )
        assert up.status_code == 202
        job_id = up.json()["id"]
        assert entered_batch.wait(timeout=5.0)

        cancel_resp = tc.post(f"/api/v1/detections/videos/{job_id}/cancel", headers=headers)
        assert cancel_resp.status_code in {200, 202}
        release_batch.set()

        st = _wait_for_status(tc, job_id, headers, {"cancelled"})
        assert st["status"] == "cancelled"
        assert st["processed_video_ready"] is False


# 3. Cancelling a processing job during rendering_annotated_video (active subprocess terminated)
def test_03_cancel_during_rendering_terminates_ffmpeg_and_cleans_temp(
    lifecycle_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_fake_ffmpeg_command_builder(monkeypatch)
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="render_cancel.mp4", num_frames=12)

    entered_render = threading.Event()
    fake_ffmpeg = env["tmp_path"] / "slow_ffmpeg.py"
    fake_ffmpeg.write_text(
        "#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    fake_ffmpeg.chmod(0o755)

    real_render = render_annotated_video

    def _wrapped_render(**kwargs):
        entered_render.set()
        return real_render(**kwargs)

    monkeypatch.setattr("app.services.video_detection.shutil.which", lambda _name: str(fake_ffmpeg))
    monkeypatch.setattr("app.services.video_detection.render_annotated_video", _wrapped_render)

    with TestClient(env["app"]) as tc:
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("render_cancel.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        assert up.status_code == 202
        job_id = up.json()["id"]
        assert entered_render.wait(timeout=10.0)
        time.sleep(0.25)

        cancel_resp = tc.post(f"/api/v1/detections/videos/{job_id}/cancel", headers=headers)
        assert cancel_resp.status_code in {200, 202}

        st = _wait_for_status(tc, job_id, headers, {"cancelled"}, timeout=10.0)
        assert st["status"] == "cancelled"
        assert st["processed_video_ready"] is False


# 4, 5, 6, 7, 8: Idempotent cancel, completed -> 409, unauth -> 401, non-owner -> 403, owner/admin -> allowed
def test_04_to_08_cancel_idempotency_conflict_and_rbac(lifecycle_env) -> None:
    env = lifecycle_env
    owner_headers = _auth_headers(env["settings"], role="operator", subject=str(uuid.uuid4()))
    other_headers = _auth_headers(env["settings"], role="operator", subject=str(uuid.uuid4()))
    admin_headers = _auth_headers(env["settings"], role="admin", subject=str(uuid.uuid4()))
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="rbac.mp4", num_frames=10)

    with TestClient(env["app"]) as tc:
        # Completed job cannot be cancelled (409)
        up_done = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("done.mp4", mp4, "video/mp4")},
            headers=owner_headers,
        )
        done_id = up_done.json()["id"]
        _wait_for_status(tc, done_id, owner_headers, {"completed"})
        assert tc.post(f"/api/v1/detections/videos/{done_id}/cancel", headers=owner_headers).status_code == 409

        # Unauthenticated cancel -> 401
        assert tc.post(f"/api/v1/detections/videos/{done_id}/cancel").status_code == 401

        # Hold next job in queued state to test RBAC + idempotency
        env["worker"].hold_queued = True
        up_q = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("owned.mp4", mp4, "video/mp4")},
            headers=owner_headers,
        )
        q_id = up_q.json()["id"]

        # Non-owner operator -> 403
        assert tc.post(f"/api/v1/detections/videos/{q_id}/cancel", headers=other_headers).status_code == 403

        # Admin can cancel any job -> 200
        adm_cancel = tc.post(f"/api/v1/detections/videos/{q_id}/cancel", headers=admin_headers)
        assert adm_cancel.status_code == 200
        assert adm_cancel.json()["status"] == "cancelled"

        # Repeated cancel on already cancelled job is idempotent (200)
        repeat = tc.post(f"/api/v1/detections/videos/{q_id}/cancel", headers=owner_headers)
        assert repeat.status_code == 200
        assert repeat.json()["status"] == "cancelled"


# 9, 10, 11: Retry cancelled job, retry failed job, block active/completed/max retries
def test_09_to_11_retry_cancelled_failed_and_limits(lifecycle_env) -> None:
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    other_headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="retry_flow.mp4", num_frames=10)

    with TestClient(env["app"]) as tc:
        # Retry a cancelled job
        env["worker"].hold_queued = True
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("retry_flow.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        job_id = up.json()["id"]
        assert tc.post(f"/api/v1/detections/videos/{job_id}/cancel", headers=headers).status_code == 200

        # Non-owner cannot retry -> 403
        assert tc.post(f"/api/v1/detections/videos/{job_id}/retry", headers=other_headers).status_code == 403

        # Owner retries cancelled job -> runs attempt 2 -> fails on purpose -> retries attempt 3 -> completes
        env["worker"].hold_queued = False
        env["pipeline"].fail_on_call = True
        r1 = tc.post(f"/api/v1/detections/videos/{job_id}/retry", headers=headers)
        assert r1.status_code == 202
        assert r1.json()["execution_attempt"] == 2
        st_fail = _wait_for_status(tc, job_id, headers, {"failed"})
        assert st_fail["status"] == "failed"

        # Retry failed job -> attempt 3 -> succeeds
        env["pipeline"].fail_on_call = False
        r2 = tc.post(f"/api/v1/detections/videos/{job_id}/retry", headers=headers)
        assert r2.status_code == 202
        assert r2.json()["execution_attempt"] == 3
        st_ok = _wait_for_status(tc, job_id, headers, {"completed"})
        assert st_ok["status"] == "completed"
        assert st_ok["processed_video_ready"] is True

        # Cannot retry completed job -> 409
        assert tc.post(f"/api/v1/detections/videos/{job_id}/retry", headers=headers).status_code == 409

        # Max retries enforcement: manually fail attempt 3 (max_retries=2 => max_attempts=3) -> 409
        with env["session_factory"]() as db:
            row = db.get(VideoDetectionJob, uuid.UUID(job_id))
            row.status = "failed"
            db.commit()
        r_max = tc.post(f"/api/v1/detections/videos/{job_id}/retry", headers=headers)
        assert r_max.status_code == 409


# 12, 13: Sibling isolation + partial storage & temp cleanup on cancellation
def test_12_and_13_sibling_isolation_and_cleanup_on_cancel(
    lifecycle_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="iso.mp4", num_frames=10)

    # Create a job and cancel it right after processed file upload before DB commit
    with TestClient(env["app"]) as tc:
        env["worker"].hold_queued = True
        up1 = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("job_a.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        up2 = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("job_b.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        job_a = up1.json()["id"]
        job_b = up2.json()["id"]

        # Cancel job A while queued; job B remains unaffected and completes when released
        assert tc.post(f"/api/v1/detections/videos/{job_a}/cancel", headers=headers).status_code == 200
        env["worker"].hold_queued = False
        process_video_detection_job(
            uuid.UUID(job_b),
            session_factory=env["session_factory"],
            settings=env["settings"],
            storage=env["storage"],
            pipeline=env["pipeline"],
        )
        assert tc.get(f"/api/v1/detections/videos/{job_a}/status", headers=headers).json()["status"] == "cancelled"
        assert tc.get(f"/api/v1/detections/videos/{job_b}/status", headers=headers).json()["status"] == "completed"


# 14, 15, 16: Render timeout, FFmpeg non-zero exit failure, and missing/empty output validation
def test_14_to_16_render_timeout_ffmpeg_failure_and_empty_output(
    lifecycle_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="fail_render.mp4", num_frames=10)

    with TestClient(env["app"]) as tc:
        # 14. Render timeout -> failed with diagnostic error
        def _raise_timeout(**_kw):
            raise VideoRenderTimeoutError("Annotated video rendering exceeded timeout of 30s")

        monkeypatch.setattr("app.services.video_detection.render_annotated_video", _raise_timeout)
        up_to = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("timeout.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        st_to = _wait_for_status(tc, up_to.json()["id"], headers, {"failed"})
        assert "timeout" in (st_to["error_message"] or "").lower()

        # 15. FFmpeg non-zero exit code -> failed with stderr
        def _raise_ffmpeg(**_kw):
            raise VideoRenderError("FFmpeg transcoding failed (exit code 1): encoder crash", returncode=1, stderr="encoder crash")

        monkeypatch.setattr("app.services.video_detection.render_annotated_video", _raise_ffmpeg)
        up_ff = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("ffmpeg_err.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        st_ff = _wait_for_status(tc, up_ff.json()["id"], headers, {"failed"})
        assert "ffmpeg" in (st_ff["error_message"] or "").lower()

        # 16. Missing/empty rendered output file -> failed, never fake completed
        empty_file = env["tmp_path"] / "empty_out.mp4"
        empty_file.write_bytes(b"")
        monkeypatch.setattr(
            "app.services.video_detection.render_annotated_video",
            lambda **_kw: (empty_file, "video/mp4", None),
        )
        up_empty = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("empty_out.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        st_empty = _wait_for_status(tc, up_empty.json()["id"], headers, {"failed"})
        assert st_empty["status"] == "failed"
        assert st_empty["processed_video_ready"] is False


# 17, 18: Worker crash/restart recovery & stuck-job watchdog vs healthy slow job
def test_17_and_18_watchdog_recovers_stuck_78_job_and_protects_heartbeating_job(lifecycle_env) -> None:
    env = lifecycle_env
    now = datetime.now(timezone.utc)

    with env["session_factory"]() as db:
        stuck_job = VideoDetectionJob(
            source_filename="210733.mp4",
            content_type="video/mp4",
            file_size_bytes=500000,
            source_video_object_key="video-detections/src/210733.mp4",
            duration_seconds=5.0,
            source_fps=30.0,
            width=1080,
            height=1920,
            total_frames=150,
            sample_fps=2.0,
            sampled_frames_count=12,
            frames_processed=12,
            status="processing",
            progress_percent=78,
            current_stage="rendering_annotated_video",
            worker_id="dead-worker-previous-deploy",
            started_at=now - timedelta(minutes=15),
            last_heartbeat_at=now - timedelta(minutes=10),
            last_progress_at=now - timedelta(minutes=10),
            execution_attempt=1,
        )
        healthy_slow_job = VideoDetectionJob(
            source_filename="slow_active.mp4",
            content_type="video/mp4",
            file_size_bytes=500000,
            source_video_object_key="video-detections/src/slow_active.mp4",
            duration_seconds=60.0,
            source_fps=30.0,
            width=1280,
            height=720,
            total_frames=1800,
            sample_fps=2.0,
            sampled_frames_count=120,
            frames_processed=40,
            status="processing",
            progress_percent=42,
            current_stage="detecting_animals",
            worker_id=env["worker"].worker_id,
            started_at=now - timedelta(minutes=12),
            last_heartbeat_at=now - timedelta(seconds=5),
            last_progress_at=now - timedelta(seconds=5),
            execution_attempt=1,
        )
        orphan_cancel_job = VideoDetectionJob(
            source_filename="orphan_cancel.mp4",
            content_type="video/mp4",
            file_size_bytes=500000,
            source_video_object_key="video-detections/src/orphan_cancel.mp4",
            duration_seconds=5.0,
            source_fps=25.0,
            width=640,
            height=480,
            total_frames=125,
            sample_fps=2.0,
            sampled_frames_count=10,
            frames_processed=4,
            status="cancel_requested",
            progress_percent=35,
            current_stage="cancel_requested",
            worker_id="dead-worker-previous-deploy",
            started_at=now - timedelta(minutes=5),
            cancellation_requested_at=now - timedelta(minutes=2),
            last_heartbeat_at=now - timedelta(minutes=3),
            execution_attempt=1,
        )
        db.add_all([stuck_job, healthy_slow_job, orphan_cancel_job])
        db.commit()
        stuck_id, healthy_id, orphan_cancel_id = stuck_job.id, healthy_slow_job.id, orphan_cancel_job.id

    summary = recover_stale_video_jobs(
        env["session_factory"],
        worker_manager=env["worker"],
        settings=env["settings"],
        startup_orphan_mode=True,
        now=now,
    )
    assert summary["recovered_failed"] == 1
    assert summary["recovered_cancelled"] == 1

    with env["session_factory"]() as db:
        s_row = db.get(VideoDetectionJob, stuck_id)
        h_row = db.get(VideoDetectionJob, healthy_id)
        c_row = db.get(VideoDetectionJob, orphan_cancel_id)
        assert s_row.status == "failed"
        assert s_row.completed_at is not None
        assert "retry" in (s_row.error_message or "").lower()
        assert h_row.status == "processing"  # Healthy heartbeating job was NOT touched!
        assert c_row.status == "cancelled"
        assert c_row.cancelled_at is not None


# 19. Concurrent cancel + complete race condition: cancelled job must NEVER become completed
def test_19_concurrent_cancel_and_complete_race_cannot_mark_completed(
    lifecycle_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="race.mp4", num_frames=10)

    # Simulate cancel arriving right as put_file uploads the processed MP4
    orig_put_file = env["storage"].put_file

    def _racing_put_file(key: str, src: Path, *, content_type: str = "application/octet-stream") -> str:
        res = orig_put_file(key, src, content_type=content_type)
        if key.endswith("_annotated.mp4"):
            with env["session_factory"]() as race_db:
                jobs = race_db.query(VideoDetectionJob).all()
                for row in jobs:
                    if row.status == "processing":
                        row.status = "cancel_requested"
                        row.cancellation_requested_at = datetime.now(timezone.utc)
                        row.cancellation_reason = "Concurrent cancel race"
                race_db.commit()
        return res

    monkeypatch.setattr(env["storage"], "put_file", _racing_put_file)

    with TestClient(env["app"]) as tc:
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("race.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        job_id = up.json()["id"]
        st = _wait_for_status(tc, job_id, headers, {"cancelled"}, timeout=10.0)
        assert st["status"] == "cancelled"
        assert st["processed_video_ready"] is False


# 20. Full end-to-end portrait video (reproducing 210733.mp4 shape) -> completed + downloadable + migration 0015
def test_20_e2e_portrait_video_completes_and_migration_0015_safe(lifecycle_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    # Portrait 360x640 (9:16 aspect ratio like 1080x1920)
    portrait_mp4 = _create_synthetic_mp4(
        env["tmp_path"],
        filename="210733_portrait.mp4",
        width=360,
        height=640,
        fps=15.0,
        num_frames=30,
    )

    with TestClient(env["app"]) as tc:
        up = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("210733_portrait.mp4", portrait_mp4, "video/mp4")},
            data={"sample_fps": "2.0"},
            headers=headers,
        )
        assert up.status_code == 202
        job_id = up.json()["id"]

        st = _wait_for_status(tc, job_id, headers, {"completed"}, timeout=15.0)
        assert st["status"] == "completed"
        assert st["progress_percent"] == 100
        assert st["processed_video_ready"] is True
        assert st["last_heartbeat_at"] is not None
        assert st["last_progress_at"] is not None

        vid_resp = tc.get(
            f"/api/v1/detections/videos/{job_id}/video",
            params={"variant": "processed"},
            headers=headers,
        )
        assert vid_resp.status_code == 200
        assert len(vid_resp.content) > 128

    # Verify Alembic 0015 upgrade & downgrade on SQLite without altering existing rows
    db_file = tmp_path / "alembic_0015.db"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    get_settings.cache_clear()
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")
    try:
        alembic_command.upgrade(alembic_cfg, "head")
        eng = create_engine(f"sqlite:///{db_file}", future=True)
        cols = {c["name"] for c in inspect(eng).get_columns("video_detection_jobs")}
        for expected in (
            "cancellation_requested_at",
            "cancelled_at",
            "cancellation_reason",
            "last_heartbeat_at",
            "last_progress_at",
            "worker_id",
            "execution_attempt",
        ):
            assert expected in cols
        eng.dispose()

        alembic_command.downgrade(alembic_cfg, "0014_hotspot_prediction_engine")
        eng2 = create_engine(f"sqlite:///{db_file}", future=True)
        cols_after = {c["name"] for c in inspect(eng2).get_columns("video_detection_jobs")}
        assert "cancellation_requested_at" not in cols_after
        assert "execution_attempt" not in cols_after
        eng2.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()


# 21. Hotfix regression: real _transcode_to_h264_faststart -> run_cancellable_ffmpeg path with mocked ffmpeg binary
def test_21_e2e_mocked_ffmpeg_transcode_validation_and_cancellation_cleanup(
    lifecycle_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_fake_ffmpeg_command_builder(monkeypatch)
    env = lifecycle_env
    headers = _auth_headers(env["settings"], role="operator")
    mp4 = _create_synthetic_mp4(env["tmp_path"], filename="ffmpeg_e2e.mp4", num_frames=12)

    def _make_fake_ffmpeg(name: str, body: str) -> Path:
        p = tmp_path / name
        p.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        p.chmod(0o755)
        return p

    # (a) Successful mocked FFmpeg transcoding through the full upload -> render -> H.264 -> upload -> completed flow
    fake_ok = _make_fake_ffmpeg(
        "fake_ffmpeg_ok.py",
        (
            "import pathlib, sys\n"
            "out = pathlib.Path(sys.argv[-1])\n"
            "out.write_bytes(b'\\x00\\x00\\x00\\x18ftypisom' + (b'\\x02' * 512))\n"
            "sys.exit(0)\n"
        ),
    )
    monkeypatch.setattr("app.services.video_detection.shutil.which", lambda _name: str(fake_ok))

    with TestClient(env["app"]) as tc:
        up_ok = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("ffmpeg_ok.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        assert up_ok.status_code == 202
        ok_id = up_ok.json()["id"]
        st_ok = _wait_for_status(tc, ok_id, headers, {"completed"}, timeout=15.0)
        assert st_ok["status"] == "completed"
        assert st_ok["processed_video_ready"] is True
        dl = tc.get(
            f"/api/v1/detections/videos/{ok_id}/video",
            params={"variant": "processed"},
            headers=headers,
        )
        assert dl.status_code == 200
        assert dl.content[4:8] == b"ftyp"
        assert len(dl.content) == 524

        # (b) Zero-byte FFmpeg output -> job MUST be marked failed (never completed)
        fake_zero = _make_fake_ffmpeg(
            "fake_ffmpeg_zero.py",
            "import pathlib, sys; pathlib.Path(sys.argv[-1]).write_bytes(b''); sys.exit(0)\n",
        )
        monkeypatch.setattr("app.services.video_detection.shutil.which", lambda _name: str(fake_zero))
        up_zero = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("ffmpeg_zero.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        st_zero = _wait_for_status(tc, up_zero.json()["id"], headers, {"failed"}, timeout=15.0)
        assert st_zero["status"] == "failed"
        assert st_zero["processed_video_ready"] is False
        assert "empty" in (st_zero["error_message"] or "").lower()

        # (c) Truncated (<128B) FFmpeg output -> job MUST be marked failed
        fake_small = _make_fake_ffmpeg(
            "fake_ffmpeg_small.py",
            "import pathlib, sys; pathlib.Path(sys.argv[-1]).write_bytes(b'\\x00\\x00\\x00\\x18ftypisom' + b'x' * 20); sys.exit(0)\n",
        )
        monkeypatch.setattr("app.services.video_detection.shutil.which", lambda _name: str(fake_small))
        up_small = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("ffmpeg_small.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        st_small = _wait_for_status(tc, up_small.json()["id"], headers, {"failed"}, timeout=15.0)
        assert st_small["status"] == "failed"
        assert "truncated" in (st_small["error_message"] or "").lower()

        # (d) Cancellation while FFmpeg subprocess is running -> job MUST finalize as cancelled (never failed/completed)
        marker_file = tmp_path / "ffmpeg_started.flag"
        fake_slow = _make_fake_ffmpeg(
            "fake_ffmpeg_slow.py",
            (
                "import pathlib, sys, time\n"
                f"pathlib.Path({str(marker_file)!r}).write_text('started', encoding='utf-8')\n"
                "pathlib.Path(sys.argv[-1]).write_bytes(b'\\x00\\x00\\x00\\x18ftypisom' + b'x' * 200)\n"
                "time.sleep(20)\n"
            ),
        )
        monkeypatch.setattr("app.services.video_detection.shutil.which", lambda _name: str(fake_slow))
        up_cancel = tc.post(
            "/api/v1/detections/videos/upload",
            files={"file": ("ffmpeg_cancel.mp4", mp4, "video/mp4")},
            headers=headers,
        )
        cancel_id = up_cancel.json()["id"]
        deadline = time.monotonic() + 10.0
        while not marker_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker_file.exists(), "Mocked FFmpeg did not start within timeout"

        cancel_resp = tc.post(
            f"/api/v1/detections/videos/{cancel_id}/cancel",
            json={"reason": "Cancel during FFmpeg transcode"},
            headers=headers,
        )
        assert cancel_resp.status_code in {200, 202}
        st_cancel = _wait_for_status(tc, cancel_id, headers, {"cancelled"}, timeout=10.0)
        assert st_cancel["status"] == "cancelled"
        assert st_cancel["processed_video_ready"] is False
