from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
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
from app.services.storage import LocalFilesystemStorageBackend, get_storage_backend
from tests.conftest import make_test_settings, make_test_token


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
) -> AnimalDetection:
    storage.save_bytes(image_key, b"\xff\xd8\xff\xe0fake-jpeg-bytes", content_type="image/jpeg")
    rec = AnimalDetection(
        source_filename=filename,
        content_type="image/jpeg",
        file_size_bytes=20,
        width=640,
        height=480,
        image_object_key=image_key,
        storage_backend="local",
        processing_status="completed",
        detection_count=1,
        animal_count=1,
        primary_species="Bengal Tiger",
        primary_confidence=0.92,
        detector_model="megadetector",
        classifier_model="speciesnet",
        inference_duration_ms=42,
        detections_json=[],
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
        detection_item_index=0,
        animal_identity_id=identity.id,
        crop_object_key=crop_key,
        species=identity.species,
        model_name="megadescriptor",
        model_version="v1",
        embedding_dim=4,
        embedding_json=[0.5, 0.5, 0.5, 0.5],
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
        detection_item_index=0,
        species=identity.species,
        matched_animal_id=identity.id,
        similarity_score=0.91,
        decision="auto_matched",
        review_status="approved",
        top_candidates_json=[],
        crop_object_key=crop_key,
        model_version="v1",
        thresholds_snapshot_json={},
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
        storage_backend="local",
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
    owner_id = uuid.uuid4()
    headers = {"Authorization": f"Bearer {make_test_token(settings, role='operator', user_id=owner_id)}"}

    img_key = "detections/unreferenced_tiger.jpg"
    crop_key = "reid_crops/unreferenced_tiger_crop.jpg"
    identity = _make_identity(db_session, animal_code="TIG-201", primary_crop_key=crop_key)
    det = _make_image_detection(db_session, storage, image_key=img_key, uploader_id=owner_id)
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
        bbox_json={"xmin": 0.1, "ymin": 0.1, "width": 0.3, "height": 0.3},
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
        stream_protocol="rtsp",
        encrypted_stream_url="enc",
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
        bbox_json={},
        detected_at=datetime.now(timezone.utc),
        latitude=11.66,
        longitude=76.62,
        location_name="Core Beat",
        forest_range="Bandipur",
        snapshot_object_key="cctv/snap1.jpg",
        animal_identity_id=target_animal.id,
        animal_code=target_animal.animal_code,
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
    owner_id = uuid.uuid4()
    other_operator_id = uuid.uuid4()
    other_headers = {
        "Authorization": f"Bearer {make_test_token(settings, role='operator', user_id=other_operator_id)}"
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

