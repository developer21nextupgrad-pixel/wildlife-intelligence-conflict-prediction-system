from fastapi import APIRouter

from app.api.routes import (
    alerts,
    animal_intelligence,
    assistant,
    auth,
    cameras,
    cctv,
    conflict_prediction,
    data_readiness,
    detections,
    gis,
    health,
    hotspots,
    incidents,
    ingest,
    iot,
    night_watch,
    office_security,
    patrols,
    sightings,
    video_detections,
    villages,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(health.router)
api_router.include_router(assistant.router)
api_router.include_router(incidents.router)
api_router.include_router(sightings.router)
api_router.include_router(villages.router)
api_router.include_router(alerts.router)
api_router.include_router(patrols.router)
api_router.include_router(gis.router)
api_router.include_router(cameras.router)
api_router.include_router(cctv.router)
api_router.include_router(ingest.router)
api_router.include_router(video_detections.router)
api_router.include_router(detections.router)
api_router.include_router(animal_intelligence.router)
api_router.include_router(conflict_prediction.router)
api_router.include_router(hotspots.router)
api_router.include_router(data_readiness.router)
api_router.include_router(iot.router)
api_router.include_router(night_watch.router)
api_router.include_router(office_security.router)
