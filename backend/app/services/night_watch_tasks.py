"""WICPS Night Watch Background Task Execution Engine (Part 1).

Architecture:
- Reuses WICPS's existing bounded ``ThreadPoolExecutor`` worker pattern (consistent with
  ``VideoDetectionWorkerManager`` and ``HotspotWorkerManager``) when Celery/Redis are not
  provisioned in the deployment environment.
- Seamlessly integrates optional Celery + Redis task dispatch whenever ``celery`` is installed
  AND ``NIGHT_WATCH_CELERY_BROKER_URL`` (or ``REDIS_URL``) is configured, with:
  * idempotent execution by ``event_id``
  * automatic retry with exponential backoff
  * soft & hard task timeouts
  * structured logging & failure tracking
  * failed-task recovery & dead-letter transition
- Never blocks HTTP request handlers on outbound notifications (WhatsApp/SMS deferred to Part 2).
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Any, Callable
import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.models import NightWatchEventRecord
from app.services.night_watch_core import (
    PROC_STATUS_DEAD_LETTER,
    PROC_STATUS_FAILED,
    PROC_STATUS_QUEUED,
)
from app.services.night_watch_service import (
    create_night_watch_event_record,
    process_night_watch_event_record,
)

logger = logging.getLogger("wicps.night_watch.tasks")


def _try_build_celery_app(settings: Settings) -> Any | None:
    """Optionally initialize a Celery app ONLY when celery is installed and a broker URL is set."""
    broker_url = settings.night_watch_celery_broker_url or settings.redis_url
    if not broker_url:
        return None
    try:
        from celery import Celery  # type: ignore[import-not-found]
    except ImportError:
        logger.info(
            "Night Watch broker URL is set but 'celery' package is not installed; "
            "using embedded ThreadPoolExecutor worker."
        )
        return None

    backend_url = settings.night_watch_celery_result_backend or broker_url
    celery_app = Celery("wicps_night_watch", broker=broker_url, backend=backend_url)
    celery_app.conf.update(
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        task_soft_time_limit=int(settings.night_watch_task_timeout_seconds),
        task_time_limit=int(settings.night_watch_task_timeout_seconds) + 15,
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
    )

    @celery_app.task(
        name="night_watch.process_event",
        bind=True,
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_backoff_max=300,
        retry_jitter=True,
        max_retries=int(settings.night_watch_task_max_retries),
    )
    def _celery_process_event(self, event_id_str: str) -> dict[str, Any]:
        return execute_night_watch_event_task(
            uuid.UUID(event_id_str),
            session_factory=SessionLocal,
            settings=settings,
            task_id=getattr(self.request, "id", None),
        )

    @celery_app.task(name="night_watch.recover_failed_events")
    def _celery_recover_failed() -> dict[str, int]:
        return recover_failed_night_watch_events(
            session_factory=SessionLocal,
            settings=settings,
        )

    celery_app.night_watch_process_event = _celery_process_event
    celery_app.night_watch_recover_failed = _celery_recover_failed
    return celery_app


def execute_night_watch_event_task(
    event_id: uuid.UUID,
    *,
    session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
    settings: Settings | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Idempotent task entrypoint that processes one ``NightWatchEventRecord`` with retry tracking."""
    cfg = settings or get_settings()
    try:
        with session_factory() as db:
            record = db.get(NightWatchEventRecord, event_id)
            if record is None:
                logger.warning("NightWatch task skipped: event_id=%s not found", event_id)
                return {"event_id": str(event_id), "status": "not_found"}
            if task_id and not record.task_id:
                record.task_id = task_id[:128]
                db.flush()

            processed = process_night_watch_event_record(
                db,
                event_id,
                settings=cfg,
            )
            logger.info(
                "NightWatch task completed event_id=%s status=%s risk=%s alert_id=%s",
                processed.id,
                processed.processing_status,
                processed.risk_category,
                processed.alert_id,
            )
            return {
                "event_id": str(processed.id),
                "status": processed.processing_status,
                "risk_category": processed.risk_category,
                "alert_id": str(processed.alert_id) if processed.alert_id else None,
            }
    except Exception as exc:
        logger.exception("NightWatch task failed event_id=%s error=%s", event_id, exc)
        _record_task_failure(
            event_id,
            error_message=f"{type(exc).__name__}: {exc}",
            session_factory=session_factory,
            settings=cfg,
        )
        raise


def _record_task_failure(
    event_id: uuid.UUID,
    *,
    error_message: str,
    session_factory: sessionmaker[Session] | Callable[[], Session],
    settings: Settings,
) -> None:
    """Persist retry count, exponential backoff ``next_retry_at``, or dead-letter transition."""
    now_utc = datetime.now(timezone.utc)
    try:
        with session_factory() as db:
            record = db.get(NightWatchEventRecord, event_id)
            if record is None:
                return
            next_attempt = int(record.retry_count or 0) + 1
            max_retries = int(record.max_retries or settings.night_watch_task_max_retries)
            record.retry_count = next_attempt
            record.last_error = error_message[:1000]
            record.processed_at = now_utc

            if next_attempt >= max_retries:
                record.processing_status = PROC_STATUS_DEAD_LETTER
                record.next_retry_at = None
            else:
                base_backoff = max(1, int(settings.night_watch_task_retry_backoff_seconds))
                delay_seconds = min(300, base_backoff * (2 ** (next_attempt - 1)))
                record.processing_status = PROC_STATUS_FAILED
                record.next_retry_at = now_utc + timedelta(seconds=delay_seconds)
            db.commit()
    except Exception:
        logger.exception("Failed to record NightWatch failure state for event_id=%s", event_id)


def recover_failed_night_watch_events(
    *,
    session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
    settings: Settings | None = None,
    limit: int = 50,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Recover failed/queued Night Watch events whose exponential backoff window has elapsed."""
    cfg = settings or get_settings()
    ref_now = now_utc or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    with session_factory() as db:
        due_ids = list(
            db.scalars(
                select(NightWatchEventRecord.id)
                .where(
                    or_(
                        NightWatchEventRecord.processing_status == PROC_STATUS_FAILED,
                        NightWatchEventRecord.processing_status == PROC_STATUS_QUEUED,
                    ),
                    or_(
                        NightWatchEventRecord.next_retry_at.is_(None),
                        NightWatchEventRecord.next_retry_at <= ref_now,
                    ),
                )
                .order_by(NightWatchEventRecord.created_at.asc())
                .limit(limit)
            ).all()
        )

    scanned = len(due_ids)
    retried = 0
    succeeded = 0
    dead_lettered = 0

    for eid in due_ids:
        retried += 1
        try:
            execute_night_watch_event_task(
                eid,
                session_factory=session_factory,
                settings=cfg,
                task_id=f"recovery-{uuid.uuid4().hex[:12]}",
            )
            succeeded += 1
        except Exception:
            with session_factory() as check_db:
                row = check_db.get(NightWatchEventRecord, eid)
                if row is not None and row.processing_status == PROC_STATUS_DEAD_LETTER:
                    dead_lettered += 1

    return {
        "scanned": scanned,
        "retried": retried,
        "dead_lettered": dead_lettered,
        "succeeded": succeeded,
    }


class NightWatchWorkerManager:
    """Non-blocking background dispatcher for Night Watch events (Celery-first, ThreadPool fallback)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._celery_app: Any | None = _try_build_celery_app(self._settings)

    @property
    def executor_mode(self) -> str:
        return "celery_redis" if self._celery_app is not None else "embedded_thread_pool"

    @property
    def celery_configured(self) -> bool:
        return self._celery_app is not None

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                max_workers = max(1, int(self._settings.night_watch_max_workers))
                self._executor = ThreadPoolExecutor(
                    max_workers=max_workers,
                    thread_name_prefix="wicps-night-watch",
                )
            return self._executor

    def submit_event_id(
        self,
        event_id: uuid.UUID,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        settings: Settings | None = None,
    ) -> str:
        """Enqueue a persisted ``NightWatchEventRecord`` for asynchronous processing."""
        cfg = settings or self._settings
        if self._celery_app is not None and session_factory is SessionLocal:
            async_res = self._celery_app.night_watch_process_event.delay(str(event_id))
            return str(async_res.id)

        task_id = f"nw-bg-{uuid.uuid4().hex[:16]}"
        timeout_s = max(5, int(cfg.night_watch_task_timeout_seconds))

        def _run_with_timeout() -> None:
            inner_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nw-task-guard")
            fut: Future[dict[str, Any]] = inner_pool.submit(
                execute_night_watch_event_task,
                event_id,
                session_factory=session_factory,
                settings=cfg,
                task_id=task_id,
            )
            try:
                fut.result(timeout=float(timeout_s))
            except FutureTimeoutError:
                _record_task_failure(
                    event_id,
                    error_message=f"TimeoutError: Night Watch task exceeded {timeout_s}s limit.",
                    session_factory=session_factory,
                    settings=cfg,
                )
            except Exception:
                # Failure already logged and persisted inside execute_night_watch_event_task
                pass
            finally:
                inner_pool.shutdown(wait=False)

        self._get_executor().submit(_run_with_timeout)
        return task_id

    def submit_payload_nonblocking(
        self,
        payload: dict[str, Any],
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        settings: Settings | None = None,
    ) -> str | None:
        """Persist and enqueue a Night Watch event payload from CCTV/Video/Sensor hooks safely."""
        cfg = settings or self._settings
        if not cfg.night_watch_enabled:
            return None
        try:
            with session_factory() as db:
                record, created = create_night_watch_event_record(db, payload, settings=cfg)
                db.commit()
                if not created:
                    return record.task_id
                task_id = self.submit_event_id(
                    record.id,
                    session_factory=session_factory,
                    settings=cfg,
                )
                record.task_id = task_id[:128]
                db.commit()
                return task_id
        except Exception as exc:
            logger.warning("Non-blocking Night Watch submission skipped due to error: %s", exc)
            return None

    def start_sweeper(
        self,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        settings: Settings | None = None,
    ) -> None:
        """Start bounded periodic sweeper for notification retries and escalation timeouts."""
        cfg = settings or self._settings
        if not getattr(cfg, "night_watch_sweeper_enabled", True):
            return
        with self._lock:
            existing_thread = getattr(self, "_sweeper_thread", None)
            if existing_thread is not None and existing_thread.is_alive():
                return
            stop_event = threading.Event()
            self._sweeper_stop_event = stop_event
            interval = max(10, int(getattr(cfg, "night_watch_sweeper_interval_seconds", 30)))

            def _sweep_loop() -> None:
                from app.services.night_watch_escalation_service import (
                    evaluate_pending_escalations,
                    process_due_notification_retries,
                )

                while not stop_event.wait(timeout=float(interval)):
                    try:
                        with session_factory() as db:
                            process_due_notification_retries(db, settings=cfg)
                    except Exception as exc:
                        logger.warning("Night Watch notification retry sweep failed: %s", exc)
                    try:
                        with session_factory() as db:
                            evaluate_pending_escalations(db, settings=cfg)
                    except Exception as exc:
                        logger.warning("Night Watch escalation sweep failed: %s", exc)

            thread = threading.Thread(
                target=_sweep_loop,
                name="wicps-night-watch-sweeper",
                daemon=True,
            )
            self._sweeper_thread = thread
            thread.start()

    def stop_sweeper(self, timeout: float = 3.0) -> None:
        with self._lock:
            stop_event = getattr(self, "_sweeper_stop_event", None)
            thread = getattr(self, "_sweeper_thread", None)
            self._sweeper_stop_event = None
            self._sweeper_thread = None
        if stop_event is not None:
            stop_event.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def shutdown(self, wait: bool = False) -> None:
        self.stop_sweeper(timeout=2.0)
        with self._lock:
            if self._executor is not None:
                self._executor.shutdown(wait=wait)
                self._executor = None


_manager_lock = threading.Lock()
_night_watch_worker_manager: NightWatchWorkerManager | None = None


def get_night_watch_worker_manager(settings: Settings | None = None) -> NightWatchWorkerManager:
    global _night_watch_worker_manager
    with _manager_lock:
        if _night_watch_worker_manager is None:
            _night_watch_worker_manager = NightWatchWorkerManager(settings or get_settings())
        return _night_watch_worker_manager
