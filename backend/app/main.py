from contextlib import asynccontextmanager, contextmanager
import inspect
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import sessionmaker

from app.api.routes import api_router
from app.core.config import Settings, get_settings
from app.core.database import (
    SessionLocal,
    create_db_engine,
    engine as default_engine,
    get_db,
    inspect_live_database_identity,
    normalize_database_url,
)
from app.core.exceptions import register_exception_handlers
from app.core.rate_limit import RateLimitMiddleware, SlidingWindowRateLimiter
from app.core.security import bootstrap_admin_from_env
from app.services.animal_detection import get_animal_detection_pipeline
from app.services.cctv_worker import get_cctv_worker_manager
from app.services.hotspot_prediction_service import get_hotspot_worker_manager
from app.services.megadescriptor import get_megadescriptor_extractor
from app.services.night_watch_tasks import get_night_watch_worker_manager
from app.services.seed import seed_demo_data
from app.services.video_detection import get_video_worker_manager

logger = logging.getLogger("wicps.app")


@contextmanager
def _open_startup_db_session(app_instance: FastAPI, settings: Settings):
    """Yield a DB session bound to this FastAPI app instance's configured database.

    Resolution order:
    1. An explicit `get_db` dependency override (e.g., isolated pytest database).
    2. Global `SessionLocal` when `settings.database_url` matches the default engine.
    3. A dedicated engine/session for `settings.database_url` when custom settings
       point to a different database URL than the module-global engine.
    """
    db_override = app_instance.dependency_overrides.get(get_db)
    if db_override is not None:
        resolved = db_override()
        if inspect.isgenerator(resolved):
            try:
                yield next(resolved)
            finally:
                resolved.close()
        else:
            yield resolved
        return

    configured_url = normalize_database_url(settings.database_url)
    default_url = normalize_database_url(default_engine.url.render_as_string(hide_password=False))
    if configured_url == default_url:
        with SessionLocal() as db:
            yield db
        return

    scoped_engine = create_db_engine(settings.database_url)
    scoped_session_factory = sessionmaker(
        bind=scoped_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    try:
        with scoped_session_factory() as db:
            yield db
    finally:
        scoped_engine.dispose()


def _ensure_app_logging(settings: Settings) -> None:
    """Ensure wicps.* INFO logs (email dispatch, bootstrap admin) are visible under Uvicorn."""
    wicps_logger = logging.getLogger("wicps")
    if wicps_logger.level == logging.NOTSET:
        wicps_logger.setLevel(logging.INFO)
    if (
        (settings.environment or "").strip().lower() != "test"
        and not wicps_logger.handlers
        and not logging.getLogger().handlers
    ):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        wicps_logger.addHandler(handler)


def create_application(custom_settings: Settings | None = None) -> FastAPI:
    settings = custom_settings or get_settings()
    settings.validate_production_requirements()
    _ensure_app_logging(settings)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        try:
            with _open_startup_db_session(app_instance, settings) as db:
                db_ident = inspect_live_database_identity(db)
                if db_ident.get("dialect") == "postgresql":
                    logger.info(
                        "Startup DB identity: url=%s db=%s user=%s server=%s:%s "
                        "search_path=%s alembic_version=%s video_detection_jobs=%s cctv_cameras=%s",
                        db_ident["redacted_url"],
                        db_ident["database"],
                        db_ident["user"],
                        db_ident["server_addr"],
                        db_ident["server_port"],
                        db_ident["search_path"],
                        db_ident["alembic_version"],
                        db_ident["video_detection_jobs_regclass"],
                        db_ident["cctv_cameras_regclass"],
                    )
                    if db_ident["video_detection_jobs_regclass"] is None:
                        logger.warning(
                            "Startup schema warning: table 'public.video_detection_jobs' is NOT present "
                            "on connected PostgreSQL server %s:%s (db=%s, alembic_version=%s). "
                            "Check for a conflicting PostgreSQL instance on localhost/::1 or a shell DATABASE_URL override.",
                            db_ident["server_addr"],
                            db_ident["server_port"],
                            db_ident["database"],
                            db_ident["alembic_version"],
                        )
                bootstrap_admin_from_env(db, settings)
                if settings.auto_seed_demo_data:
                    seed_demo_data(db)
        except Exception as exc:
            if settings.is_production:
                logger.error(
                    "Production startup DB initialization failed (%s). Verify Alembic migrations are up to date with 'alembic -c alembic.ini upgrade head'.",
                    exc,
                )
            else:
                logger.warning("Startup DB initialization skipped: %s", exc)
        if settings.speciesnet_preload_on_startup:
            try:
                get_animal_detection_pipeline(settings).ensure_loaded()
            except Exception as exc:
                logger.warning("Startup SpeciesNet preload failed: %s", exc)
        if settings.megadescriptor_preload_on_startup and settings.megadescriptor_enabled:
            try:
                get_megadescriptor_extractor(settings).ensure_loaded()
            except Exception as exc:
                logger.warning("Startup MegaDescriptor preload failed: %s", exc)
        # Start video job stuck-job watchdog (with safe startup orphan recovery) in non-test environments
        # where a real session factory is configured; test harnesses invoke recover_stale_video_jobs directly.
        if (settings.environment or "").strip().lower() != "test":
            try:
                get_video_worker_manager(settings).start_watchdog(
                    session_factory=SessionLocal,
                    settings=settings,
                    run_startup_recovery=True,
                )
            except Exception as exc:
                logger.warning("Startup video watchdog initialization failed: %s", exc)
            try:
                get_night_watch_worker_manager(settings).start_sweeper(
                    session_factory=SessionLocal,
                    settings=settings,
                )
            except Exception as exc:
                logger.warning("Startup Night Watch sweeper initialization failed: %s", exc)
        yield
        try:
            get_video_worker_manager(settings).stop_watchdog(timeout=3.0)
        except Exception as exc:
            logger.warning("Error during video watchdog shutdown cleanup: %s", exc)
        try:
            stopped = get_cctv_worker_manager().stop_all(timeout=5.0)
            if stopped:
                logger.info("Gracefully stopped %d live CCTV worker(s) on shutdown.", stopped)
        except Exception as exc:
            logger.warning("Error during CCTV worker shutdown cleanup: %s", exc)
        try:
            get_hotspot_worker_manager().shutdown(wait=False)
        except Exception as exc:
            logger.warning("Error during hotspot worker shutdown cleanup: %s", exc)
        try:
            get_night_watch_worker_manager(settings).shutdown(wait=False)
        except Exception as exc:
            logger.warning("Error during Night Watch worker shutdown cleanup: %s", exc)
        try:
            from app.services.office_security_worker import get_office_security_worker_manager

            stopped_offsec = get_office_security_worker_manager().stop_all(timeout=5.0)
            if stopped_offsec:
                logger.info(
                    "Gracefully stopped %d Office Security worker(s) on shutdown.",
                    stopped_offsec,
                )
        except Exception as exc:
            logger.warning("Error during Office Security worker shutdown cleanup: %s", exc)

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Geospatial REST API for Wildlife Intelligence & Conflict Prediction System (WICPS). "
            "Built with FastAPI, SQLAlchemy 2.x, GeoAlchemy2, and PostgreSQL/PostGIS."
        ),
        openapi_url=None if settings.is_production else f"{settings.api_v1_prefix}/openapi.json",
        docs_url=None if settings.is_production else f"{settings.api_v1_prefix}/docs",
        lifespan=lifespan,
    )

    register_exception_handlers(application)

    limiter = SlidingWindowRateLimiter(
        max_requests=settings.rate_limit_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    application.state.rate_limiter = limiter
    strict_limits = {
        f"{settings.api_v1_prefix}/auth/login": (
            settings.auth_login_rate_limit_requests,
            settings.auth_login_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/auth/bootstrap-admin": (
            settings.auth_login_rate_limit_requests,
            settings.auth_login_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/auth/register": (
            settings.auth_register_rate_limit_requests,
            settings.auth_register_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/auth/forgot-password": (
            settings.auth_password_reset_rate_limit_requests,
            settings.auth_password_reset_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/auth/reset-password": (
            settings.auth_password_reset_rate_limit_requests,
            settings.auth_password_reset_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/auth/reset-password/validate": (
            settings.auth_password_reset_rate_limit_requests * 2,
            settings.auth_password_reset_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/assistant/chat": (
            settings.assistant_rate_limit_requests,
            settings.assistant_rate_limit_window_seconds,
        ),
        f"{settings.api_v1_prefix}/detections/videos/upload": (
            settings.video_detection_upload_rate_limit_requests,
            settings.video_detection_upload_rate_limit_window_seconds,
        ),
    }
    application.add_middleware(
        RateLimitMiddleware,
        limiter=limiter,
        exempt_paths={
            f"{settings.api_v1_prefix}/health",
            f"{settings.api_v1_prefix}/docs",
            f"{settings.api_v1_prefix}/openapi.json",
        },
        strict_route_limits=strict_limits,
    )

    # Register CORSMiddleware AFTER RateLimitMiddleware so CORS is outermost in Starlette's LIFO
    # middleware stack and attaches Access-Control-Allow-Origin even on 429/409/5xx responses.
    cors_kwargs: dict = {
        "allow_origins": settings.cors_origins_list,
        "allow_origin_regex": (settings.cors_origin_regex or None)
        if not settings.is_production or (settings.cors_origin_regex or "").strip()
        else None,
        "allow_credentials": True,
        "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        "allow_headers": [
            "Authorization",
            "Content-Type",
            "X-Requested-With",
            "X-Camera-Key",
            "Idempotency-Key",
            "Cache-Control",
            "Pragma",
        ],
        "expose_headers": [
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
        ],
    }
    if "allow_private_network" in inspect.signature(CORSMiddleware.__init__).parameters:
        cors_kwargs["allow_private_network"] = not settings.is_production

    application.add_middleware(CORSMiddleware, **cors_kwargs)

    if not settings.is_production:
        @application.middleware("http")
        async def private_network_access_middleware(request: Request, call_next):
            response = await call_next(request)
            if (
                request.method == "OPTIONS"
                and request.headers.get("access-control-request-private-network", "").lower() == "true"
                and "access-control-allow-origin" in response.headers
                and "access-control-allow-private-network" not in response.headers
            ):
                response.headers["Access-Control-Allow-Private-Network"] = "true"
            return response

    application.include_router(api_router, prefix=settings.api_v1_prefix)
    if custom_settings is not None:
        application.dependency_overrides[get_settings] = lambda: settings
    return application


app = create_application()
