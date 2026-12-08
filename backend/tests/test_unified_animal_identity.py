"""Comprehensive test suite for Unified Animal Identity, Video Detection, Live CCTV & Animal Registry Integration.

Covers all 12 core scenarios:
1. New animal detected in uploaded video -> creates 1 AnimalIdentity in shared Animal Registry.
2. Same animal detected in a second uploaded video -> matched to existing Animal ID (zero duplicates).
3. Same animal detected across Image -> Uploaded Video -> shared single Animal ID & unified history.
4. Same animal detected across Live CCTV -> matched to existing Animal ID & propagated to Sighting/Alert.
5. Two distinct individuals of the same species -> assigned separate permanent Animal IDs (never auto-merged).
6. Idempotent video retry / duplicate source_dedup_key -> zero duplicate embeddings, matches, or profiles.
7. Multi-frame video track deduplication -> 1 Re-ID resolution per unique track, never per-frame profiles.
8. Uncertain similarity (between review and match thresholds) -> routed to Review Queue without auto-merge.
9. Human review confirmation on a Video Re-ID match -> updates Animal Profile + VideoDetectionJob/Event records.
10. Authorized reviewer duplicate merge (`POST /animal-intelligence/animals/merge`) -> non-destructively merges
    all Image/Video/CCTV history, preserves audit log, rejects cross-species merge & operator RBAC (403).
11. Animal Registry multi-source filtering (`source`, `location`, `date_from`, `species`) & unified chronological
    `detection_history` on `GET /animal-intelligence/animals/{id}`.
12. Regression check: existing Image Detection Re-ID flow (`run_reid_for_detection`) continues working identically.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
from typing import Any
import uuid

import cv2
from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.database import is_postgres_backend
from app.models import (
    AnimalDetection,
    AnimalEmbedding,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    IdentityReviewLog,
    ReidMatch,
    Sighting,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.services.cctv_integration import record_cctv_detection_event
from app.services.cctv_security import build_safe_stream_hint, encrypt_cctv_secret
from app.services.reid_service import (
    EMBEDDING_DIM,
    apply_manual_review,
    merge_animal_identities,
    resolve_animal_identity,
    run_reid_for_detection,
)
from app.services.spatial import make_point_geom
from app.services.storage import FilesystemObjectStorage
from app.services.video_detection import process_video_detection_job
from tests.conftest import make_test_settings


def _unit_vector_with_angle(angle_rad: float, *, dim: int = EMBEDDING_DIM) -> list[float]:
    """Constructs a deterministic L2-normalized vector where cos(v(0), v(a)) == cos(a)."""
    vec = [0.0] * dim
    vec[0] = math.cos(angle_rad)
    vec[1] = math.sin(angle_rad)
    return vec


def _make_sharp_crop(color: tuple[int, int, int] = (200, 120, 40), size: tuple[int, int] = (160, 160)) -> Image.Image:
    """Generates a high-contrast checkerboard crop guaranteed to pass blur & luminance quality gates."""
    luminance = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    contrast_color = (15, 15, 20) if luminance >= 120.0 else (240, 240, 245)
    arr = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    for y in range(0, size[1], 16):
        for x in range(0, size[0], 16):
            if ((x // 16) + (y // 16)) % 2 == 0:
                arr[y : y + 16, x : x + 16] = color
            else:
                arr[y : y + 16, x : x + 16] = contrast_color
    return Image.fromarray(arr, mode="RGB")


class DeterministicReidExtractor:
    """Stub MegaDescriptor extractor returning controlled unit vectors per call or pixel signature."""

    model_name = "BVRA/MegaDescriptor-T-224 (test)"
    model_version = "test-v1"

    def __init__(self, vectors: list[list[float]] | None = None, default_angle: float = 0.0) -> None:
        self._vectors = list(vectors or [])
        self._default_angle = default_angle
        self.calls = 0

    def extract_embedding(self, _crop_image: Image.Image) -> list[float]:
        idx = self.calls
        self.calls += 1
        if idx < len(self._vectors):
            return self._vectors[idx]
        return _unit_vector_with_angle(self._default_angle)


def _create_synthetic_video_file(path: Path, *, num_frames: int = 12, fps: float = 6.0) -> Path:
    width, height = 320, 240
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    assert writer.isOpened()
    try:
        for i in range(num_frames):
            frame = np.full((height, width, 3), (30, 55, 35), dtype=np.uint8)
            x0 = 30 + i * 6
            # High-contrast textured rectangle so cropped frames pass blur checks
            for dy in range(0, 110, 10):
                for dx in range(0, 110, 10):
                    col = (240, 190, 60) if ((dx // 10 + dy // 10) % 2 == 0) else (25, 25, 35)
                    cv2.rectangle(frame, (x0 + dx, 60 + dy), (x0 + dx + 10, 60 + dy + 10), col, -1)
            writer.write(frame)
    finally:
        writer.release()
    return path


class SingleTrackTigerPipeline:
    """Fake detection pipeline emitting 1 stable Bengal Tiger across all sampled video frames."""

    detector_model_name = "MegaDetector v5a (test)"
    classifier_model_name = "SpeciesNet v4.0.3a (test)"

    def analyze_image_batch(
        self,
        items: list[tuple[str, Any]],
        *,
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> list[dict[str, Any]]:
        outputs: list[dict[str, Any]] = []
        for idx_in_batch, (image_key, pil_img) in enumerate(items):
            w, h = pil_img.size
            frame_num = int(image_key.split("#frame=")[-1]) if "#frame=" in image_key else idx_in_batch
            x_norm = min(0.50, 0.10 + frame_num * 0.018)
            outputs.append(
                {
                    "detections": [
                        {
                            "index": 1,
                            "category": "animal",
                            "detector_confidence": 0.92,
                            "bbox": {
                                "xmin": round(x_norm, 4),
                                "ymin": 0.25,
                                "width": 0.34,
                                "height": 0.45,
                                "pixel_xmin": int(round(x_norm * w)),
                                "pixel_ymin": int(round(0.25 * h)),
                                "pixel_width": int(round(0.34 * w)),
                                "pixel_height": int(round(0.45 * h)),
                            },
                            "species_label": "Bengal Tiger",
                            "common_name": "Bengal Tiger",
                            "scientific_name": "Panthera tigris",
                            "taxonomic_level": "species",
                            "species_confidence": 0.95,
                            "needs_review": False,
                        }
                    ]
                }
            )
        return outputs


def _make_storage(tmp_path: Path) -> FilesystemObjectStorage:
    return FilesystemObjectStorage(tmp_path / "storage")


def _make_video_job(
    db: Session,
    storage: FilesystemObjectStorage,
    tmp_path: Path,
    *,
    filename: str = "tiger_clip.mp4",
    location_name: str = "Bandipur North Trail",
    captured_at: datetime | None = None,
) -> VideoDetectionJob:
    vid_path = _create_synthetic_video_file(tmp_path / filename)
    job_id = uuid.uuid4()
    obj_key = storage.put_file(f"video-detections/test/{job_id}_source.mp4", vid_path, content_type="video/mp4")
    job = VideoDetectionJob(
        id=job_id,
        source_filename=filename,
        content_type="video/mp4",
        file_size_bytes=vid_path.stat().st_size,
        source_video_object_key=obj_key,
        duration_seconds=2.0,
        source_fps=6.0,
        width=320,
        height=240,
        total_frames=12,
        sample_fps=3.0,
        sampled_frames_count=6,
        frames_processed=0,
        status="queued",
        progress_percent=0,
        current_stage="queued",
        location_name=location_name,
        latitude=11.66,
        longitude=76.62,
        captured_at=captured_at or datetime.now(timezone.utc),
        detector_model="MegaDetector v5a (test)",
        classifier_model="SpeciesNet v4.0.3a (test)",
        is_deleted=False,
    )
    db.add(job)
    db.commit()
    return job


def _make_cctv_camera(db: Session, settings: Settings, code: str = "CAM-CORR-01") -> CctvCamera:
    cam = CctvCamera(
        camera_code=code,
        name="Moyar River Corridor Cam",
        location_name="Moyar Gorge Crossing",
        forest_range="Bandipur Core",
        district="Chamarajanagar",
        latitude=11.65,
        longitude=76.63,
        geom=make_point_geom(11.65, 76.63, is_postgres_backend(db)),
        stream_url_encrypted=encrypt_cctv_secret("rtsp://10.0.0.12:554/stream1", settings),
        stream_protocol="rtsp",
        masked_stream_hint=build_safe_stream_hint("rtsp://10.0.0.12:554/stream1", "rtsp"),
        enabled=True,
    )
    db.add(cam)
    db.commit()
    return cam


def test_video_detection_creates_single_identity_per_track_and_reuses_across_second_video(
    db_session: Session, tmp_path: Path
):
    """Scenarios 1, 2, 7: Multi-frame video creates 1 profile per track; 2nd video matches same Animal ID."""
    settings = make_test_settings(megadescriptor_enabled=True)
    storage = _make_storage(tmp_path)
    session_factory = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False, expire_on_commit=False)

    t0 = datetime(2026, 4, 1, 6, 30, tzinfo=timezone.utc)
    job1 = _make_video_job(db_session, storage, tmp_path, filename="clip1.mp4", location_name="Sector A", captured_at=t0)

    # Same visual embedding vector across both videos (cosine similarity ~1.0 >= 0.84)
    extractor1 = DeterministicReidExtractor(default_angle=0.0)
    process_video_detection_job(
        job1.id,
        session_factory=session_factory,
        settings=settings,
        storage=storage,
        pipeline=SingleTrackTigerPipeline(),
        reid_extractor=extractor1,
    )

    db_session.expire_all()
    refreshed_job1 = db_session.get(VideoDetectionJob, job1.id)
    assert refreshed_job1 is not None and refreshed_job1.status == "completed"
    # Multi-frame deduplication: extractor invoked ONCE per unique track, NOT once per frame!
    assert extractor1.calls == 1
    assert len(refreshed_job1.tracks_summary) == 1
    track1 = refreshed_job1.tracks_summary[0]
    assert track1["animal_code"] is not None
    assert track1["reid_decision"] == "new_individual"
    first_animal_id = uuid.UUID(track1["animal_identity_id"])
    first_animal_code = track1["animal_code"]

    identities_after_job1 = db_session.execute(select(AnimalIdentity)).scalars().all()
    assert len(identities_after_job1) == 1

    # Second uploaded video containing the SAME real-world tiger at a different time & location
    job2 = _make_video_job(
        db_session,
        storage,
        tmp_path,
        filename="clip2.mp4",
        location_name="Sector B Waterhole",
        captured_at=t0 + timedelta(hours=3),
    )
    extractor2 = DeterministicReidExtractor(default_angle=0.08)  # cos(0.08) ≈ 0.9968 >= 0.84
    process_video_detection_job(
        job2.id,
        session_factory=session_factory,
        settings=settings,
        storage=storage,
        pipeline=SingleTrackTigerPipeline(),
        reid_extractor=extractor2,
    )

    db_session.expire_all()
    refreshed_job2 = db_session.get(VideoDetectionJob, job2.id)
    assert refreshed_job2 is not None and refreshed_job2.status == "completed"
    track2 = refreshed_job2.tracks_summary[0]
    assert track2["reid_decision"] == "matched_existing"
    assert track2["animal_code"] == first_animal_code
    assert uuid.UUID(track2["animal_identity_id"]) == first_animal_id
    assert track2["reid_similarity_score"] >= 0.95

    # Still exactly 1 AnimalIdentity in the shared registry (zero duplicates!)
    identities_after_job2 = db_session.execute(select(AnimalIdentity)).scalars().all()
    assert len(identities_after_job2) == 1
    assert identities_after_job2[0].reference_image_count == 2

    # All VideoDetectionEvent rows on job2 carry the permanent Animal ID
    events2 = db_session.execute(
        select(VideoDetectionEvent).where(VideoDetectionEvent.job_id == job2.id)
    ).scalars().all()
    assert len(events2) >= 1
    assert all(ev.animal_identity_id == first_animal_id and ev.animal_code == first_animal_code for ev in events2)


def test_cross_source_matching_image_video_and_live_cctv_share_one_profile(
    client: TestClient, db_session: Session, tmp_path: Path
):
    """Scenarios 3, 4, 11, 12: Image -> Video -> Live CCTV resolve to ONE AnimalIdentity with unified history."""
    settings = make_test_settings(megadescriptor_enabled=True)
    storage = _make_storage(tmp_path)
    t_img = datetime(2026, 4, 2, 7, 0, tzinfo=timezone.utc)
    t_vid = datetime(2026, 4, 2, 11, 30, tzinfo=timezone.utc)
    t_cctv = datetime(2026, 4, 2, 18, 45, tzinfo=timezone.utc)

    # 1. Existing Image Detection flow (regression check)
    det = AnimalDetection(
        source_filename="camera_trap_01.jpg",
        content_type="image/jpeg",
        file_size_bytes=2048,
        image_width=160,
        image_height=160,
        image_object_key="detections/test/ct01.jpg",
        detector_model="MegaDetector v5a",
        classifier_model="SpeciesNet v4.0.3a",
        total_detections=1,
        animal_count=1,
        primary_species="Bengal Tiger",
        primary_confidence=0.96,
        location_name="Gopalaswamy Hills",
        latitude=11.71,
        longitude=76.59,
        captured_at=t_img,
        detections=[
            {
                "index": 1,
                "category": "animal",
                "detector_confidence": 0.94,
                "species_label": "Bengal Tiger",
                "common_name": "Bengal Tiger",
                "scientific_name": "Panthera tigris",
                "species_confidence": 0.96,
                "needs_review": False,
                "bbox": {"pixel_xmin": 0, "pixel_ymin": 0, "pixel_width": 160, "pixel_height": 160},
            }
        ],
    )
    db_session.add(det)
    db_session.flush()

    updated_items = run_reid_for_detection(
        db_session,
        detection=det,
        pil_image=_make_sharp_crop((220, 140, 40)),
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=0.0),
        settings=settings,
        observed_at=t_img,
    )
    db_session.commit()
    assert len(updated_items) == 1
    tiger_id = uuid.UUID(updated_items[0]["animal_identity_id"])
    tiger_code = updated_items[0]["animal_code"]
    assert tiger_code.startswith("TIG-")

    # 2. Uploaded Video detection of the SAME tiger
    session_factory = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False, expire_on_commit=False)
    job = _make_video_job(
        db_session,
        storage,
        tmp_path,
        filename="trail_video.mp4",
        location_name="Bandipur North Gate",
        captured_at=t_vid,
    )
    process_video_detection_job(
        job.id,
        session_factory=session_factory,
        settings=settings,
        storage=storage,
        pipeline=SingleTrackTigerPipeline(),
        reid_extractor=DeterministicReidExtractor(default_angle=0.05),
    )

    db_session.expire_all()

    # 3. Live CCTV detection of the SAME tiger
    cam = _make_cctv_camera(db_session, settings, code="CAM-MOYAR-01")
    cctv_ev = record_cctv_detection_event(
        db_session,
        camera=cam,
        storage=storage,
        settings=settings,
        track_id=7,
        category="animal",
        species_label="Bengal Tiger",
        common_name="Bengal Tiger",
        scientific_name="Panthera tigris",
        detector_confidence=0.91,
        species_confidence=0.94,
        needs_review=False,
        bbox={"xmin": 0.2, "ymin": 0.2, "width": 0.3, "height": 0.4},
        annotated_jpeg=b"\xff\xd8\xff\xd9",
        detected_at=t_cctv,
        dedup_key=f"cctv:{cam.id}:track:7:window:1",
        animal_crop=_make_sharp_crop((215, 138, 42)),
        reid_extractor=DeterministicReidExtractor(default_angle=0.07),
    )
    db_session.commit()

    assert cctv_ev.animal_identity_id == tiger_id
    assert cctv_ev.animal_code == tiger_code
    assert cctv_ev.reid_decision == "matched_existing"

    # Linked Sighting inherits permanent Animal ID
    sighting = db_session.get(Sighting, cctv_ev.generated_sighting_id)
    assert sighting is not None and sighting.animal_identity_id == tiger_id

    # Verify Registry API lists 1 profile with all 3 sources and filters properly
    resp_list = client.get("/api/v1/animal-intelligence/animals", params={"source": "cctv"})
    assert resp_list.status_code == 200
    body_list = resp_list.json()
    assert body_list["total"] == 1
    summary = body_list["items"][0]
    assert summary["animal_code"] == tiger_code
    assert set(summary["detection_sources"]) == {"image", "video", "cctv"}
    assert summary["source_counts"] == {"image": 1, "video": 1, "cctv": 1}
    assert summary["total_detection_events"] == 3

    # Verify Unified Chronological Animal Profile detail
    resp_detail = client.get(f"/api/v1/animal-intelligence/animals/{tiger_id}")
    assert resp_detail.status_code == 200
    detail = resp_detail.json()
    history = detail["detection_history"]
    assert len(history) == 3
    # Sorted most-recent first: CCTV (18:45) -> Video (11:30) -> Image (07:00)
    assert [h["source_type"] for h in history] == ["cctv", "video", "image"]
    assert history[0]["camera_name"] and "CAM-MOYAR-01" in history[0]["camera_name"]
    assert history[1]["video_filename"] == "trail_video.mp4"
    assert history[2]["detection_id"] == str(det.id)


def test_distinct_individuals_and_uncertain_review_and_idempotent_dedup(
    db_session: Session, tmp_path: Path
):
    """Scenarios 5, 6, 8: Distinct animals get separate IDs; uncertain match queues review; dedup prevents duplicates."""
    settings = make_test_settings(
        megadescriptor_enabled=True,
        reid_match_threshold=0.84,
        reid_ambiguous_threshold=0.68,
    )
    storage = _make_storage(tmp_path)
    t0 = datetime(2026, 4, 3, 9, 0, tzinfo=timezone.utc)

    # Individual A (angle = 0.0)
    out_a = resolve_animal_identity(
        db_session,
        source_type="video",
        crop_image=_make_sharp_crop((200, 100, 40)),
        species_label="Asian Elephant",
        scientific_name="Elephas maximus",
        needs_review=False,
        observed_at=t0,
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=0.0),
        settings=settings,
        crop_storage_key="animal-crops/test/ele_a.jpg",
        source_dedup_key="video:job-a:track:1",
        track_id=1,
        location_name="Kabini Backwaters",
    )
    db_session.commit()
    assert out_a.decision == "new_individual"
    assert out_a.animal_identity_id is not None

    # Idempotent retry with exact same source_dedup_key -> returns same outcome without creating new rows
    out_a_retry = resolve_animal_identity(
        db_session,
        source_type="video",
        crop_image=_make_sharp_crop((200, 100, 40)),
        species_label="Asian Elephant",
        scientific_name="Elephas maximus",
        needs_review=False,
        observed_at=t0,
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=0.0),
        settings=settings,
        crop_storage_key="animal-crops/test/ele_a.jpg",
        source_dedup_key="video:job-a:track:1",
        track_id=1,
        location_name="Kabini Backwaters",
    )
    assert out_a_retry.reused_existing_dedup is True
    assert out_a_retry.embedding_id == out_a.embedding_id
    assert out_a_retry.reid_match_id == out_a.reid_match_id

    # Individual B of SAME species with orthogonal embedding (cos(pi/2) = 0.0 < 0.68) -> NEW distinct profile
    out_b = resolve_animal_identity(
        db_session,
        source_type="video",
        crop_image=_make_sharp_crop((40, 100, 200)),
        species_label="Asian Elephant",
        scientific_name="Elephas maximus",
        needs_review=False,
        observed_at=t0 + timedelta(minutes=20),
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=math.pi / 2),
        settings=settings,
        crop_storage_key="animal-crops/test/ele_b.jpg",
        source_dedup_key="video:job-b:track:1",
        track_id=1,
        location_name="Kabini Backwaters",
    )
    db_session.commit()
    assert out_b.decision == "new_individual"
    assert out_b.animal_identity_id != out_a.animal_identity_id

    # Uncertain observation: cos(0.72 rad) ≈ 0.7518 -> between 0.68 and 0.84 -> needs_review (never auto-merged!)
    out_uncertain = resolve_animal_identity(
        db_session,
        source_type="cctv",
        crop_image=_make_sharp_crop((150, 120, 90)),
        species_label="Asian Elephant",
        scientific_name="Elephas maximus",
        needs_review=False,
        observed_at=t0 + timedelta(minutes=40),
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=0.72),
        settings=settings,
        crop_storage_key="animal-crops/test/ele_uncertain.jpg",
        source_dedup_key="cctv:cam1:track:9:window:1",
        track_id=9,
        location_name="Kabini Fence East",
    )
    db_session.commit()
    assert out_uncertain.decision == "needs_review"
    assert out_uncertain.review_status == "pending_review"
    assert out_uncertain.animal_identity_id is None
    assert len(db_session.execute(select(AnimalIdentity)).scalars().all()) == 2


def test_manual_review_syncs_video_records_and_authorized_merge_preserves_history(
    client: TestClient, operator_client: TestClient, db_session: Session, tmp_path: Path
):
    """Scenarios 9 & 10: Manual review updates Video job/events; authorized merge consolidates duplicates safely."""
    settings = make_test_settings(
        megadescriptor_enabled=True,
        reid_match_threshold=0.84,
        reid_ambiguous_threshold=0.68,
    )
    storage = _make_storage(tmp_path)
    session_factory = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False, expire_on_commit=False)

    # Create canonical leopard identity A (angle = 0.0)
    out_canonical = resolve_animal_identity(
        db_session,
        source_type="image",
        crop_image=_make_sharp_crop((210, 160, 50)),
        species_label="Indian Leopard",
        scientific_name="Panthera pardus",
        needs_review=False,
        observed_at=datetime(2026, 4, 4, 8, 0, tzinfo=timezone.utc),
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=0.0),
        settings=settings,
        crop_storage_key="animal-crops/test/leo_canonical.jpg",
        source_dedup_key="image:manual-seed-1:item:1",
        location_name="Nagarhole Edge",
    )
    db_session.commit()
    canonical_id = out_canonical.animal_identity_id
    canonical_code = out_canonical.animal_code
    assert canonical_id is not None and canonical_code is not None

    # Create duplicate leopard identity B (orthogonal embedding -> created as separate identity)
    out_dup = resolve_animal_identity(
        db_session,
        source_type="video",
        crop_image=_make_sharp_crop((60, 170, 210)),
        species_label="Indian Leopard",
        scientific_name="Panthera pardus",
        needs_review=False,
        observed_at=datetime(2026, 4, 4, 14, 0, tzinfo=timezone.utc),
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=math.pi / 2),
        settings=settings,
        crop_storage_key="animal-crops/test/leo_dup.jpg",
        source_dedup_key="video:dup-job:track:1",
        track_id=1,
        location_name="Nagarhole South",
    )
    db_session.commit()
    dup_id = out_dup.animal_identity_id
    dup_code = out_dup.animal_code
    assert dup_id is not None and dup_id != canonical_id

    # Create a Video job with an uncertain Bengal Tiger match and confirm it via apply_manual_review
    tiger_seed = resolve_animal_identity(
        db_session,
        source_type="image",
        crop_image=_make_sharp_crop((230, 120, 30)),
        species_label="Bengal Tiger",
        scientific_name="Panthera tigris",
        needs_review=False,
        observed_at=datetime(2026, 4, 4, 6, 0, tzinfo=timezone.utc),
        storage=storage,
        extractor=DeterministicReidExtractor(default_angle=0.0),
        settings=settings,
        crop_storage_key="animal-crops/test/tig_seed.jpg",
        source_dedup_key="image:tig-seed:item:1",
        location_name="Mudumalai West",
    )
    db_session.commit()

    vid_job = _make_video_job(db_session, storage, tmp_path, filename="uncertain_tiger.mp4")
    process_video_detection_job(
        vid_job.id,
        session_factory=session_factory,
        settings=settings,
        storage=storage,
        pipeline=SingleTrackTigerPipeline(),
        reid_extractor=DeterministicReidExtractor(default_angle=0.72),  # uncertain -> needs_review
    )
    db_session.expire_all()
    vid_job_after = db_session.get(VideoDetectionJob, vid_job.id)
    assert vid_job_after is not None
    assert vid_job_after.tracks_summary[0]["reid_decision"] == "needs_review"
    match_id = uuid.UUID(vid_job_after.tracks_summary[0]["reid_match_id"])

    # Reviewer confirms the video match -> syncs VideoDetectionJob.tracks_summary & VideoDetectionEvent!
    review_resp = client.post(
        f"/api/v1/animal-intelligence/matches/{match_id}/review",
        json={"action": "confirm", "reason": "Verified flank stripe pattern in video"},
    )
    assert review_resp.status_code == 200
    assert review_resp.json()["matched_animal_id"] == str(tiger_seed.animal_identity_id)

    db_session.expire_all()
    vid_job_synced = db_session.get(VideoDetectionJob, vid_job.id)
    assert vid_job_synced is not None
    assert vid_job_synced.tracks_summary[0]["animal_code"] == tiger_seed.animal_code
    synced_events = db_session.execute(
        select(VideoDetectionEvent).where(VideoDetectionEvent.job_id == vid_job.id)
    ).scalars().all()
    assert all(ev.animal_identity_id == tiger_seed.animal_identity_id for ev in synced_events)

    # RBAC check: plain operator cannot merge duplicate identities (403)
    forbidden_merge = operator_client.post(
        "/api/v1/animal-intelligence/animals/merge",
        json={"source_animal_id": str(dup_id), "target_animal_id": str(canonical_id)},
    )
    assert forbidden_merge.status_code == 403

    # Cross-species merge must be rejected (422)
    cross_species_merge = client.post(
        "/api/v1/animal-intelligence/animals/merge",
        json={
            "source_animal_id": str(dup_id),
            "target_animal_id": str(tiger_seed.animal_identity_id),
        },
    )
    assert cross_species_merge.status_code == 422

    # Authorized reviewer/admin merge succeeds non-destructively
    merge_resp = client.post(
        "/api/v1/animal-intelligence/animals/merge",
        json={
            "source_animal_id": str(dup_id),
            "target_animal_id": str(canonical_id),
            "reason": "Same leopard rosette pattern confirmed across left/right angles",
        },
    )
    assert merge_resp.status_code == 200
    merge_body = merge_resp.json()
    assert merge_body["source_animal_code"] == dup_code
    assert merge_body["target_animal_code"] == canonical_code
    assert merge_body["reassigned_counts"]["embeddings"] >= 1

    # Merged source hidden from default registry listing, target retains combined history & audit log
    list_after = client.get("/api/v1/animal-intelligence/animals", params={"species": "Leopard"})
    assert list_after.status_code == 200
    assert list_after.json()["total"] == 1
    assert list_after.json()["items"][0]["animal_code"] == canonical_code

    detail_after = client.get(f"/api/v1/animal-intelligence/animals/{canonical_id}")
    assert detail_after.status_code == 200
    detail_json = detail_after.json()
    assert dup_code in detail_json["merged_from_codes"]
    assert len(detail_json["detection_history"]) == 2
    assert any(log["action"] == "merge" for log in detail_json["review_logs"])
