"""Standalone Persistent CCTV Worker Entrypoint for Production (Render Background Worker / Docker).

Run with:
    PYTHONPATH=backend python -m app.workers.cctv_worker_main

Continuously reconciles `cctv_cameras` where `enabled=True AND monitoring_desired=True`
from PostgreSQL, runs isolated multi-camera RTSP detection workers outside the FastAPI web
process, uploads annotated snapshots/previews to S3/Tigris, and shuts down gracefully on SIGTERM/SIGINT.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading

from app.core.config import get_settings
from app.services.animal_detection import get_animal_detection_pipeline
from app.services.cctv_worker import get_cctv_worker_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("wicps.cctv.standalone")


def main() -> int:
    settings = get_settings()
    settings.validate_production_requirements()

    stop_event = threading.Event()

    def _handle_signal(signum, _frame):
        logger.info("Received signal %s; initiating graceful CCTV worker shutdown...", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    if settings.speciesnet_preload_on_startup:
        try:
            logger.info("Preloading wildlife detection pipeline before starting CCTV cameras...")
            get_animal_detection_pipeline(settings).ensure_loaded()
        except Exception as exc:
            logger.warning("Startup ML model preload failed (will retry lazily per frame): %s", exc)

    manager = get_cctv_worker_manager()
    sync_interval = max(2.0, float(settings.cctv_worker_sync_interval_seconds))
    logger.info(
        "WICPS standalone CCTV worker started (max_active_cameras=%d, sync_interval=%.1fs)",
        settings.cctv_max_active_cameras,
        sync_interval,
    )

    try:
        while not stop_event.is_set():
            try:
                manager.sync_desired_cameras(settings)
            except Exception as exc:
                logger.error("Error reconciling desired CCTV cameras: %s", exc)
            stop_event.wait(sync_interval)
    finally:
        stopped = manager.stop_all(timeout=8.0)
        logger.info("Graceful shutdown complete (%d CCTV camera worker(s) stopped).", stopped)

    return 0


if __name__ == "__main__":
    sys.exit(main())
