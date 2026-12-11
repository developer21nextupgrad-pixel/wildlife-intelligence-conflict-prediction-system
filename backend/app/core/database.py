from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all WICPS SQLAlchemy 2.x models."""


def normalize_database_url(raw_url: str) -> str:
    """Normalize standard PostgreSQL URLs to the installed psycopg v3 driver."""
    url = (raw_url or "").strip()
    if len(url) >= 2 and url[0] == url[-1] and url[0] in {"'", '"'}:
        url = url[1:-1].strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    if url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + url[len("postgresql+psycopg2://") :]
    return url


def redact_database_url(raw_url: str) -> str:
    """Return a log-safe database URL with any password masked."""
    normalized = normalize_database_url(raw_url)
    if not normalized:
        return "<unset>"
    try:
        return make_url(normalized).render_as_string(hide_password=True)
    except Exception:
        return "<invalid-database-url>"


def create_db_engine(database_url: str | None = None) -> Engine:
    settings = get_settings()
    url = normalize_database_url(database_url or settings.database_url)

    engine_kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "future": True,
    }
    if url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    else:
        engine_kwargs["pool_size"] = 5
        engine_kwargs["max_overflow"] = 10

    return create_engine(url, **engine_kwargs)


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def is_postgres_backend(db: Session | Engine | None = None) -> bool:
    if db is not None:
        if isinstance(db, Session) or callable(getattr(db, "get_bind", None)):
            bind = db.get_bind()
            dialect = getattr(bind, "dialect", None)
            return getattr(dialect, "name", None) == "postgresql"
        if isinstance(db, Engine) or hasattr(db, "dialect"):
            dialect = getattr(db, "dialect", None)
            return getattr(dialect, "name", None) == "postgresql"
    return engine.dialect.name == "postgresql"


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database_health(db: Session) -> dict[str, Any]:
    db.execute(text("SELECT 1"))
    dialect = db.get_bind().dialect.name
    postgis_version: str | None = None

    if dialect == "postgresql":
        try:
            with db.begin_nested():
                row = db.execute(text("SELECT PostGIS_Version()")).scalar()
                postgis_version = str(row) if row is not None else None
        except Exception:
            postgis_version = None

    return {
        "connected": True,
        "dialect": dialect,
        "postgis_enabled": postgis_version is not None,
        "postgis_version": postgis_version,
    }


def inspect_live_database_identity(db: Session) -> dict[str, Any]:
    """Return safe, credential-free diagnostics for the live DB connection backing this session."""
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else "unknown"
    raw_url = str(bind.url) if bind is not None and hasattr(bind, "url") else ""
    info: dict[str, Any] = {
        "redacted_url": redact_database_url(raw_url) if raw_url else "<unknown>",
        "dialect": dialect,
        "database": None,
        "user": None,
        "server_addr": None,
        "server_port": None,
        "search_path": None,
        "alembic_version": None,
        "video_detection_jobs_regclass": None,
        "cctv_cameras_regclass": None,
    }

    if dialect == "postgresql":
        try:
            with db.begin_nested():
                row = db.execute(
                    text(
                        "SELECT current_database(), current_user, "
                        "inet_server_addr()::text, inet_server_port(), "
                        "current_setting('search_path'), "
                        "to_regclass('public.video_detection_jobs')::text, "
                        "to_regclass('public.cctv_cameras')::text"
                    )
                ).one()
                info["database"] = row[0]
                info["user"] = row[1]
                info["server_addr"] = row[2]
                info["server_port"] = row[3]
                info["search_path"] = row[4]
                info["video_detection_jobs_regclass"] = row[5]
                info["cctv_cameras_regclass"] = row[6]
        except Exception:
            pass

    try:
        with db.begin_nested():
            rev = db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
            info["alembic_version"] = str(rev) if rev is not None else None
    except Exception:
        info["alembic_version"] = None

    return info
