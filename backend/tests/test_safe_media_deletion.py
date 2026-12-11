from __future__ import annotations

from datetime import datetime, timezone
import io
import os
from pathlib import Path
import uuid

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.main import create_application
from app.models import (
    Alert,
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
from app.services.media_cleanup import StorageCleanupFailureStore
from app.services.storage import (
    FilesystemObjectStorage,
    LocalFilesystemStorageBackend,
    ObjectStorageBackend,
    ObjectStorageError,
    S3ObjectStorage,
    build_storage_backend,
    get_storage_backend,
)
from tests.conftest import make_test_settings, make_test_token, make_test_user


def _build_client(
    db_session: Session,
    tmp_path: Path,
    *,
    storage_override=None,
) -> tuple[TestClient, LocalFilesystemStorageBackend, object]:
    storage_dir = tmp_path / "media_cleanup_storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    settings = make_test_settings(
        local_storage_dir=str(storage_dir),
        storage_backend="local",
    )
    storage = storage_override or LocalFilesystemStorageBackend(str(storage_dir))

    app = create_application(settings)

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_backend] = lambda: storage
    return TestClient(app), storage, settings


def _make_identity(
    db_session: Session,
    *,
    animal_code: str = "TIG-101",
    species: str = "Bengal Tiger",
    verification_status: str = "auto_matched",
    primary_crop_key: str | None = None,
    total_sightings: int = 1,
    reference_image_count: int = 1,
) -> AnimalIdentity:
    now = datetime.now(timezone.utc)
    identity = AnimalIdentity(
        animal_code=animal_code,
        species=species,
        species_prefix="TIG",
        status="active",
        verification_status=verification_status,
        primary_crop_object_key=primary_crop_key,
        first_seen_at=now,
        last_seen_at=now,
        total_sightings=total_sightings,
        reference_image_count=reference_image_count,
    )
    db_session.add(identity)
    db_session.flush()
    return identity


def _make_image_detection(
    db_session: Session,
    storage: LocalFilesystemStorageBackend,
    *,
    image_key: str,
    uploader_id: uuid.UUID | None = None,
    filename: str = "tiger_frame.jpg",
    detections: list[dict] | None = None,
) -> AnimalDetection:
    storage.save_bytes(image_key, b"\xff\xd8\xff\xe0fake-jpeg-bytes", content_type="image/jpeg")
    det_list = detections if detections is not None else []
    rec = AnimalDetection(
        source_filename=filename,
        content_type="image/jpeg",
        file_size_bytes=20,
        width=640,
        height=480,
        image_object_key=image_key,
        processing_status="completed",
        detection_count=max(1, len(det_list)),
        animal_count=max(1, len(det_list)),
        primary_species="Bengal Tiger",
        primary_confidence=0.92,
        detector_model="megadetector",
        classifier_model="speciesnet",
        inference_duration_ms=42,
        detections=det_list,
        uploaded_by_user_id=uploader_id,
    )
    db_session.add(rec)
    db_session.flush()
    return rec


def _make_embedding_and_match(
    db_session: Session,
    storage: LocalFilesystemStorageBackend,
    *,
    identity: AnimalIdentity,
    crop_key: str,
    source_type: str = "image",
    detection_id: uuid.UUID | None = None,
    video_job_id: uuid.UUID | None = None,
    video_event_id: uuid.UUID | None = None,
    cctv_camera_id: uuid.UUID | None = None,
    cctv_event_id: uuid.UUID | None = None,
    with_review_log: bool = False,
) -> tuple[AnimalEmbedding, ReidMatch, IdentityReviewLog | None]:
    if not storage.exists(crop_key):
        storage.save_bytes(crop_key, b"\xff\xd8\xff\xe0fake-crop-bytes", content_type="image/jpeg")
    now = datetime.now(timezone.utc)
    emb = AnimalEmbedding(
        detection_id=detection_id,
        video_job_id=video_job_id,
        video_event_id=video_event_id,
        cctv_camera_id=cctv_camera_id,
        cctv_event_id=cctv_event_id,
        source_type=source_type,
        observed_at=now,
        detection_item_index=1,
        animal_identity_id=identity.id,
        crop_object_key=crop_key,
        species=identity.species,
        model_name="megadescriptor",
        model_version="v1",
        embedding_dim=4,
        embedding=[0.5, 0.5, 0.5, 0.5],
        crop_width=128,
        crop_height=128,
        blur_score=120.0,
        quality_passed=True,
        is_reference=True,
    )
    db_session.add(emb)
    db_session.flush()

    match = ReidMatch(
        detection_id=detection_id,
        video_job_id=video_job_id,
        video_event_id=video_event_id,
        cctv_camera_id=cctv_camera_id,
        cctv_event_id=cctv_event_id,
        source_type=source_type,
        observed_at=now,
        embedding_id=emb.id,
        detection_item_index=1,
        species=identity.species,
        matched_animal_id=identity.id,
        similarity_score=0.91,
        decision="auto_matched",
        review_status="approved",
        top_candidates=[],
        model_version="v1",
        thresholds_snapshot={},
    )
    db_session.add(match)
    db_session.flush()

    review_log = None
    if with_review_log:
        review_log = IdentityReviewLog(
            match_id=match.id,
            animal_identity_id=identity.id,
            action="confirmed_match",
            reviewed_by="reviewer@wicps.test",
            reason="Verified stripe pattern",
        )
        db_session.add(review_log)
        db_session.flush()

    return emb, match, review_log


def _make_video_job(
    db_session: Session,
    storage: LocalFilesystemStorageBackend,
    *,
    status: str = "completed",
    uploader_id: uuid.UUID | None = None,
    source_key: str = "videos/raw/clip1.mp4",
    processed_key: str | None = "videos/processed/clip1_annotated.mp4",
    thumb_key: str | None = "videos/thumbs/clip1.jpg",
) -> VideoDetectionJob:
    if not storage.exists(source_key):
        storage.save_bytes(source_key, b"fake-mp4-source", content_type="video/mp4")
    if processed_key and not storage.exists(processed_key):
        storage.save_bytes(processed_key, b"fake-mp4-processed", content_type="video/mp4")
    if thumb_key and not storage.exists(thumb_key):
        storage.save_bytes(thumb_key, b"fake-thumb-jpeg", content_type="image/jpeg")

    job = VideoDetectionJob(
        source_filename=Path(source_key).name,
        content_type="video/mp4",
        file_size_bytes=15,
        source_video_object_key=source_key,
        processed_video_object_key=processed_key,
        thumbnail_object_key=thumb_key,
        duration_seconds=12.0,
        source_fps=24.0,
        width=1280,
        height=720,
        total_frames=288,
        sample_fps=2.0,
        sampled_frames_count=24,
        frames_processed=24 if status == "completed" else 4,
        status=status,
        progress_percent=100 if status == "completed" else 20,
        current_stage="completed" if status == "completed" else status,
        total_detection_events=1,
        unique_tracks_count=1,
        unique_animals_count=1,
        primary_species="Bengal Tiger",
        primary_confidence=0.89,
        detector_model="megadetector",
        classifier_model="speciesnet",
        tracker_name="bytetrack",
        uploaded_by_user_id=uploader_id,
    )
    db_session.add(job)
    db_session.flush()
    return job


def test_permanent_image_delete_removes_db_records_and_unused_files_while_preserving_identity_and_audit(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    owner = make_test_user(db_session, role="operator", username="owner_perm_image_delete")
    owner_id = owner.id
    headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(owner.id), email=owner.email, user_id=owner.id)}"
    }

    img_key = "detections/unreferenced_tiger.jpg"
    crop_key = "reid_crops/unreferenced_tiger_crop.jpg"
    identity = _make_identity(db_session, animal_code="TIG-201", primary_crop_key=crop_key)
    det = _make_image_detection(db_session, storage, image_key=img_key, uploader_id=owner_id)
    assert det.uploaded_by_user_id == owner.id
    emb, match, review_log = _make_embedding_and_match(
        db_session,
        storage,
        identity=identity,
        crop_key=crop_key,
        source_type="image",
        detection_id=det.id,
        with_review_log=True,
    )
    db_session.commit()

    resp = client.delete(f"/api/v1/detections/{det.id}?permanent=true", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "deleted"
    assert body["storage_cleaned"] is True
    assert body["storage_objects_cleaned"] == 2
    assert body["records_deleted"] == 1
    assert body["reid_records_deleted"] == 2

    db_session.expire_all()
    assert db_session.get(AnimalDetection, det.id) is None
    assert db_session.get(AnimalEmbedding, emb.id) is None
    assert db_session.get(ReidMatch, match.id) is None
    # Identity and compliance review log MUST survive
    preserved_identity = db_session.get(AnimalIdentity, identity.id)
    assert preserved_identity is not None
    assert preserved_identity.reference_image_count == 0
    assert preserved_identity.primary_crop_object_key is None
    preserved_log = db_session.get(IdentityReviewLog, review_log.id)
    assert preserved_log is not None
    assert preserved_log.match_id is None
    # Unused image + crop permanently deleted from storage
    assert storage.exists(img_key) is False
    assert storage.exists(crop_key) is False


def test_permanent_video_delete_removes_job_events_and_unused_files_and_protects_running_jobs(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # 1. Running video job MUST be rejected with 409 Conflict
    running_job = _make_video_job(
        db_session,
        storage,
        status="processing",
        source_key="videos/raw/active.mp4",
        processed_key=None,
        thumb_key=None,
    )
    db_session.commit()

    conflict_resp = client.delete(
        f"/api/v1/detections/videos/{running_job.id}?permanent=true",
        headers=admin_headers,
    )
    assert conflict_resp.status_code == 409
    assert storage.exists("videos/raw/active.mp4") is True
    assert db_session.get(VideoDetectionJob, running_job.id) is not None

    # 2. Completed video job permanently deletes job, events, embeddings, and unused files
    crop_key = "reid_crops/video_track_crop.jpg"
    identity = _make_identity(db_session, animal_code="TIG-202", primary_crop_key=crop_key)
    job = _make_video_job(
        db_session,
        storage,
        status="completed",
        source_key="videos/raw/done.mp4",
        processed_key="videos/processed/done_out.mp4",
        thumb_key="videos/thumbs/done.jpg",
    )
    event = VideoDetectionEvent(
        job_id=job.id,
        track_id=1,
        frame_index=10,
        timestamp_seconds=2.5,
        category="animal",
        species_label="Bengal Tiger",
        detector_confidence=0.9,
        species_confidence=0.91,
        bbox={"xmin": 0.1, "ymin": 0.1, "width": 0.3, "height": 0.3},
        animal_identity_id=identity.id,
        animal_code=identity.animal_code,
    )
    db_session.add(event)
    db_session.flush()
    emb, match, review_log = _make_embedding_and_match(
        db_session,
        storage,
        identity=identity,
        crop_key=crop_key,
        source_type="video",
        video_job_id=job.id,
        video_event_id=event.id,
        with_review_log=True,
    )
    event.embedding_id = emb.id
    event.reid_match_id = match.id
    db_session.commit()

    resp = client.delete(
        f"/api/v1/detections/videos/{job.id}?permanent=true",
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "deleted"
    assert body["events_deleted"] == 1
    assert body["reid_records_deleted"] == 2
    assert body["storage_objects_cleaned"] == 4

    db_session.expire_all()
    assert db_session.get(VideoDetectionJob, job.id) is None
    assert db_session.get(VideoDetectionEvent, event.id) is None
    assert db_session.get(AnimalEmbedding, emb.id) is None
    assert db_session.get(ReidMatch, match.id) is None
    assert db_session.get(AnimalIdentity, identity.id) is not None
    assert db_session.get(IdentityReviewLog, review_log.id) is not None
    assert storage.exists("videos/raw/done.mp4") is False
    assert storage.exists("videos/processed/done_out.mp4") is False
    assert storage.exists("videos/thumbs/done.jpg") is False
    assert storage.exists(crop_key) is False


def test_animal_history_individual_delete_and_clear_selected_and_all_preserve_identity_and_unrelated_data(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    crop1 = "reid_crops/h1.jpg"
    crop2 = "reid_crops/h2.jpg"
    crop3 = "reid_crops/h3.jpg"
    other_crop = "reid_crops/other_animal.jpg"

    target_animal = _make_identity(
        db_session,
        animal_code="TIG-301",
        primary_crop_key=crop1,
        total_sightings=3,
        reference_image_count=3,
    )
    unrelated_animal = _make_identity(
        db_session,
        animal_code="ELE-900",
        species="Asian Elephant",
        primary_crop_key=other_crop,
        total_sightings=1,
        reference_image_count=1,
    )
    det1 = _make_image_detection(db_session, storage, image_key="detections/d1.jpg")
    det2 = _make_image_detection(db_session, storage, image_key="detections/d2.jpg")
    cam = CctvCamera(
        camera_code="CAM-DEL-1",
        name="North Trail Cam",
        location_name="Core Beat",
        forest_range="Bandipur",
        district="Bandipur Division",
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        stream_protocol="rtsp",
        stream_url_encrypted="enc",
        masked_stream_hint="rtsp://***",
    )
    db_session.add(cam)
    db_session.flush()
    cctv_ev = CctvDetectionEvent(
        cctv_camera_id=cam.id,
        track_id=5,
        category="animal",
        species_label="Bengal Tiger",
        detector_confidence=0.88,
        species_confidence=0.90,
        bbox={},
        detected_at=datetime.now(timezone.utc),
        latitude=11.66,
        longitude=76.62,
        location_name="Core Beat",
        forest_range="Bandipur",
        snapshot_object_key="cctv/snap1.jpg",
        animal_identity_id=target_animal.id,
        animal_code=target_animal.animal_code,
        dedup_key="cctv-del-1",
    )
    storage.save_bytes("cctv/snap1.jpg", b"snap-bytes", content_type="image/jpeg")
    db_session.add(cctv_ev)
    db_session.flush()

    emb1, _, log1 = _make_embedding_and_match(
        db_session, storage, identity=target_animal, crop_key=crop1, source_type="image", detection_id=det1.id, with_review_log=True
    )
    emb2, _, _ = _make_embedding_and_match(
        db_session, storage, identity=target_animal, crop_key=crop2, source_type="image", detection_id=det2.id
    )
    emb3, match3, _ = _make_embedding_and_match(
        db_session, storage, identity=target_animal, crop_key=crop3, source_type="cctv", cctv_camera_id=cam.id, cctv_event_id=cctv_ev.id
    )
    cctv_ev.embedding_id = emb3.id
    cctv_ev.reid_match_id = match3.id

    other_emb, _, _ = _make_embedding_and_match(
        db_session, storage, identity=unrelated_animal, crop_key=other_crop, source_type="image"
    )
    db_session.commit()

    # 1. Delete single history record (emb1)
    single_resp = client.delete(
        f"/api/v1/animal-intelligence/animals/{target_animal.id}/history/{emb1.id}",
        headers=admin_headers,
    )
    assert single_resp.status_code == 200, single_resp.text
    s_body = single_resp.json()
    assert s_body["preserved_identity"] is True
    assert s_body["remaining_history_count"] == 2
    assert s_body["storage_objects_cleaned"] == 1
    assert storage.exists(crop1) is False
    assert db_session.get(IdentityReviewLog, log1.id) is not None

    # 2. Clear selected history record (emb2)
    sel_resp = client.post(
        f"/api/v1/animal-intelligence/animals/{target_animal.id}/history/clear",
        json={"history_item_ids": [str(emb2.id)], "clear_all": False},
        headers=admin_headers,
    )
    assert sel_resp.status_code == 200, sel_resp.text
    assert sel_resp.json()["cleared_count"] == 1
    assert sel_resp.json()["remaining_history_count"] == 1
    assert storage.exists(crop2) is False

    # 3. Clear ALL remaining history for target_animal
    all_resp = client.post(
        f"/api/v1/animal-intelligence/animals/{target_animal.id}/history/clear",
        json={"clear_all": True},
        headers=admin_headers,
    )
    assert all_resp.status_code == 200, all_resp.text
    a_body = all_resp.json()
    assert a_body["cleared_count"] == 1
    assert a_body["preserved_identity"] is True
    assert a_body["remaining_history_count"] == 0
    assert a_body["updated_reference_image_count"] == 0

    db_session.expire_all()
    # Target identity STILL EXISTS!
    surviving_target = db_session.get(AnimalIdentity, target_animal.id)
    assert surviving_target is not None
    assert surviving_target.animal_code == "TIG-301"
    assert surviving_target.primary_crop_object_key is None
    # Unrelated animal & CCTV event & snapshot STILL EXIST!
    assert db_session.get(AnimalIdentity, unrelated_animal.id) is not None
    assert db_session.get(AnimalEmbedding, other_emb.id) is not None
    assert storage.exists(other_crop) is True
    surviving_cctv = db_session.get(CctvDetectionEvent, cctv_ev.id)
    assert surviving_cctv is not None
    assert surviving_cctv.embedding_id is None
    assert storage.exists("cctv/snap1.jpg") is True


def test_shared_media_is_never_deleted_prematurely_and_linked_sightings_alerts_survive(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    shared_crop = "reid_crops/shared_crop.jpg"
    shared_image = "detections/shared_image.jpg"

    animal_a = _make_identity(db_session, animal_code="TIG-401", primary_crop_key=shared_crop)
    animal_b = _make_identity(db_session, animal_code="TIG-402", primary_crop_key=shared_crop)

    det1 = _make_image_detection(db_session, storage, image_key=shared_image)
    det2 = _make_image_detection(db_session, storage, image_key=shared_image)

    emb_a, _, _ = _make_embedding_and_match(
        db_session, storage, identity=animal_a, crop_key=shared_crop, detection_id=det1.id
    )
    emb_b, _, _ = _make_embedding_and_match(
        db_session, storage, identity=animal_b, crop_key=shared_crop, detection_id=det2.id
    )

    sighting = Sighting(
        sighting_code="SGT-DEL-1",
        species="Bengal Tiger",
        timestamp=datetime.now(timezone.utc),
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        location_name="Bandipur Core",
        forest_range="Bandipur",
        observation_details="Camera trap match",
        observer_name="Ranger A",
        observer_role="RFO",
        animal_detection_id=det1.id,
        animal_identity_id=animal_a.id,
        photo_url=f"/api/v1/detections/{det1.id}/image",
    )
    alert = Alert(
        title="Tiger near boundary",
        message="Detected near village perimeter",
        severity="High",
        species="Bengal Tiger",
        affected_village="Mangala",
        district="Bandipur Division",
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        alert_time="Just now",
        triggered_at=datetime.now(timezone.utc),
        animal_detection_id=det1.id,
        animal_identity_id=animal_a.id,
    )
    db_session.add_all([sighting, alert])
    db_session.commit()

    resp = client.delete(f"/api/v1/detections/{det1.id}?permanent=true", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "deleted"
    assert body["storage_cleaned"] is False
    assert body["storage_objects_preserved"] >= 2

    # Shared files MUST remain in storage
    assert storage.exists(shared_image) is True
    assert storage.exists(shared_crop) is True

    # Linked sighting, alert, other detection, and other animal embedding MUST remain intact
    db_session.expire_all()
    assert db_session.get(AnimalDetection, det1.id) is None
    assert db_session.get(AnimalDetection, det2.id) is not None
    assert db_session.get(AnimalEmbedding, emb_a.id) is None
    assert db_session.get(AnimalEmbedding, emb_b.id) is not None
    preserved_sighting = db_session.get(Sighting, sighting.id)
    assert preserved_sighting is not None
    assert preserved_sighting.animal_detection_id is None
    preserved_alert = db_session.get(Alert, alert.id)
    assert preserved_alert is not None
    assert preserved_alert.animal_detection_id is None


def test_db_rollback_preserves_storage_and_storage_failure_is_queued_and_retryable(
    db_session: Session, tmp_path: Path, monkeypatch
):
    storage_dir = tmp_path / "retry_storage"
    storage = LocalFilesystemStorageBackend(str(storage_dir))
    client, _, settings = _build_client(db_session, tmp_path, storage_override=storage)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # 1. DB commit failure rolls back cleanly without deleting storage
    img_key_rb = "detections/rollback_guard.jpg"
    det_rb = _make_image_detection(db_session, storage, image_key=img_key_rb)
    db_session.commit()

    original_commit = db_session.commit

    def _boom():
        raise RuntimeError("Simulated DB commit failure")

    monkeypatch.setattr(db_session, "commit", _boom)
    fail_resp = client.delete(f"/api/v1/detections/{det_rb.id}?permanent=true", headers=admin_headers)
    monkeypatch.setattr(db_session, "commit", original_commit)

    assert fail_resp.status_code == 500
    assert storage.exists(img_key_rb) is True
    assert db_session.get(AnimalDetection, det_rb.id) is not None

    # 2. Post-commit storage failure is recorded durably and resolves on retry
    img_key_retry = "detections/retry_me.jpg"
    det_retry = _make_image_detection(db_session, storage, image_key=img_key_retry)
    db_session.commit()

    original_delete = storage.delete

    def _flaky_delete(key: str):
        raise OSError("Transient storage I/O error")

    monkeypatch.setattr(storage, "delete", _flaky_delete)
    ok_resp = client.delete(
        f"/api/v1/detections/{det_retry.id}?permanent=true", headers=admin_headers
    )
    monkeypatch.setattr(storage, "delete", original_delete)

    assert ok_resp.status_code == 200, ok_resp.text
    body = ok_resp.json()
    assert body["status"] == "deleted"
    assert body["storage_cleanup_failed"] == 1
    assert storage.exists(img_key_retry) is True

    store = StorageCleanupFailureStore(settings.local_storage_dir)
    pending = store.list_pending()
    assert any(entry["object_key"] == img_key_retry for entry in pending)

    retry_result = store.retry_pending(storage)
    assert retry_result["resolved"] >= 1
    assert retry_result["remaining"] == 0
    assert storage.exists(img_key_retry) is False


def test_rbac_blocks_unauthorized_operator_from_deleting_others_records(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    if db_session.bind is not None and db_session.bind.dialect.name == "sqlite":
        assert db_session.execute(text("PRAGMA foreign_keys")).scalar() == 1

    owner = make_test_user(db_session, role="operator", username="owner_rbac_delete")
    other_operator = make_test_user(db_session, role="operator", username="other_op_rbac_delete")
    assert owner.id != other_operator.id
    owner_id = owner.id
    other_operator_id = other_operator.id
    other_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(other_operator.id), email=other_operator.email, user_id=other_operator_id)}"
    }

    identity = _make_identity(db_session, animal_code="TIG-501")
    det = _make_image_detection(
        db_session, storage, image_key="detections/owned.jpg", uploader_id=owner_id
    )
    emb, _, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=identity,
        crop_key="reid_crops/owned_crop.jpg",
        detection_id=det.id,
    )
    job = _make_video_job(
        db_session,
        storage,
        status="completed",
        uploader_id=owner_id,
        source_key="videos/raw/owned.mp4",
    )
    assert det.uploaded_by_user_id == owner.id
    assert job.uploaded_by_user_id == owner.id
    db_session.commit()

    assert (
        client.delete(f"/api/v1/detections/{det.id}?permanent=true", headers=other_headers).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/detections/videos/{job.id}?permanent=true", headers=other_headers
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/animal-intelligence/animals/{identity.id}/history/{emb.id}",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert db_session.execute(select(AnimalDetection).where(AnimalDetection.id == det.id)).scalar_one() is not None
    assert storage.exists("detections/owned.jpg") is True


def test_deleting_all_detections_for_provisional_animal_removes_empty_card_and_identity(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # 1. Provisional animal cleared via Clear History -> removed from DB & registry list
    prov_clear = _make_identity(
        db_session,
        animal_code="TIG-601",
        verification_status="provisional",
        primary_crop_key="reid_crops/prov_clear.jpg",
    )
    det_clear = _make_image_detection(db_session, storage, image_key="detections/prov_clear.jpg")
    _make_embedding_and_match(
        db_session,
        storage,
        identity=prov_clear,
        crop_key="reid_crops/prov_clear.jpg",
        detection_id=det_clear.id,
    )

    # 2. Provisional animal whose sole image detection is permanently deleted -> removed from DB & registry
    prov_img = _make_identity(
        db_session,
        animal_code="TIG-602",
        verification_status="provisional",
        primary_crop_key="reid_crops/prov_img.jpg",
    )
    det_img = _make_image_detection(db_session, storage, image_key="detections/prov_img.jpg")
    _make_embedding_and_match(
        db_session,
        storage,
        identity=prov_img,
        crop_key="reid_crops/prov_img.jpg",
        detection_id=det_img.id,
    )
    db_session.commit()

    before_list = client.get("/api/v1/animal-intelligence/animals", headers=admin_headers)
    assert before_list.status_code == 200
    assert before_list.json()["total"] == 2

    clear_resp = client.post(
        f"/api/v1/animal-intelligence/animals/{prov_clear.id}/history/clear",
        json={"clear_all": True},
        headers=admin_headers,
    )
    assert clear_resp.status_code == 200, clear_resp.text
    clear_body = clear_resp.json()
    assert clear_body["cleared_count"] == 1
    assert clear_body["identity_removed"] is True
    assert clear_body["preserved_identity"] is False

    img_del_resp = client.delete(
        f"/api/v1/detections/{det_img.id}?permanent=true",
        headers=admin_headers,
    )
    assert img_del_resp.status_code == 200, img_del_resp.text

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, prov_clear.id) is None
    assert db_session.get(AnimalIdentity, prov_img.id) is None

    after_list = client.get("/api/v1/animal-intelligence/animals", headers=admin_headers)
    assert after_list.status_code == 200
    assert after_list.json()["total"] == 0
    assert after_list.json()["items"] == []


def test_partial_deletion_keeps_card_with_updated_counts_and_preserves_referenced_and_confirmed_identities(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # A. Provisional animal with 2 detections -> deleting 1 keeps card with updated count (1)
    partial_animal = _make_identity(
        db_session,
        animal_code="TIG-701",
        verification_status="provisional",
        primary_crop_key="reid_crops/p1.jpg",
        total_sightings=2,
        reference_image_count=2,
    )
    emb_p1, _, _ = _make_embedding_and_match(
        db_session, storage, identity=partial_animal, crop_key="reid_crops/p1.jpg"
    )
    _make_embedding_and_match(
        db_session, storage, identity=partial_animal, crop_key="reid_crops/p2.jpg"
    )

    # B. Provisional animal referenced by a GIS Sighting & Alert -> preserved in DB & registry after Clear History
    referenced_animal = _make_identity(
        db_session,
        animal_code="ELE-702",
        species="Asian Elephant",
        verification_status="provisional",
        primary_crop_key="reid_crops/ref_ele.jpg",
    )
    _make_embedding_and_match(
        db_session, storage, identity=referenced_animal, crop_key="reid_crops/ref_ele.jpg"
    )
    sighting = Sighting(
        sighting_code="SGT-REG-702",
        species="Asian Elephant",
        timestamp=datetime.now(timezone.utc),
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        location_name="Bandipur Edge",
        forest_range="Bandipur",
        observation_details="Verified sighting",
        observer_name="Ranger B",
        observer_role="RFO",
        animal_identity_id=referenced_animal.id,
    )
    alert = Alert(
        title="Elephant boundary alert",
        message="Movement near corridor",
        severity="High",
        species="Asian Elephant",
        affected_village="Mangala",
        district="Bandipur Division",
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        alert_time="Just now",
        triggered_at=datetime.now(timezone.utc),
        animal_identity_id=referenced_animal.id,
    )
    db_session.add_all([sighting, alert])

    # C. Confirmed animal -> NEVER removed even if history is cleared; remains visible in registry
    confirmed_animal = _make_identity(
        db_session,
        animal_code="TIG-703",
        verification_status="confirmed",
        primary_crop_key="reid_crops/conf_tig.jpg",
    )
    _make_embedding_and_match(
        db_session, storage, identity=confirmed_animal, crop_key="reid_crops/conf_tig.jpg"
    )

    # D. Pre-existing empty provisional animal (0 events, 0 refs, 0 sightings) -> excluded from registry list
    empty_orphan = _make_identity(
        db_session,
        animal_code="TIG-704",
        verification_status="provisional",
        primary_crop_key=None,
        total_sightings=0,
        reference_image_count=0,
    )
    db_session.commit()

    # Delete only 1 of 2 detections for partial_animal
    del_one = client.delete(
        f"/api/v1/animal-intelligence/animals/{partial_animal.id}/history/{emb_p1.id}",
        headers=admin_headers,
    )
    assert del_one.status_code == 200, del_one.text
    assert del_one.json()["identity_removed"] is False
    assert del_one.json()["preserved_identity"] is True
    assert del_one.json()["remaining_history_count"] == 1
    assert del_one.json()["updated_reference_image_count"] == 1

    # Clear all history for referenced_animal -> preserved because Sighting & Alert still reference it
    clear_ref = client.post(
        f"/api/v1/animal-intelligence/animals/{referenced_animal.id}/history/clear",
        json={"clear_all": True},
        headers=admin_headers,
    )
    assert clear_ref.status_code == 200, clear_ref.text
    assert clear_ref.json()["identity_removed"] is False
    assert clear_ref.json()["preserved_identity"] is True

    # Clear all history for confirmed_animal -> preserved because verification_status == 'confirmed'
    clear_conf = client.post(
        f"/api/v1/animal-intelligence/animals/{confirmed_animal.id}/history/clear",
        json={"clear_all": True},
        headers=admin_headers,
    )
    assert clear_conf.status_code == 200, clear_conf.text
    assert clear_conf.json()["identity_removed"] is False
    assert clear_conf.json()["preserved_identity"] is True

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, partial_animal.id) is not None
    assert db_session.get(AnimalIdentity, referenced_animal.id) is not None
    assert db_session.get(AnimalIdentity, confirmed_animal.id) is not None
    # Pre-existing empty orphan is NOT auto-deleted on GET reads, only excluded from the registry list
    assert db_session.get(AnimalIdentity, empty_orphan.id) is not None

    reg_resp = client.get("/api/v1/animal-intelligence/animals", headers=admin_headers)
    assert reg_resp.status_code == 200
    reg_body = reg_resp.json()
    codes = {item["animal_code"] for item in reg_body["items"]}
    assert reg_body["total"] == 3
    assert codes == {"TIG-701", "ELE-702", "TIG-703"}
    assert "TIG-704" not in codes
    partial_card = next(item for item in reg_body["items"] if item["animal_code"] == "TIG-701")
    assert partial_card["reference_image_count"] == 1


def test_reid_match_delete_image_removes_source_crop_provisional_identity_is_idempotent_and_no_store(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    owner = make_test_user(db_session, role="operator", username="owner_reid_match_img")
    owner_id = owner.id
    owner_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(owner.id), email=owner.email, user_id=owner_id)}"
    }

    img_key = "detections/review_ele_01.jpg"
    crop_key = "reid_crops/review_ele_01_crop.jpg"
    identity = _make_identity(
        db_session,
        animal_code="ELE-801",
        species="Asian Elephant",
        verification_status="provisional",
        primary_crop_key=crop_key,
    )
    det = _make_image_detection(
        db_session,
        storage,
        image_key=img_key,
        uploader_id=owner_id,
        filename="elephant_cam.jpg",
    )
    emb, match, review_log = _make_embedding_and_match(
        db_session,
        storage,
        identity=identity,
        crop_key=crop_key,
        source_type="image",
        detection_id=det.id,
        with_review_log=True,
    )
    db_session.commit()

    # List endpoint returns can_delete=True for uploader and sets Cache-Control: no-store
    list_before = client.get("/api/v1/animal-intelligence/matches", headers=owner_headers)
    assert list_before.status_code == 200
    assert "no-store" in list_before.headers.get("cache-control", "").lower()
    listed_item = next(item for item in list_before.json()["items"] if item["id"] == str(match.id))
    assert listed_item["can_delete"] is True

    # Delete the review card permanently
    del_resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{match.id}", headers=owner_headers
    )
    assert del_resp.status_code == 200, del_resp.text
    assert "no-store" in del_resp.headers.get("cache-control", "").lower()
    body = del_resp.json()
    assert body["status"] == "deleted"
    assert body["deleted_source_detection"] is True
    assert body["records_deleted"] == 1
    assert body["reid_records_deleted"] == 2
    assert body["identity_removed"] is True
    assert str(identity.id) in body["removed_identity_ids"]
    assert body["storage_objects_cleaned"] == 2
    assert body["storage_cleanup_failed"] == 0

    db_session.expire_all()
    assert db_session.get(ReidMatch, match.id) is None
    assert db_session.get(AnimalEmbedding, emb.id) is None
    assert db_session.get(AnimalDetection, det.id) is None
    assert db_session.get(AnimalIdentity, identity.id) is None
    # Compliance review log must survive with detached match_id and animal_identity_id
    preserved_log = db_session.get(IdentityReviewLog, review_log.id)
    assert preserved_log is not None
    assert preserved_log.match_id is None
    assert preserved_log.animal_identity_id is None
    # Exclusive original image + crop deleted from storage
    assert storage.exists(img_key) is False
    assert storage.exists(crop_key) is False

    # Repeat delete is idempotent and returns already_deleted
    repeat_resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{match.id}", headers=owner_headers
    )
    assert repeat_resp.status_code == 200, repeat_resp.text
    assert repeat_resp.json()["status"] == "already_deleted"

    # Re-query confirms record does not reappear
    list_after = client.get("/api/v1/animal-intelligence/matches", headers=owner_headers)
    assert list_after.status_code == 200
    assert all(item["id"] != str(match.id) for item in list_after.json()["items"])


def test_reid_match_delete_multi_animal_image_preserves_parent_photo_sibling_and_shared_media(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    parent_img = "detections/multi_animal_frame.jpg"
    crop_a = "reid_crops/multi_a_crop.jpg"
    shared_crop = "reid_crops/multi_shared_crop.jpg"

    confirmed_animal = _make_identity(
        db_session,
        animal_code="LEO-810",
        species="Indian Leopard",
        verification_status="confirmed",
        primary_crop_key=crop_a,
    )
    sibling_animal = _make_identity(
        db_session,
        animal_code="LEO-811",
        species="Indian Leopard",
        verification_status="provisional",
        primary_crop_key=shared_crop,
    )
    det = _make_image_detection(
        db_session,
        storage,
        image_key=parent_img,
        detections=[
            {"animal_identity_id": str(confirmed_animal.id), "reid_match_id": "placeholder"},
            {"animal_identity_id": str(sibling_animal.id), "reid_match_id": "sibling"},
        ],
    )
    emb_a, match_a, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=confirmed_animal,
        crop_key=crop_a,
        source_type="image",
        detection_id=det.id,
    )
    emb_b, match_b, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=sibling_animal,
        crop_key=shared_crop,
        source_type="image",
        detection_id=det.id,
    )
    emb_b.detection_item_index = 1
    match_b.detection_item_index = 1
    det.detections = [
        {"reid_match_id": str(match_a.id), "embedding_id": str(emb_a.id), "animal_identity_id": str(confirmed_animal.id)},
        {"reid_match_id": str(match_b.id), "embedding_id": str(emb_b.id), "animal_identity_id": str(sibling_animal.id)},
    ]
    db_session.commit()

    resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{match_a.id}", headers=admin_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "deleted"
    assert body["deleted_source_detection"] is False
    # Confirmed animal MUST NOT be removed even with 0 remaining matches
    assert body["identity_removed"] is False
    assert body["preserved_identity"] is True
    assert body["storage_objects_cleaned"] == 1

    db_session.expire_all()
    assert db_session.get(ReidMatch, match_a.id) is None
    assert db_session.get(AnimalEmbedding, emb_a.id) is None
    assert storage.exists(crop_a) is False
    # Parent image detection, parent photo file, sibling match, and confirmed identity MUST survive
    surviving_det = db_session.get(AnimalDetection, det.id)
    assert surviving_det is not None
    assert storage.exists(parent_img) is True
    assert db_session.get(ReidMatch, match_b.id) is not None
    assert storage.exists(shared_crop) is True
    assert db_session.get(AnimalIdentity, confirmed_animal.id) is not None
    assert surviving_det.detections[0]["reid_match_id"] is None
    assert surviving_det.detections[1]["reid_match_id"] == str(match_b.id)


def test_reid_match_delete_video_preserves_video_files_other_tracks_and_blocks_active_job(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # 1. Active processing video job blocks deleting its Re-ID match with 409 Conflict
    active_job = _make_video_job(
        db_session,
        storage,
        status="processing",
        source_key="videos/raw/running_match.mp4",
        processed_key=None,
        thumb_key=None,
    )
    active_id = _make_identity(
        db_session, animal_code="TIG-820", verification_status="provisional"
    )
    _, active_match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=active_id,
        crop_key="reid_crops/active_vid_crop.jpg",
        source_type="video",
        video_job_id=active_job.id,
    )
    db_session.commit()

    conflict_resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{active_match.id}", headers=admin_headers
    )
    assert conflict_resp.status_code == 409
    assert db_session.get(ReidMatch, active_match.id) is not None
    assert storage.exists("reid_crops/active_vid_crop.jpg") is True

    # 2. Completed video job: deleting 1 match removes only that match/embedding/crop and preserves video & sibling track
    done_job = _make_video_job(
        db_session,
        storage,
        status="completed",
        source_key="videos/raw/completed_match.mp4",
        processed_key="videos/processed/completed_match_out.mp4",
        thumb_key="videos/thumbs/completed_match.jpg",
    )
    track1_identity = _make_identity(
        db_session,
        animal_code="TIG-821",
        verification_status="provisional",
        primary_crop_key="reid_crops/vid_track1.jpg",
    )
    track2_identity = _make_identity(
        db_session,
        animal_code="TIG-822",
        verification_status="provisional",
        primary_crop_key="reid_crops/vid_track2.jpg",
    )
    ev1 = VideoDetectionEvent(
        job_id=done_job.id,
        track_id=1,
        frame_index=5,
        timestamp_seconds=1.2,
        category="animal",
        species_label="Bengal Tiger",
        detector_confidence=0.91,
        species_confidence=0.93,
        bbox={"xmin": 0.1, "ymin": 0.1, "width": 0.2, "height": 0.2},
        animal_identity_id=track1_identity.id,
        animal_code=track1_identity.animal_code,
    )
    ev2 = VideoDetectionEvent(
        job_id=done_job.id,
        track_id=2,
        frame_index=15,
        timestamp_seconds=3.4,
        category="animal",
        species_label="Bengal Tiger",
        detector_confidence=0.88,
        species_confidence=0.90,
        bbox={"xmin": 0.4, "ymin": 0.2, "width": 0.2, "height": 0.2},
        animal_identity_id=track2_identity.id,
        animal_code=track2_identity.animal_code,
    )
    db_session.add_all([ev1, ev2])
    db_session.flush()

    emb1, match1, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=track1_identity,
        crop_key="reid_crops/vid_track1.jpg",
        source_type="video",
        video_job_id=done_job.id,
        video_event_id=ev1.id,
    )
    emb2, match2, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=track2_identity,
        crop_key="reid_crops/vid_track2.jpg",
        source_type="video",
        video_job_id=done_job.id,
        video_event_id=ev2.id,
    )
    ev1.embedding_id = emb1.id
    ev1.reid_match_id = match1.id
    ev2.embedding_id = emb2.id
    ev2.reid_match_id = match2.id
    db_session.commit()

    del_resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{match1.id}", headers=admin_headers
    )
    assert del_resp.status_code == 200, del_resp.text
    body = del_resp.json()
    assert body["status"] == "deleted"
    assert body["deleted_source_detection"] is False
    assert body["storage_objects_cleaned"] == 1

    db_session.expire_all()
    assert db_session.get(ReidMatch, match1.id) is None
    assert db_session.get(AnimalEmbedding, emb1.id) is None
    assert storage.exists("reid_crops/vid_track1.jpg") is False
    # Parent video job + original/processed/thumbnail video files + track 2 MUST survive untouched
    assert db_session.get(VideoDetectionJob, done_job.id) is not None
    assert storage.exists("videos/raw/completed_match.mp4") is True
    assert storage.exists("videos/processed/completed_match_out.mp4") is True
    assert storage.exists("videos/thumbs/completed_match.jpg") is True
    assert db_session.get(ReidMatch, match2.id) is not None
    assert storage.exists("reid_crops/vid_track2.jpg") is True
    refreshed_ev1 = db_session.get(VideoDetectionEvent, ev1.id)
    assert refreshed_ev1 is not None
    assert refreshed_ev1.reid_match_id is None
    assert refreshed_ev1.embedding_id is None
    assert refreshed_ev1.animal_identity_id is None


def test_reid_match_delete_rbac_and_storage_failure_retry(
    db_session: Session, tmp_path: Path, monkeypatch
):
    storage_dir = tmp_path / "match_retry_storage"
    storage = LocalFilesystemStorageBackend(str(storage_dir))
    client, _, settings = _build_client(db_session, tmp_path, storage_override=storage)

    owner = make_test_user(db_session, role="operator", username="owner_reid_match_rbac")
    other_operator = make_test_user(
        db_session, role="operator", username="other_op_reid_match_rbac"
    )
    owner_id = owner.id
    other_operator_id = other_operator.id
    other_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(other_operator.id), email=other_operator.email, user_id=other_operator_id)}"
    }
    reviewer_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='reviewer')}"
    }

    identity = _make_identity(
        db_session, animal_code="EQ-830", species="Equidae Family", verification_status="provisional"
    )
    img_key = "detections/rbac_eq.jpg"
    crop_key = "reid_crops/rbac_eq_crop.jpg"
    det = _make_image_detection(db_session, storage, image_key=img_key, uploader_id=owner_id)
    _, match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=identity,
        crop_key=crop_key,
        source_type="image",
        detection_id=det.id,
    )
    db_session.commit()

    # Unauthorized operator sees can_delete=False and gets 403 Forbidden
    other_list = client.get("/api/v1/animal-intelligence/matches", headers=other_headers)
    assert other_list.status_code == 200
    other_item = next(item for item in other_list.json()["items"] if item["id"] == str(match.id))
    assert other_item["can_delete"] is False

    denied = client.delete(
        f"/api/v1/animal-intelligence/matches/{match.id}", headers=other_headers
    )
    assert denied.status_code == 403
    assert db_session.get(ReidMatch, match.id) is not None
    assert storage.exists(img_key) is True

    # Reviewer deletes while storage transiently fails -> DB commits and storage failure is queued for retry
    original_delete = storage.delete

    def _boom_delete(key: str):
        raise OSError("Simulated storage deletion failure")

    monkeypatch.setattr(storage, "delete", _boom_delete)
    ok_resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{match.id}", headers=reviewer_headers
    )
    monkeypatch.setattr(storage, "delete", original_delete)

    assert ok_resp.status_code == 200, ok_resp.text
    body = ok_resp.json()
    assert body["status"] == "deleted"
    assert body["storage_cleanup_failed"] == 2
    assert db_session.get(ReidMatch, match.id) is None

    store = StorageCleanupFailureStore(settings.local_storage_dir)
    pending_keys = {entry["object_key"] for entry in store.list_pending()}
    assert img_key in pending_keys
    assert crop_key in pending_keys

    retry_res = store.retry_pending(storage)
    assert retry_res["resolved"] >= 2
    assert retry_res["remaining"] == 0
    assert storage.exists(img_key) is False
    assert storage.exists(crop_key) is False


def test_generated_alert_ids_operational_safety_check_preserves_media_without_500_on_reid_match_delete(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    img_key = "detections/alert_linked_ele.jpg"
    crop_key = "reid_crops/alert_linked_ele_crop.jpg"
    identity = _make_identity(
        db_session,
        animal_code="ELE-901",
        species="Asian Elephant",
        verification_status="provisional",
        primary_crop_key=crop_key,
    )
    alert = Alert(
        title="Elephant near village boundary",
        message="Triggered via generated_alert_ids linkage",
        severity="High",
        species="Asian Elephant",
        affected_village="Mangala",
        district="Bandipur Division",
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        alert_time="Just now",
        triggered_at=datetime.now(timezone.utc),
    )
    db_session.add(alert)
    db_session.flush()

    det = _make_image_detection(db_session, storage, image_key=img_key)
    det.generated_alert_ids = [str(alert.id)]
    _, match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=identity,
        crop_key=crop_key,
        source_type="image",
        detection_id=det.id,
    )
    db_session.commit()

    # Must NOT raise AttributeError / 500; must inspect AnimalDetection.generated_alert_ids and preserve source media
    resp = client.delete(
        f"/api/v1/animal-intelligence/matches/{match.id}", headers=admin_headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "deleted"
    assert body["storage_objects_preserved"] >= 1
    assert "linked alert" in (body["storage_preserved_reason"] or "").lower()
    assert storage.exists(img_key) is True
    assert storage.exists(crop_key) is False
    db_session.expire_all()
    assert db_session.get(Alert, alert.id) is not None


def test_registry_identity_permanent_delete_removes_provisional_exclusive_records_and_preserves_shared_and_video(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    owner = make_test_user(db_session, role="operator", username="owner_registry_delete")
    other_operator = make_test_user(
        db_session, role="operator", username="other_op_registry_delete"
    )
    owner_id = owner.id
    other_operator_id = other_operator.id
    owner_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(owner.id), email=owner.email, user_id=owner_id)}"
    }
    other_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(other_operator.id), email=other_operator.email, user_id=other_operator_id)}"
    }
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # 1. Provisional identity with exclusive image + completed video track + shared crop with unrelated animal
    exclusive_img = "detections/reg_ele004.jpg"
    exclusive_crop = "reid_crops/reg_ele004_crop.jpg"
    shared_crop = "reid_crops/reg_shared_crop.jpg"

    target = _make_identity(
        db_session,
        animal_code="ELE-004",
        species="Asian Elephant",
        verification_status="provisional",
        primary_crop_key=exclusive_crop,
    )
    unrelated = _make_identity(
        db_session,
        animal_code="CAN-002",
        species="Indian Leopard",
        verification_status="provisional",
        primary_crop_key=shared_crop,
    )
    det = _make_image_detection(
        db_session, storage, image_key=exclusive_img, uploader_id=owner_id
    )
    emb_img, match_img, review_log = _make_embedding_and_match(
        db_session,
        storage,
        identity=target,
        crop_key=exclusive_crop,
        source_type="image",
        detection_id=det.id,
        with_review_log=True,
    )
    video_job = _make_video_job(
        db_session,
        storage,
        status="completed",
        uploader_id=owner_id,
        source_key="videos/raw/reg_ele_clip.mp4",
        processed_key="videos/processed/reg_ele_clip_out.mp4",
        thumb_key="videos/thumbs/reg_ele_clip.jpg",
    )
    vid_ev = VideoDetectionEvent(
        job_id=video_job.id,
        track_id=1,
        frame_index=12,
        timestamp_seconds=2.0,
        category="animal",
        species_label="Asian Elephant",
        detector_confidence=0.92,
        species_confidence=0.94,
        bbox={"xmin": 0.1, "ymin": 0.1, "width": 0.3, "height": 0.3},
        animal_identity_id=target.id,
        animal_code=target.animal_code,
    )
    db_session.add(vid_ev)
    db_session.flush()
    emb_vid, match_vid, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=target,
        crop_key=shared_crop,
        source_type="video",
        video_job_id=video_job.id,
        video_event_id=vid_ev.id,
    )
    vid_ev.embedding_id = emb_vid.id
    vid_ev.reid_match_id = match_vid.id

    # Unrelated animal also references shared_crop
    other_emb, other_match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=unrelated,
        crop_key=shared_crop,
        source_type="image",
    )
    db_session.commit()

    # Unauthorized operator sees can_delete=False and gets 403
    other_list = client.get("/api/v1/animal-intelligence/animals", headers=other_headers)
    assert other_list.status_code == 200
    other_card = next(item for item in other_list.json()["items"] if item["id"] == str(target.id))
    assert other_card["can_delete"] is False
    assert (
        client.delete(
            f"/api/v1/animal-intelligence/animals/{target.id}", headers=other_headers
        ).status_code
        == 403
    )

    # Uploader sees can_delete=True and deletes successfully
    owner_list = client.get("/api/v1/animal-intelligence/animals", headers=owner_headers)
    assert owner_list.status_code == 200
    owner_card = next(item for item in owner_list.json()["items"] if item["id"] == str(target.id))
    assert owner_card["can_delete"] is True

    del_resp = client.delete(
        f"/api/v1/animal-intelligence/animals/{target.id}", headers=owner_headers
    )
    assert del_resp.status_code == 200, del_resp.text
    assert "no-store" in del_resp.headers.get("cache-control", "").lower()
    body = del_resp.json()
    assert body["status"] == "deleted"
    assert body["animal_code"] == "ELE-004"
    assert body["source_detections_deleted"] == 1
    assert body["reid_records_deleted"] == 4
    assert body["storage_objects_cleaned"] == 2
    assert body["storage_objects_preserved"] == 1

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, target.id) is None
    assert db_session.get(AnimalDetection, det.id) is None
    assert db_session.get(AnimalEmbedding, emb_img.id) is None
    assert db_session.get(AnimalEmbedding, emb_vid.id) is None
    assert db_session.get(ReidMatch, match_img.id) is None
    assert db_session.get(ReidMatch, match_vid.id) is None
    # Exclusive files deleted; shared crop & video files preserved
    assert storage.exists(exclusive_img) is False
    assert storage.exists(exclusive_crop) is False
    assert storage.exists(shared_crop) is True
    assert storage.exists("videos/raw/reg_ele_clip.mp4") is True
    assert storage.exists("videos/processed/reg_ele_clip_out.mp4") is True
    # Video job, detached video event, unrelated animal, and compliance review log survive
    assert db_session.get(VideoDetectionJob, video_job.id) is not None
    refreshed_vev = db_session.get(VideoDetectionEvent, vid_ev.id)
    assert refreshed_vev is not None
    assert refreshed_vev.animal_identity_id is None
    assert db_session.get(AnimalIdentity, unrelated.id) is not None
    assert db_session.get(AnimalEmbedding, other_emb.id) is not None
    assert db_session.get(ReidMatch, other_match.id) is not None
    preserved_log = db_session.get(IdentityReviewLog, review_log.id)
    assert preserved_log is not None
    assert preserved_log.animal_identity_id is None

    # Repeat delete is idempotent
    repeat = client.delete(
        f"/api/v1/animal-intelligence/animals/{target.id}", headers=admin_headers
    )
    assert repeat.status_code == 200
    assert repeat.json()["status"] == "already_deleted"


def test_registry_identity_delete_blocks_protected_confirmed_sighting_alert_cctv_and_active_video(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    # 1. Confirmed identity with active embedding -> 409 Conflict
    confirmed = _make_identity(
        db_session,
        animal_code="TIG-950",
        verification_status="confirmed",
        primary_crop_key="reid_crops/conf_950.jpg",
    )
    _make_embedding_and_match(
        db_session, storage, identity=confirmed, crop_key="reid_crops/conf_950.jpg"
    )

    # 2. Provisional identity linked to GIS Sighting + Alert -> 409 Conflict
    ops_animal = _make_identity(
        db_session,
        animal_code="ELE-951",
        species="Asian Elephant",
        verification_status="provisional",
        primary_crop_key="reid_crops/ops_951.jpg",
    )
    _make_embedding_and_match(
        db_session, storage, identity=ops_animal, crop_key="reid_crops/ops_951.jpg"
    )
    sighting = Sighting(
        sighting_code="SGT-BLK-951",
        species="Asian Elephant",
        timestamp=datetime.now(timezone.utc),
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        location_name="Bandipur Corridor",
        forest_range="Bandipur",
        observation_details="Active herd sighting",
        observer_name="Ranger K",
        observer_role="RFO",
        animal_identity_id=ops_animal.id,
    )
    alert = Alert(
        title="Corridor movement alert",
        message="Elephant near perimeter",
        severity="High",
        species="Asian Elephant",
        affected_village="Mangala",
        district="Bandipur Division",
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        alert_time="Just now",
        triggered_at=datetime.now(timezone.utc),
        animal_identity_id=ops_animal.id,
    )
    db_session.add_all([sighting, alert])

    # 3. Provisional identity linked to CCTV event -> 409 Conflict
    cctv_animal = _make_identity(
        db_session,
        animal_code="LEO-952",
        species="Indian Leopard",
        verification_status="provisional",
        primary_crop_key="reid_crops/cctv_952.jpg",
    )
    cam = CctvCamera(
        camera_code="CAM-BLK-952",
        name="East Gate Cam",
        location_name="East Gate",
        forest_range="Bandipur",
        district="Bandipur Division",
        latitude=11.66,
        longitude=76.62,
        geom="POINT(76.62 11.66)",
        stream_protocol="rtsp",
        stream_url_encrypted="enc",
        masked_stream_hint="rtsp://***",
    )
    db_session.add(cam)
    db_session.flush()
    cctv_ev = CctvDetectionEvent(
        cctv_camera_id=cam.id,
        track_id=9,
        category="animal",
        species_label="Indian Leopard",
        detector_confidence=0.90,
        species_confidence=0.92,
        bbox={},
        detected_at=datetime.now(timezone.utc),
        latitude=11.66,
        longitude=76.62,
        location_name="East Gate",
        forest_range="Bandipur",
        snapshot_object_key="cctv/blk_snap.jpg",
        animal_identity_id=cctv_animal.id,
        animal_code=cctv_animal.animal_code,
        dedup_key="cctv-blk-952",
    )
    db_session.add(cctv_ev)
    db_session.commit()

    r1 = client.delete(
        f"/api/v1/animal-intelligence/animals/{confirmed.id}", headers=admin_headers
    )
    assert r1.status_code == 409
    assert "confirmed animal identity protection" in r1.json()["detail"].lower()

    r2 = client.delete(
        f"/api/v1/animal-intelligence/animals/{ops_animal.id}", headers=admin_headers
    )
    assert r2.status_code == 409
    detail2 = r2.json()["detail"].lower()
    assert "gis sighting" in detail2
    assert "conflict alert" in detail2

    r3 = client.delete(
        f"/api/v1/animal-intelligence/animals/{cctv_animal.id}", headers=admin_headers
    )
    assert r3.status_code == 409
    assert "cctv" in r3.json()["detail"].lower()

    # Every protected identity, sighting, alert, CCTV event, and crop MUST remain intact
    db_session.expire_all()
    assert db_session.get(AnimalIdentity, confirmed.id) is not None
    assert db_session.get(AnimalIdentity, ops_animal.id) is not None
    assert db_session.get(AnimalIdentity, cctv_animal.id) is not None
    assert db_session.get(Sighting, sighting.id) is not None
    assert db_session.get(Alert, alert.id) is not None
    assert db_session.get(CctvDetectionEvent, cctv_ev.id) is not None
    assert storage.exists("reid_crops/conf_950.jpg") is True
    assert storage.exists("reid_crops/ops_951.jpg") is True


def test_leo001_delete_targets_exact_uuid_never_can001_and_preserves_5_audit_review_logs(
    db_session: Session, tmp_path: Path
):
    client, storage, settings = _build_client(db_session, tmp_path)
    admin_headers = {"Authorization": f"Bearer {make_test_token(settings, role='admin')}"}

    can_001 = _make_identity(
        db_session,
        animal_code="CAN-001",
        species="Domestic Dog",
        verification_status="confirmed",
        primary_crop_key="reid_crops/can_001_crop.jpg",
    )
    leo_001 = _make_identity(
        db_session,
        animal_code="LEO-001",
        species="Indian Leopard",
        verification_status="provisional",
        primary_crop_key="reid_crops/leo_001_crop.jpg",
    )
    can_emb, can_match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=can_001,
        crop_key="reid_crops/can_001_crop.jpg",
        source_type="image",
    )
    leo_det = _make_image_detection(
        db_session, storage, image_key="detections/leo_001_photo.jpg"
    )
    leo_emb, leo_match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=leo_001,
        crop_key="reid_crops/leo_001_crop.jpg",
        source_type="image",
        detection_id=leo_det.id,
    )
    audit_log_ids = []
    for idx in range(5):
        log = IdentityReviewLog(
            match_id=can_match.id,
            animal_identity_id=can_001.id,
            action="confirm",
            reviewed_by=f"reviewer-{idx}@wicps.local",
            reason=f"Verified CAN-001 evidence #{idx + 1}",
        )
        db_session.add(log)
        db_session.flush()
        audit_log_ids.append(log.id)
    db_session.commit()

    # 1. If a mismatched expected_animal_code (LEO-001) is sent against CAN-001's UUID, reject with 409
    mismatch_resp = client.delete(
        f"/api/v1/animal-intelligence/animals/{can_001.id}?expected_animal_code=LEO-001",
        headers=admin_headers,
    )
    assert mismatch_resp.status_code == 409
    assert "target mismatch" in mismatch_resp.json()["detail"].lower()
    assert "CAN-001" in mismatch_resp.json()["detail"]

    # 2. Deleting LEO-001 with LEO-001's actual UUID removes ONLY LEO-001 and leaves CAN-001 + 5 audit logs untouched
    leo_resp = client.delete(
        f"/api/v1/animal-intelligence/animals/{leo_001.id}?expected_animal_code=LEO-001",
        headers=admin_headers,
    )
    assert leo_resp.status_code == 200, leo_resp.text
    leo_body = leo_resp.json()
    assert leo_body["status"] == "deleted"
    assert leo_body["id"] == str(leo_001.id)
    assert leo_body["animal_code"] == "LEO-001"

    # 3. Deleting protected CAN-001 remains blocked with HTTP 409 citing 5 audit review log(s)
    can_resp = client.delete(
        f"/api/v1/animal-intelligence/animals/{can_001.id}?expected_animal_code=CAN-001",
        headers=admin_headers,
    )
    assert can_resp.status_code == 409
    can_detail = can_resp.json()["detail"]
    assert "CAN-001" in can_detail
    assert "5 audit review log(s)" in can_detail

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, leo_001.id) is None
    assert db_session.get(AnimalEmbedding, leo_emb.id) is None
    assert db_session.get(ReidMatch, leo_match.id) is None
    assert db_session.get(AnimalDetection, leo_det.id) is None
    assert storage.exists("reid_crops/leo_001_crop.jpg") is False
    assert storage.exists("detections/leo_001_photo.jpg") is False

    # CAN-001 and all 5 audit review logs MUST remain completely intact
    assert db_session.get(AnimalIdentity, can_001.id) is not None
    assert db_session.get(AnimalEmbedding, can_emb.id) is not None
    assert db_session.get(ReidMatch, can_match.id) is not None
    for log_id in audit_log_ids:
        assert db_session.get(IdentityReviewLog, log_id) is not None


def test_vercel_frontend_origin_cors_preflight_delete_409_and_429_headers(
    db_session: Session, tmp_path: Path
):
    vercel_origin = "https://wildlife-intelligence-conflict-pred.vercel.app"
    storage = LocalFilesystemStorageBackend(tmp_path / "storage")
    settings = make_test_settings(
        local_storage_dir=str(tmp_path / "storage"),
        cors_origins=vercel_origin,
        rate_limit_requests=2,
        rate_limit_window_seconds=60,
    )
    app = create_application(settings)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_storage_backend] = lambda: storage
    admin_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='admin')}",
        "Origin": vercel_origin,
    }

    protected = _make_identity(
        db_session,
        animal_code="CAN-990",
        species="Domestic Dog",
        verification_status="confirmed",
    )
    _, match, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=protected,
        crop_key="reid_crops/can_990.jpg",
        source_type="image",
    )
    db_session.add(
        IdentityReviewLog(
            match_id=match.id,
            animal_identity_id=protected.id,
            action="confirm",
            reviewed_by="admin@wicps.local",
            reason="Confirmed profile",
        )
    )
    db_session.commit()

    with TestClient(app) as client:
        # 1. OPTIONS preflight for DELETE with Authorization + Cache-Control succeeds for Vercel origin
        preflight = client.options(
            f"/api/v1/animal-intelligence/animals/{protected.id}",
            headers={
                "Origin": vercel_origin,
                "Access-Control-Request-Method": "DELETE",
                "Access-Control-Request-Headers": "Authorization, Cache-Control",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == vercel_origin
        assert "DELETE" in (preflight.headers.get("access-control-allow-methods") or "")
        assert preflight.headers.get("access-control-allow-credentials") == "true"

        # 2. HTTP 409 response includes CORS headers so browser reads the exact protection detail
        conflict = client.delete(
            f"/api/v1/animal-intelligence/animals/{protected.id}?expected_animal_code=CAN-990",
            headers=admin_headers,
        )
        assert conflict.status_code == 409
        assert conflict.headers.get("access-control-allow-origin") == vercel_origin

        # 3. Rate-limited HTTP 429 response ALSO includes CORS headers (CORSMiddleware wraps RateLimitMiddleware)
        client.get("/api/v1/animal-intelligence/animals", headers=admin_headers)
        rate_limited = client.get("/api/v1/animal-intelligence/animals", headers=admin_headers)
        assert rate_limited.status_code == 429
        assert rate_limited.headers.get("access-control-allow-origin") == vercel_origin


def test_storage_backend_public_class_alias_and_crud_operations(tmp_path: Path):
    """Both LocalFilesystemStorageBackend and FilesystemObjectStorage remain supported without duplication."""
    assert LocalFilesystemStorageBackend is FilesystemObjectStorage
    assert issubclass(LocalFilesystemStorageBackend, ObjectStorageBackend)

    root_dir = tmp_path / "storage_root"
    settings = make_test_settings(local_storage_dir=str(root_dir), storage_backend="filesystem")
    built = build_storage_backend(settings)
    assert isinstance(built, FilesystemObjectStorage)
    assert isinstance(built, LocalFilesystemStorageBackend)
    assert built.root_dir == root_dir.resolve()

    storage = LocalFilesystemStorageBackend(root_dir)

    # Create via both put_bytes and save_bytes
    key_a = storage.put_bytes("detections/tiger_a.jpg", b"tiger-a-bytes", "image/jpeg")
    key_b = storage.save_bytes(
        "detections/leopard_b.jpg", b"leopard-b-bytes", content_type="image/jpeg"
    )
    assert key_a == "detections/tiger_a.jpg"
    assert key_b == "detections/leopard_b.jpg"

    # Read, size, byte-range, put_file, and download_to_file
    assert storage.exists(key_a) is True
    assert storage.get_bytes(key_a) == b"tiger-a-bytes"
    assert storage.get_size(key_a) == len(b"tiger-a-bytes")
    assert storage.get_byte_range(key_a, 0, 4) == b"tiger"

    src_file = tmp_path / "upload_source.bin"
    src_file.write_bytes(b"uploaded-from-file")
    key_c = storage.put_file("videos/clip.mp4", src_file, content_type="video/mp4")
    downloaded = storage.download_to_file(key_c, tmp_path / "downloaded.bin")
    assert downloaded.read_bytes() == b"uploaded-from-file"

    # Deleting one object must not affect unrelated files
    storage.delete(key_a)
    assert storage.exists(key_a) is False
    assert storage.exists(key_b) is True
    assert storage.get_bytes(key_b) == b"leopard-b-bytes"
    assert storage.get_bytes(key_c) == b"uploaded-from-file"

    # Deleting a nonexistent key is idempotent
    storage.delete("detections/does_not_exist.jpg")
    storage.delete(key_a)

    # Deleting a directory key must raise rather than silently reporting success
    with pytest.raises(ValueError, match="directory"):
        storage.delete("detections")
    assert (root_dir / "detections").is_dir()
    assert storage.exists(key_b) is True


@pytest.mark.parametrize(
    "unsafe_key",
    [
        "../outside.txt",
        "detections/../../outside.txt",
        "/etc/passwd",
        "/outside.txt",
        "\\etc\\passwd",
        "detections\\..\\outside.txt",
        "%2e%2e/outside.txt",
        ".",
        "detections/./file.jpg",
        "detections//file.jpg",
        "detections/",
        "",
        "   ",
        "detections/bad\x00key.jpg",
        "detections/bad\nkey.jpg",
    ],
)
def test_local_filesystem_storage_rejects_path_traversal_and_unsafe_keys(
    tmp_path: Path, unsafe_key: str
):
    outside_file = tmp_path / "outside.txt"
    outside_file.write_bytes(b"sensitive-outside-content")

    storage = LocalFilesystemStorageBackend(tmp_path / "storage_root")
    src_file = tmp_path / "src.bin"
    src_file.write_bytes(b"payload")

    with pytest.raises(ValueError):
        storage.put_bytes(unsafe_key, b"overwrite")
    with pytest.raises(ValueError):
        storage.save_bytes(unsafe_key, b"overwrite")
    with pytest.raises(ValueError):
        storage.put_file(unsafe_key, src_file)
    with pytest.raises(ValueError):
        storage.get_bytes(unsafe_key)
    with pytest.raises(ValueError):
        storage.delete(unsafe_key)
    with pytest.raises(ValueError):
        storage.download_to_file(unsafe_key, tmp_path / "out.bin")
    assert storage.exists(unsafe_key) is False
    assert outside_file.read_bytes() == b"sensitive-outside-content"


def test_local_filesystem_storage_blocks_symlink_escape_and_internal_redirection(
    tmp_path: Path,
):
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_bytes(b"do-not-touch")

    root_dir = tmp_path / "storage_root"
    storage = LocalFilesystemStorageBackend(root_dir)
    sibling_key = storage.put_bytes("detections/keep.jpg", b"keep-original", "image/jpeg")

    escape_file_link = root_dir / "escape_file.txt"
    escape_dir_link = root_dir / "escape_dir"
    internal_link = root_dir / "detections" / "alias_keep.jpg"
    tmp_symlink = root_dir / "detections" / "target.jpg.tmp"

    try:
        os.symlink(outside_file, escape_file_link)
        os.symlink(outside_dir, escape_dir_link, target_is_directory=True)
        os.symlink(root_dir / sibling_key, internal_link)
        os.symlink(outside_file, tmp_symlink)
    except OSError as exc:
        pytest.skip(f"OS does not permit creating symlinks in test environment: {exc}")

    # Direct symlink escaping storage root
    for op in (
        lambda: storage.delete("escape_file.txt"),
        lambda: storage.get_bytes("escape_file.txt"),
        lambda: storage.put_bytes("escape_file.txt", b"hacked"),
    ):
        with pytest.raises(ValueError, match="Symlink"):
            op()
    assert storage.exists("escape_file.txt") is False
    assert outside_file.read_bytes() == b"do-not-touch"

    # Symlinked directory pointing outside storage root
    for op in (
        lambda: storage.delete("escape_dir/secret.txt"),
        lambda: storage.get_bytes("escape_dir/secret.txt"),
        lambda: storage.put_bytes("escape_dir/new.txt", b"hacked"),
    ):
        with pytest.raises(ValueError, match="Symlink"):
            op()
    assert storage.exists("escape_dir/secret.txt") is False
    assert outside_file.read_bytes() == b"do-not-touch"

    # Internal symlink redirecting to an unrelated sibling file inside storage root
    with pytest.raises(ValueError, match="Symlink"):
        storage.delete("detections/alias_keep.jpg")
    with pytest.raises(ValueError, match="Symlink"):
        storage.put_bytes("detections/alias_keep.jpg", b"overwritten")
    assert storage.exists("detections/alias_keep.jpg") is False
    assert storage.get_bytes(sibling_key) == b"keep-original"

    # Pre-existing symlink at .tmp staging path must be rejected on write
    with pytest.raises(ValueError, match="Symlink"):
        storage.put_bytes("detections/target.jpg", b"overwrite-via-tmp")
    assert outside_file.read_bytes() == b"do-not-touch"


def test_s3_storage_backend_compatibility_and_failed_deletion_handling(monkeypatch):
    """S3/Tigris storage abstraction preserves save_bytes/put_bytes/delete and surfaces deletion errors."""
    stored: dict[tuple[str, str], bytes] = {}
    fail_next_delete = False

    class FakeS3Client:
        def put_object(self, Bucket, Key, Body, ContentType):
            stored[(Bucket, Key)] = Body

        def get_object(self, Bucket, Key):
            if (Bucket, Key) not in stored:
                raise ClientError(
                    {"Error": {"Code": "NoSuchKey", "Message": "Not found"}},
                    "GetObject",
                )
            return {"Body": io.BytesIO(stored[(Bucket, Key)])}

        def head_object(self, Bucket, Key):
            if (Bucket, Key) not in stored:
                raise ClientError(
                    {"Error": {"Code": "404", "Message": "Not found"}},
                    "HeadObject",
                )
            return {"ContentLength": len(stored[(Bucket, Key)])}

        def delete_object(self, Bucket, Key):
            if fail_next_delete:
                raise ClientError(
                    {"Error": {"Code": "AccessDenied", "Message": "Delete denied"}},
                    "DeleteObject",
                )
            stored.pop((Bucket, Key), None)

    monkeypatch.setattr("app.services.storage.boto3.client", lambda *a, **kw: FakeS3Client())
    s3 = S3ObjectStorage(
        bucket="wicps-prod-media",
        endpoint_url="https://fly.storage.tigris.dev",
        access_key_id="tid_test_key",
        secret_access_key="tsec_test_secret",
    )

    key = s3.save_bytes("detections/s3_item.jpg", b"s3-image-bytes", content_type="image/jpeg")
    assert key == "detections/s3_item.jpg"
    assert s3.exists(key) is True
    assert s3.get_bytes(key) == b"s3-image-bytes"

    # Invalid keys are rejected before any S3 call
    with pytest.raises(ValueError):
        s3.delete("../escape.jpg")
    with pytest.raises(ValueError):
        s3.delete("/etc/passwd")

    # Failed S3 deletion raises ObjectStorageError rather than silently succeeding
    fail_next_delete = True
    with pytest.raises(ObjectStorageError, match="AccessDenied"):
        s3.delete(key)
    assert s3.exists(key) is True

    # Normal S3 deletion succeeds cleanly
    fail_next_delete = False
    s3.delete(key)
    assert s3.exists(key) is False


def test_reid_match_delete_preserves_verified_identity_referenced_provisional_and_shared_crop(
    db_session: Session, tmp_path: Path
):
    """Deleting the last match on a verified identity or shared crop never removes verified/referenced profiles or shared files."""
    client, storage, settings = _build_client(db_session, tmp_path)
    owner = make_test_user(db_session, role="operator", username="owner_verified_shared_guard")
    owner_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', subject=str(owner.id), email=owner.email, user_id=owner.id)}"
    }

    shared_crop = "reid_crops/shared_verified_provisional_crop.jpg"
    verified_img = "detections/verified_only.jpg"
    prov_img_1 = "detections/prov_multi_1.jpg"
    prov_img_2 = "detections/prov_multi_2.jpg"

    verified_identity = _make_identity(
        db_session,
        animal_code="TIG-950",
        species="Bengal Tiger",
        verification_status="verified",
        primary_crop_key=shared_crop,
    )
    provisional_with_two = _make_identity(
        db_session,
        animal_code="ELE-951",
        species="Asian Elephant",
        verification_status="provisional",
        primary_crop_key=shared_crop,
        total_sightings=2,
        reference_image_count=2,
    )

    det_verified = _make_image_detection(
        db_session, storage, image_key=verified_img, uploader_id=owner.id
    )
    _, match_verified, verified_log = _make_embedding_and_match(
        db_session,
        storage,
        identity=verified_identity,
        crop_key=shared_crop,
        source_type="image",
        detection_id=det_verified.id,
        with_review_log=True,
    )

    det_prov_1 = _make_image_detection(
        db_session, storage, image_key=prov_img_1, uploader_id=owner.id
    )
    _, match_prov_1, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=provisional_with_two,
        crop_key=shared_crop,
        source_type="image",
        detection_id=det_prov_1.id,
    )
    det_prov_2 = _make_image_detection(
        db_session, storage, image_key=prov_img_2, uploader_id=owner.id
    )
    _, match_prov_2, _ = _make_embedding_and_match(
        db_session,
        storage,
        identity=provisional_with_two,
        crop_key=shared_crop,
        source_type="image",
        detection_id=det_prov_2.id,
    )
    db_session.commit()

    # 1. Deleting sole match on verified identity preserves verified identity, audit log, and shared crop
    resp_ver = client.delete(
        f"/api/v1/animal-intelligence/matches/{match_verified.id}", headers=owner_headers
    )
    assert resp_ver.status_code == 200, resp_ver.text
    ver_body = resp_ver.json()
    assert ver_body["status"] == "deleted"
    assert ver_body["identity_removed"] is False
    assert ver_body["preserved_identity"] is True
    assert ver_body["storage_objects_cleaned"] == 1
    assert ver_body["storage_objects_preserved"] == 1

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, verified_identity.id) is not None
    assert db_session.get(IdentityReviewLog, verified_log.id) is not None
    assert storage.exists(verified_img) is False
    assert storage.exists(shared_crop) is True

    # 2. Deleting 1 of 2 matches on provisional identity preserves identity and shared crop
    resp_prov_1 = client.delete(
        f"/api/v1/animal-intelligence/matches/{match_prov_1.id}", headers=owner_headers
    )
    assert resp_prov_1.status_code == 200, resp_prov_1.text
    prov1_body = resp_prov_1.json()
    assert prov1_body["identity_removed"] is False
    assert prov1_body["preserved_identity"] is True

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, provisional_with_two.id) is not None
    assert db_session.get(ReidMatch, match_prov_2.id) is not None
    assert storage.exists(shared_crop) is True

    # 3. Deleting the final match removes the now-empty provisional identity and cleans the last crop
    resp_prov_2 = client.delete(
        f"/api/v1/animal-intelligence/matches/{match_prov_2.id}", headers=owner_headers
    )
    assert resp_prov_2.status_code == 200, resp_prov_2.text
    prov2_body = resp_prov_2.json()
    assert prov2_body["identity_removed"] is True
    assert str(provisional_with_two.id) in prov2_body["removed_identity_ids"]

    db_session.expire_all()
    assert db_session.get(AnimalIdentity, provisional_with_two.id) is None
    assert db_session.get(AnimalIdentity, verified_identity.id) is not None
    assert storage.exists(shared_crop) is False






