"""Targeted unit tests for Night Watch CCTV animal crop capture, persistence, and authenticated serving.

All storage and ML dependencies are mocked/in-memory; no external services or real RTSP streams are used.
"""

from __future__ import annotations

from datetime import datetime, timezone
import io
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.api.routes import cctv as cctv_routes
from app.core.config import Settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, get_current_principal
from app.models import AnimalEmbedding, CctvCamera, CctvDetectionEvent
from app.services.cctv_integration import build_cctv_crop_object_key, record_cctv_detection_event
from app.services.cctv_worker import extract_validated_animal_crop
from app.services.night_watch_service import build_event_dict_from_cctv
from app.services.storage import ObjectStorageError, get_storage_backend


class _MemoryStorage:
    backend_name = "memory"

    def __init__(self, *, fail_reads: bool = False) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail_reads = fail_reads

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.objects[key] = data
        return key

    def get_bytes(self, key: str) -> bytes:
        if self.fail_reads:
            raise ObjectStorageError("Simulated storage outage")
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key]

    def exists(self, key: str) -> bool:
        return key in self.objects

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)


def _sample_jpeg_bytes(color: tuple[int, int, int] = (40, 120, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def test_extract_validated_animal_crop_valid_and_rejects_invalid_or_tiny():
    frame = Image.new("RGB", (200, 100), color=(20, 30, 40))

    valid_crop = extract_validated_animal_crop(
        frame, {"xmin": 0.25, "ymin": 0.2, "width": 0.5, "height": 0.6}
    )
    assert valid_crop is not None
    assert valid_crop.size == (100, 60)

    # Must NEVER silently fall back to the full frame on invalid/missing/tiny bboxes
    assert extract_validated_animal_crop(frame, None) is None
    assert extract_validated_animal_crop(frame, {}) is None
    assert extract_validated_animal_crop(frame, {"xmin": 0.1, "ymin": 0.1, "width": 0.0, "height": 0.5}) is None
    assert extract_validated_animal_crop(frame, {"xmin": 1.2, "ymin": 0.1, "width": 0.3, "height": 0.3}) is None
    assert extract_validated_animal_crop(frame, {"xmin": float("nan"), "ymin": 0.1, "width": 0.3, "height": 0.3}) is None
    assert extract_validated_animal_crop(
        frame, {"xmin": 0.1, "ymin": 0.1, "width": 0.02, "height": 0.02}, min_crop_px=16
    ) is None


def test_record_cctv_detection_event_persists_crop_when_reid_disabled(monkeypatch):
    storage = _MemoryStorage()
    added: list[object] = []

    class _FakeResult:
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return SimpleNamespace(all=lambda: [])

    class _FakeSession:
        def execute(self, *_args, **_kwargs):
            return _FakeResult()

        def get(self, *_args, **_kwargs):
            return None

        def add(self, obj):
            added.append(obj)

        def flush(self):
            return None

    cam = CctvCamera(
        id=uuid.uuid4(),
        camera_code="CAM-NW-01",
        name="North Gate Cam",
        location_name="North Corridor",
        forest_range="Bandipur",
        district="Chamarajanagar",
        latitude=11.664,
        longitude=76.629,
        stream_protocol="rtsp",
        stream_url_encrypted="enc",
        masked_stream_hint="rtsp://[protected]/stream1",
    )
    settings = Settings(
        megadescriptor_enabled=False,
        night_watch_enabled=False,
        environment="test",
    )
    crop = Image.new("RGB", (64, 48), color=(200, 90, 30))
    now = datetime(2026, 12, 6, 23, 15, tzinfo=timezone.utc)

    event = record_cctv_detection_event(
        _FakeSession(),  # type: ignore[arg-type]
        camera=cam,
        storage=storage,
        settings=settings,
        track_id=7,
        category="animal",
        species_label="Red Fox",
        common_name="Red Fox",
        scientific_name="Vulpes vulpes",
        detector_confidence=0.93,
        species_confidence=0.88,
        classification_confidence=0.88,
        needs_review=False,
        bbox={"xmin": 0.2, "ymin": 0.2, "width": 0.3, "height": 0.4},
        annotated_jpeg=_sample_jpeg_bytes(),
        detected_at=now,
        dedup_key="dedup-fox-1",
        animal_crop=crop,
    )

    expected_crop_key = build_cctv_crop_object_key("CAM-NW-01", "2026-12-06", event.id)
    assert expected_crop_key in storage.objects
    assert event.snapshot_object_key in storage.objects


def test_build_event_dict_from_cctv_emits_api_urls_and_taxonomy_metadata():
    cam = SimpleNamespace(
        id=uuid.uuid4(),
        camera_code="CAM-NW-01",
        name="North Gate Cam",
        forest_range="Bandipur",
        district="Chamarajanagar",
    )
    event_id = uuid.uuid4()
    ev = SimpleNamespace(
        id=event_id,
        category="animal",
        species_label="Red Fox",
        common_name="Red Fox",
        scientific_name="Vulpes vulpes",
        taxonomic_rank="species",
        classification_status="species_confirmed",
        taxonomy_id="tax-vulpes-vulpes",
        original_prediction="Red Fox",
        uncertainty_reason=None,
        needs_review=False,
        bbox={"xmin": 0.1, "ymin": 0.2, "width": 0.3, "height": 0.4},
        detected_at=datetime(2026, 12, 6, 23, 15, tzinfo=timezone.utc),
        latitude=11.664,
        longitude=76.629,
        location_name="North Corridor",
        forest_range="Bandipur",
        detector_confidence=0.93,
        species_confidence=0.88,
        classification_confidence=0.88,
        track_id=7,
        reid_decision=None,
        animal_code=None,
        animal_identity_id=None,
        embedding_id=None,
        snapshot_object_key=f"cctv-snapshots/CAM-NW-01/2026-12-06/{event_id}.jpg",
    )
    crop_key = build_cctv_crop_object_key("CAM-NW-01", "2026-12-06", event_id)
    payload = build_event_dict_from_cctv(ev, cam, crop_object_key=crop_key, api_prefix="/api/v1")

    assert payload["evidence_ref"] == f"/api/v1/cctv/events/{event_id}/snapshot"
    ev_json = payload["evidence_json"]
    assert ev_json["crop_image_url"] == f"/api/v1/cctv/events/{event_id}/crop"
    assert ev_json["snapshot_url"] == f"/api/v1/cctv/events/{event_id}/snapshot"
    assert ev_json["scientific_name"] == "Vulpes vulpes"
    assert ev_json["camera_code"] == "CAM-NW-01"
    assert ev_json["classification_confidence"] == 0.88
    assert ev_json["taxonomy_id"] == "tax-vulpes-vulpes"


def _build_crop_test_app(
    *, db_map: dict[object, object], storage: _MemoryStorage, allow_auth: bool = True
):
    app = FastAPI()
    app.include_router(cctv_routes.router, prefix="/api/v1")

    class _FakeDb:
        def get(self, model, obj_id):
            return db_map.get((model, obj_id))

    app.dependency_overrides[get_db] = lambda: _FakeDb()
    app.dependency_overrides[get_storage_backend] = lambda: storage
    if allow_auth:
        principal = AuthenticatedPrincipal(
            subject="operator-test",
            email="operator-test@forest.gov.in",
            display_name="Operator Test",
            roles=frozenset({"operator"}),
            auth_method="jwt_hs256",
            user_id=uuid.uuid4(),
        )
        app.dependency_overrides[get_current_principal] = lambda: principal
        for route in app.routes:
            if getattr(route, "path", "") == "/api/v1/cctv/events/{event_id}/crop":
                for dep in route.dependant.dependencies:
                    if dep.call is not None and dep.call not in (get_db, get_storage_backend):
                        app.dependency_overrides[dep.call] = lambda: principal
    return app


def test_get_cctv_event_crop_authenticated_success_404_and_503():
    cam_id = uuid.uuid4()
    ev_id = uuid.uuid4()
    emb_id = uuid.uuid4()
    det_at = datetime(2026, 12, 6, 23, 15, tzinfo=timezone.utc)
    cam = SimpleNamespace(id=cam_id, camera_code="CAM-NW-01")
    direct_crop_key = f"animal-crops/2026-12-06/cctv_CAM-NW-01_{ev_id}.jpg"
    ev = SimpleNamespace(
        id=ev_id,
        cctv_camera_id=cam_id,
        embedding_id=emb_id,
        crop_object_key=direct_crop_key,
        detected_at=det_at,
    )
    emb_key = f"animal-crops/legacy/cctv_CAM-NW-01_{ev_id}.jpg"
    emb = SimpleNamespace(id=emb_id, crop_object_key=emb_key)
    crop_bytes = _sample_jpeg_bytes((180, 70, 20))

    storage = _MemoryStorage()
    storage.put_bytes(direct_crop_key, crop_bytes, content_type="image/jpeg")
    storage.put_bytes(emb_key, _sample_jpeg_bytes((1, 2, 3)), content_type="image/jpeg")

    db_map = {
        (CctvDetectionEvent, ev_id): ev,
        (CctvCamera, cam_id): cam,
        (AnimalEmbedding, emb_id): emb,
    }
    app = _build_crop_test_app(db_map=db_map, storage=storage)
    client = TestClient(app)

    ok_res = client.get(f"/api/v1/cctv/events/{ev_id}/crop")
    assert ok_res.status_code == 200
    assert ok_res.headers["content-type"] == "image/jpeg"
    assert ok_res.headers["x-content-type-options"] == "nosniff"
    assert ok_res.content == crop_bytes

    missing_res = client.get(f"/api/v1/cctv/events/{uuid.uuid4()}/crop")
    assert missing_res.status_code == 404

    outage_app = _build_crop_test_app(db_map=db_map, storage=_MemoryStorage(fail_reads=True))
    outage_res = TestClient(outage_app).get(f"/api/v1/cctv/events/{ev_id}/crop")
    assert outage_res.status_code == 503
