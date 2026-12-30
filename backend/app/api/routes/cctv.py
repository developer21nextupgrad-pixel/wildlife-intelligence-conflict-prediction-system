"""Phase 2 Real-Time Live CCTV Monitoring API Routes.

Security & architectural guarantees:
- All endpoints require Bearer JWT authentication (`operator`+ for viewing/monitoring, `admin` for CRUD/credentials).
- Raw RTSP URLs, hostnames/IPs, usernames, and passwords are NEVER returned to the browser.
- Every RTSP URL is validated against SSRF and camera network allowlists before save and before connection.
- Previews and MJPEG streams are served strictly through authenticated backend endpoints.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db, is_postgres_backend
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models import AnimalEmbedding, CctvCamera, CctvDetectionEvent, Village
from app.schemas.cctv import (
    CctvCameraCreate,
    CctvCameraListResponse,
    CctvCameraResponse,
    CctvCameraUpdate,
    CctvConnectionTestResponse,
    CctvDetectionEventListResponse,
    CctvDetectionEventResponse,
    CctvWorkerHealthResponse,
)
from app.services.cctv_integration import build_cctv_crop_object_key
from app.services.cctv_security import (
    build_safe_stream_hint,
    decrypt_cctv_secret,
    encrypt_cctv_secret,
    validate_cctv_rtsp_url,
)
from app.services.cctv_worker import (
    CctvWorkerManager,
    get_cctv_worker_manager,
    test_cctv_rtsp_connection,
)
from app.services.filters import paginate_select
from app.services.spatial import make_point_geom, resolve_village_id
from app.services.storage import ObjectStorageBackend, ObjectStorageError, get_storage_backend

logger = logging.getLogger("wicps.cctv.routes")

router = APIRouter(prefix="/cctv", tags=["Live CCTV Monitoring"])


def _camera_to_response(
    cam: CctvCamera,
    *,
    settings: Settings,
    manager: CctvWorkerManager,
) -> CctvCameraResponse:
    api_prefix = settings.api_v1_prefix.rstrip("/")
    metrics = manager.get_camera_metrics(cam.id)
    alive = manager.is_running(cam.id)

    conn_status = metrics.connection_status if (metrics and alive) else cam.connection_status
    worker_status = metrics.worker_status if (metrics and alive) else cam.worker_status

    return CctvCameraResponse(
        id=cam.id,
        camera_code=cam.camera_code,
        name=cam.name,
        location_name=cam.location_name,
        forest_range=cam.forest_range,
        district=cam.district,
        village_id=cam.village_id,
        latitude=float(cam.latitude),
        longitude=float(cam.longitude),
        stream_protocol=cam.stream_protocol,
        masked_stream_hint=cam.masked_stream_hint,
        has_credentials=bool(cam.stream_username_encrypted or cam.stream_password_encrypted),
        enabled=bool(cam.enabled),
        monitoring_desired=bool(cam.monitoring_desired),
        connection_status=conn_status,
        worker_status=worker_status,
        worker_alive=alive,
        confidence_threshold=float(cam.confidence_threshold),
        frame_interval_seconds=float(cam.frame_interval_seconds),
        input_width=int(cam.input_width),
        detection_cooldown_seconds=int(cam.detection_cooldown_seconds),
        reconnect_interval_seconds=int(cam.reconnect_interval_seconds),
        country_code=cam.country_code,
        last_connected_at=(metrics.last_connected_at if metrics and metrics.last_connected_at else cam.last_connected_at),
        last_heartbeat_at=cam.last_heartbeat_at,
        last_detection_at=(metrics.last_detection_at if metrics and metrics.last_detection_at else cam.last_detection_at),
        last_detected_species=(
            metrics.last_detected_species
            if metrics and metrics.last_detected_species
            else cam.last_detected_species
        ),
        total_detections_count=int(cam.total_detections_count or 0),
        active_tracks_count=int(metrics.active_tracks_count) if (metrics and alive) else 0,
        frames_processed=int(metrics.frames_processed) if metrics else 0,
        frames_dropped=int(metrics.frames_dropped) if metrics else 0,
        reconnect_attempts=int(metrics.reconnect_attempts) if metrics else 0,
        last_error=(metrics.last_error if (metrics and alive and metrics.last_error) else cam.last_error),
        preview_url=f"{api_prefix}/cctv/cameras/{cam.id}/preview.jpg",
        stream_url=f"{api_prefix}/cctv/cameras/{cam.id}/stream",
        created_at=cam.created_at,
        updated_at=cam.updated_at,
    )


def _event_to_response(
    ev: CctvDetectionEvent,
    *,
    camera_lookup: dict[uuid.UUID, CctvCamera],
    settings: Settings,
) -> CctvDetectionEventResponse:
    api_prefix = settings.api_v1_prefix.rstrip("/")
    cam = camera_lookup.get(ev.cctv_camera_id)
    return CctvDetectionEventResponse(
        id=ev.id,
        cctv_camera_id=ev.cctv_camera_id,
        camera_code=cam.camera_code if cam else None,
        camera_name=cam.name if cam else None,
        track_id=ev.track_id,
        category=ev.category,
        species_label=ev.species_label,
        common_name=ev.common_name,
        scientific_name=ev.scientific_name,
        detector_confidence=float(ev.detector_confidence),
        species_confidence=float(ev.species_confidence),
        classification_confidence=getattr(ev, "classification_confidence", None),
        taxonomic_rank=getattr(ev, "taxonomic_rank", None),
        classification_status=getattr(ev, "classification_status", None),
        taxonomy_id=getattr(ev, "taxonomy_id", None),
        taxonomic_hierarchy=getattr(ev, "taxonomic_hierarchy", None),
        original_prediction=getattr(ev, "original_prediction", None),
        uncertainty_reason=getattr(ev, "uncertainty_reason", None),
        needs_review=bool(ev.needs_review),
        bbox=ev.bbox or {},
        detected_at=ev.detected_at,
        latitude=float(ev.latitude),
        longitude=float(ev.longitude),
        location_name=ev.location_name,
        forest_range=ev.forest_range,
        village_id=ev.village_id,
        snapshot_url=(
            f"{api_prefix}/cctv/events/{ev.id}/snapshot" if ev.snapshot_object_key else None
        ),
        crop_image_url=(
            f"{api_prefix}/cctv/events/{ev.id}/crop"
            if (ev.category == "animal" or ev.embedding_id is not None)
            else None
        ),
        generated_sighting_id=ev.generated_sighting_id,
        generated_alert_ids=list(ev.generated_alert_ids or []),
        alert_triggered=bool(ev.alert_triggered),
        animal_identity_id=ev.animal_identity_id,
        animal_code=ev.animal_code,
        reid_match_id=ev.reid_match_id,
        embedding_id=ev.embedding_id,
        reid_decision=ev.reid_decision,
        reid_similarity_score=ev.reid_similarity_score,
        created_at=ev.created_at,
    )


@router.get(
    "/cameras",
    response_model=CctvCameraListResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def list_cctv_cameras(
    search: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvCameraListResponse:
    stmt = select(CctvCamera)
    if enabled is not None:
        stmt = stmt.where(CctvCamera.enabled.is_(enabled))
    if forest_range and forest_range != "All":
        stmt = stmt.where(CctvCamera.forest_range.ilike(f"%{forest_range.strip()}%"))
    if search and search.strip():
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                CctvCamera.camera_code.ilike(q),
                CctvCamera.name.ilike(q),
                CctvCamera.location_name.ilike(q),
                CctvCamera.forest_range.ilike(q),
            )
        )
    stmt = stmt.order_by(CctvCamera.enabled.desc(), CctvCamera.created_at.desc())
    items = list(db.execute(stmt).scalars().all())

    return CctvCameraListResponse(
        items=[_camera_to_response(c, settings=settings, manager=manager) for c in items],
        total=len(items),
        active_workers=manager.active_count(),
        max_active_cameras=settings.cctv_max_active_cameras,
        worker_mode=settings.cctv_worker_mode,
    )


@router.post(
    "/cameras",
    response_model=CctvCameraResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_cctv_camera(
    payload: CctvCameraCreate,
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvCameraResponse:
    code = payload.camera_code.strip().upper()
    existing = db.execute(
        select(CctvCamera).where(CctvCamera.camera_code == code)
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"CCTV camera code '{code}' already exists.",
        )

    try:
        normalized_url, protocol, emb_user, emb_pass = validate_cctv_rtsp_url(
            payload.rtsp_url,
            allowed_hosts=settings.cctv_allowed_hosts_set,
            allowed_cidrs=settings.cctv_allowed_cidrs_list,
            resolve_dns=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    village_id: uuid.UUID | None = None
    if payload.village_id is not None:
        v = db.get(Village, payload.village_id)
        if v is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Referenced village_id does not exist.",
            )
        village_id = v.id
    else:
        village_id = resolve_village_id(db, None, payload.location_name, payload.forest_range)

    effective_user = (
        payload.stream_username.strip()
        if payload.stream_username and payload.stream_username.strip()
        else emb_user
    )
    effective_pass = (
        payload.stream_password
        if payload.stream_password is not None and payload.stream_password != ""
        else emb_pass
    )

    created_by_uuid: uuid.UUID | None = None
    if principal.subject:
        try:
            created_by_uuid = uuid.UUID(str(principal.subject))
        except ValueError:
            created_by_uuid = None

    cam = CctvCamera(
        camera_code=code,
        name=payload.name.strip(),
        location_name=payload.location_name.strip(),
        forest_range=payload.forest_range.strip(),
        district=payload.district.strip(),
        village_id=village_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
        geom=make_point_geom(payload.latitude, payload.longitude, is_postgres_backend(db)),
        stream_url_encrypted=encrypt_cctv_secret(normalized_url, settings),
        stream_username_encrypted=(
            encrypt_cctv_secret(effective_user, settings) if effective_user else None
        ),
        stream_password_encrypted=(
            encrypt_cctv_secret(effective_pass, settings) if effective_pass else None
        ),
        stream_protocol=protocol,
        masked_stream_hint=build_safe_stream_hint(normalized_url, protocol),
        enabled=payload.enabled,
        monitoring_desired=False,
        connection_status="offline",
        worker_status="stopped",
        confidence_threshold=payload.confidence_threshold,
        frame_interval_seconds=payload.frame_interval_seconds,
        input_width=payload.input_width,
        detection_cooldown_seconds=payload.detection_cooldown_seconds,
        reconnect_interval_seconds=payload.reconnect_interval_seconds,
        country_code=(payload.country_code.strip().upper() if payload.country_code else None),
        created_by_user_id=created_by_uuid,
    )
    db.add(cam)
    db.commit()
    db.refresh(cam)
    logger.info("Registered CCTV camera code=%s range=%s", cam.camera_code, cam.forest_range)
    return _camera_to_response(cam, settings=settings, manager=manager)


@router.get(
    "/cameras/{camera_id}",
    response_model=CctvCameraResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_cctv_camera(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvCameraResponse:
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")
    return _camera_to_response(cam, settings=settings, manager=manager)


@router.patch(
    "/cameras/{camera_id}",
    response_model=CctvCameraResponse,
    dependencies=[Depends(require_roles("admin"))],
)
def update_cctv_camera(
    camera_id: uuid.UUID,
    payload: CctvCameraUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvCameraResponse:
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")

    updates = payload.model_dump(exclude_unset=True)
    stream_changed = False

    if "rtsp_url" in updates and updates["rtsp_url"]:
        try:
            normalized_url, protocol, emb_user, emb_pass = validate_cctv_rtsp_url(
                updates["rtsp_url"],
                allowed_hosts=settings.cctv_allowed_hosts_set,
                allowed_cidrs=settings.cctv_allowed_cidrs_list,
                resolve_dns=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
        cam.stream_url_encrypted = encrypt_cctv_secret(normalized_url, settings)
        cam.stream_protocol = protocol
        cam.masked_stream_hint = build_safe_stream_hint(normalized_url, protocol)
        if emb_user and not updates.get("stream_username"):
            cam.stream_username_encrypted = encrypt_cctv_secret(emb_user, settings)
        if emb_pass and not updates.get("stream_password"):
            cam.stream_password_encrypted = encrypt_cctv_secret(emb_pass, settings)
        stream_changed = True

    if updates.get("clear_credentials"):
        cam.stream_username_encrypted = None
        cam.stream_password_encrypted = None
        stream_changed = True
    else:
        if "stream_username" in updates and updates["stream_username"]:
            cam.stream_username_encrypted = encrypt_cctv_secret(updates["stream_username"], settings)
            stream_changed = True
        if "stream_password" in updates and updates["stream_password"]:
            cam.stream_password_encrypted = encrypt_cctv_secret(updates["stream_password"], settings)
            stream_changed = True

    if "village_id" in updates and updates["village_id"] is not None:
        v = db.get(Village, updates["village_id"])
        if v is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Referenced village_id does not exist.",
            )
        cam.village_id = v.id
    elif "village_id" in updates and updates["village_id"] is None:
        cam.village_id = None

    scalar_fields = (
        "name",
        "location_name",
        "forest_range",
        "district",
        "latitude",
        "longitude",
        "enabled",
        "confidence_threshold",
        "frame_interval_seconds",
        "input_width",
        "detection_cooldown_seconds",
        "reconnect_interval_seconds",
        "country_code",
    )
    for field_name in scalar_fields:
        if field_name in updates and updates[field_name] is not None:
            val = updates[field_name]
            if isinstance(val, str):
                val = val.strip()
                if field_name == "country_code":
                    val = val.upper() or None
            setattr(cam, field_name, val)

    if "latitude" in updates or "longitude" in updates:
        cam.geom = make_point_geom(cam.latitude, cam.longitude, is_postgres_backend(db))

    # If camera is disabled, immediately stop active monitoring worker
    if cam.enabled is False:
        cam.monitoring_desired = False
        if manager.is_running(cam.id):
            manager.stop_camera(cam.id)
        cam.connection_status = "offline"
        cam.worker_status = "stopped"

    db.commit()
    db.refresh(cam)

    # Restart running embedded worker if stream config changed while live
    if (
        stream_changed
        and cam.enabled
        and cam.monitoring_desired
        and settings.cctv_worker_mode.strip().lower() == "embedded"
        and manager.is_running(cam.id)
    ):
        manager.stop_camera(cam.id)
        manager.start_camera(cam, settings)

    return _camera_to_response(cam, settings=settings, manager=manager)


@router.delete(
    "/cameras/{camera_id}",
    dependencies=[Depends(require_roles("admin"))],
)
def delete_cctv_camera(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> dict[str, Any]:
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")

    if manager.is_running(cam.id):
        manager.stop_camera(cam.id)

    code = cam.camera_code
    db.delete(cam)
    db.commit()
    logger.info("Deleted CCTV camera code=%s id=%s", code, camera_id)
    return {"status": "deleted", "id": str(camera_id), "camera_code": code}


@router.post(
    "/cameras/{camera_id}/start",
    response_model=CctvCameraResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def start_cctv_monitoring(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvCameraResponse:
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")
    if not cam.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Camera is disabled. Enable the camera before starting live monitoring.",
        )

    cam.monitoring_desired = True
    cam.last_error = None

    if settings.cctv_worker_mode.strip().lower() == "embedded":
        try:
            manager.start_camera(cam, settings)
            cam.connection_status = "connecting"
            cam.worker_status = "starting"
        except RuntimeError as exc:
            cam.monitoring_desired = False
            db.commit()
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
        except ValueError as exc:
            cam.monitoring_desired = False
            db.commit()
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    else:
        # External standalone worker reconciles `monitoring_desired=True` from PostgreSQL
        cam.connection_status = "connecting"
        cam.worker_status = "starting"

    db.commit()
    db.refresh(cam)
    return _camera_to_response(cam, settings=settings, manager=manager)


@router.post(
    "/cameras/{camera_id}/stop",
    response_model=CctvCameraResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def stop_cctv_monitoring(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvCameraResponse:
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")

    cam.monitoring_desired = False
    if manager.is_running(cam.id):
        manager.stop_camera(cam.id)

    cam.connection_status = "offline"
    cam.worker_status = "stopped"
    db.commit()
    db.refresh(cam)
    return _camera_to_response(cam, settings=settings, manager=manager)


@router.post(
    "/cameras/{camera_id}/test-connection",
    response_model=CctvConnectionTestResponse,
    dependencies=[Depends(require_roles("admin"))],
)
def test_camera_connection(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CctvConnectionTestResponse:
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")

    try:
        normalized_url = decrypt_cctv_secret(cam.stream_url_encrypted, settings) or ""
        username = decrypt_cctv_secret(cam.stream_username_encrypted, settings)
        password = decrypt_cctv_secret(cam.stream_password_encrypted, settings)
        probe = test_cctv_rtsp_connection(
            normalized_url=normalized_url,
            username=username,
            password=password,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))

    if probe["reachable"]:
        cam.last_connected_at = datetime.now(timezone.utc)
        cam.last_error = None
        db.commit()

    return CctvConnectionTestResponse(camera_id=cam.id, **probe)


@router.get(
    "/cameras/{camera_id}/preview.jpg",
    dependencies=[Depends(require_roles("operator"))],
)
def get_cctv_camera_preview(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> Response:
    """Returns the latest annotated JPEG preview frame securely without exposing RTSP credentials."""
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")

    jpeg_bytes, _captured_at = manager.get_preview_jpeg(cam.id)
    if not jpeg_bytes and cam.latest_preview_object_key:
        try:
            jpeg_bytes = storage.get_bytes(cam.latest_preview_object_key)
        except Exception:
            jpeg_bytes = None

    if not jpeg_bytes:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No live preview frame available yet for this camera.",
        )

    return Response(
        content=jpeg_bytes,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store, max-age=0",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/cameras/{camera_id}/stream",
    dependencies=[Depends(require_roles("operator"))],
)
async def stream_cctv_mjpeg(
    camera_id: uuid.UUID,
    fps: float = Query(default=2.0, ge=0.5, le=10.0),
    max_seconds: int = Query(default=120, ge=5, le=600),
    db: Session = Depends(get_db),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> StreamingResponse:
    """Authenticated multipart MJPEG preview proxy (never exposes RTSP credentials to browser)."""
    cam = db.get(CctvCamera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="CCTV camera not found.")
    preview_key = cam.latest_preview_object_key

    interval = 1.0 / max(0.5, float(fps))
    deadline = asyncio.get_running_loop().time() + float(max_seconds)

    async def frame_generator():
        while asyncio.get_running_loop().time() < deadline:
            frame_bytes, _ = manager.get_preview_jpeg(camera_id)
            if not frame_bytes and preview_key:
                try:
                    frame_bytes = storage.get_bytes(preview_key)
                except Exception:
                    frame_bytes = None
            if frame_bytes:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame_bytes)}\r\n\r\n".encode("ascii")
                    + frame_bytes
                    + b"\r\n"
                )
            await asyncio.sleep(interval)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@router.get(
    "/events",
    response_model=CctvDetectionEventListResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def list_cctv_events(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    camera_id: uuid.UUID | None = Query(default=None),
    species: str | None = Query(default=None),
    alert_triggered: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CctvDetectionEventListResponse:
    stmt = select(CctvDetectionEvent)
    if camera_id is not None:
        stmt = stmt.where(CctvDetectionEvent.cctv_camera_id == camera_id)
    if species and species != "All":
        stmt = stmt.where(CctvDetectionEvent.species_label.ilike(f"%{species.strip()}%"))
    if alert_triggered is not None:
        stmt = stmt.where(CctvDetectionEvent.alert_triggered.is_(alert_triggered))

    stmt = stmt.order_by(CctvDetectionEvent.detected_at.desc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )

    cam_ids = {ev.cctv_camera_id for ev in items}
    camera_lookup: dict[uuid.UUID, CctvCamera] = {}
    if cam_ids:
        cams = db.execute(select(CctvCamera).where(CctvCamera.id.in_(cam_ids))).scalars().all()
        camera_lookup = {c.id: c for c in cams}

    return CctvDetectionEventListResponse(
        items=[
            _event_to_response(ev, camera_lookup=camera_lookup, settings=settings) for ev in items
        ],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/events/{event_id}/snapshot",
    dependencies=[Depends(require_roles("operator"))],
)
def get_cctv_event_snapshot(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> Response:
    ev = db.get(CctvDetectionEvent, event_id)
    if ev is None or not ev.snapshot_object_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event snapshot not found.")
    try:
        data = storage.get_bytes(ev.snapshot_object_key)
    except (FileNotFoundError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored event snapshot file not found.",
        )
    except ObjectStorageError:
        logger.exception("Storage error reading CCTV snapshot for event=%s", event_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Object storage is temporarily unavailable.",
        )
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/events/{event_id}/crop",
    dependencies=[Depends(require_roles("operator"))],
)
def get_cctv_event_crop(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> Response:
    ev = db.get(CctvDetectionEvent, event_id)
    if ev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Detection event not found.")

    candidate_keys: list[str] = []
    if getattr(ev, "crop_object_key", None):
        candidate_keys.append(str(ev.crop_object_key))
    if ev.embedding_id is not None:
        emb = db.get(AnimalEmbedding, ev.embedding_id)
        if emb is not None and emb.crop_object_key:
            candidate_keys.append(emb.crop_object_key)

    cam = db.get(CctvCamera, ev.cctv_camera_id)
    if cam is not None and ev.detected_at is not None:
        det_at = ev.detected_at
        if det_at.tzinfo is None:
            det_at = det_at.replace(tzinfo=timezone.utc)
        date_prefix = det_at.astimezone(timezone.utc).strftime("%Y-%m-%d")
        deterministic_key = build_cctv_crop_object_key(cam.camera_code, date_prefix, ev.id)
        if deterministic_key not in candidate_keys:
            candidate_keys.append(deterministic_key)

    if not candidate_keys:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Animal crop image not available for this event.",
        )

    data: bytes | None = None
    storage_failed = False
    for key in candidate_keys:
        try:
            data = storage.get_bytes(key)
            break
        except (FileNotFoundError, ValueError):
            continue
        except ObjectStorageError:
            storage_failed = True
            logger.exception("Storage error reading CCTV crop for event=%s", event_id)
            break

    if storage_failed:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Object storage is temporarily unavailable.",
        )
    if data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored animal crop image not found.",
        )

    return Response(
        content=data,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/workers/health",
    response_model=CctvWorkerHealthResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_cctv_workers_health(
    settings: Settings = Depends(get_settings),
    manager: CctvWorkerManager = Depends(get_cctv_worker_manager),
) -> CctvWorkerHealthResponse:
    return CctvWorkerHealthResponse(**manager.health_snapshot(settings))
