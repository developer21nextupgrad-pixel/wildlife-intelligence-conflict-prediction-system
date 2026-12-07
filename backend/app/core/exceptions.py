import logging
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.services.storage import ObjectStorageError

logger = logging.getLogger("wicps.api")


def _extract_db_sqlstate(exc: SQLAlchemyError) -> str | None:
    """Safely extract PostgreSQL SQLSTATE (psycopg v3 `sqlstate` or psycopg2 `pgcode`)."""
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    for attr in ("sqlstate", "pgcode"):
        code = getattr(orig, attr, None)
        if isinstance(code, str) and code.strip():
            return code.strip()
    return None


def _is_missing_schema_object_error(exc: SQLAlchemyError, sqlstate: str | None) -> bool:
    """Detect missing table/column schema drift (PG 42P01/42703 or SQLite no such table/column)."""
    if sqlstate in {"42P01", "42703"}:
        return True
    orig = getattr(exc, "orig", None)
    msg = str(orig or exc).lower()
    return (
        isinstance(exc, (ProgrammingError, OperationalError))
        and (
            "undefinedtable" in type(orig).__name__.lower()
            or "undefinedcolumn" in type(orig).__name__.lower()
            or "does not exist" in msg
            or "no such table" in msg
            or "no such column" in msg
        )
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", []))
            errors.append(
                {
                    "field": loc,
                    "message": err.get("msg", "Invalid input"),
                    "type": err.get("type", "validation_error"),
                }
            )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "error": "validation_error",
                "detail": "Request validation failed. Check field formats and bounds.",
                "errors": errors,
                "path": request.url.path,
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": "http_error",
                "detail": str(exc.detail),
                "path": request.url.path,
            },
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(IntegrityError)
    async def integrity_exception_handler(
        request: Request, exc: IntegrityError
    ) -> JSONResponse:
        sqlstate = _extract_db_sqlstate(exc)
        logger.warning(
            "Database integrity error on %s [type=%s sqlstate=%s]: %s",
            request.url.path,
            type(exc).__name__,
            sqlstate or "unknown",
            exc.orig if getattr(exc, "orig", None) is not None else exc,
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": "integrity_conflict",
                "detail": "Database constraint violation (duplicate code or invalid reference).",
                "path": request.url.path,
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def sqlalchemy_exception_handler(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        sqlstate = _extract_db_sqlstate(exc)
        orig = getattr(exc, "orig", None)
        orig_type = type(orig).__name__ if orig is not None else "None"

        if _is_missing_schema_object_error(exc, sqlstate):
            logger.error(
                "Database schema mismatch on %s [exc=%s orig=%s sqlstate=%s]. "
                "Pending Alembic migrations must be applied (`alembic -c alembic.ini upgrade head`).",
                request.url.path,
                type(exc).__name__,
                orig_type,
                sqlstate or "unknown",
            )
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "database_schema_out_of_date",
                    "detail": (
                        "Database schema is missing required tables or columns. "
                        "Apply pending Alembic migrations before retrying."
                    ),
                    "path": request.url.path,
                },
            )

        if isinstance(exc, OperationalError):
            auth_hint = (
                " Verify DATABASE_URL credentials and ensure localhost/127.0.0.1 targets the intended PostgreSQL instance."
                if sqlstate == "28P01" or "password authentication failed" in str(orig or exc).lower()
                else ""
            )
            logger.error(
                "Database operational/connectivity error on %s [exc=%s orig=%s sqlstate=%s].%s",
                request.url.path,
                type(exc).__name__,
                orig_type,
                sqlstate or "unknown",
                auth_hint,
            )
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "error": "database_unavailable",
                    "detail": "Database operation failed or database is temporarily unreachable.",
                    "path": request.url.path,
                },
            )

        logger.error(
            "Database error on %s [exc=%s orig=%s sqlstate=%s]: %s",
            request.url.path,
            type(exc).__name__,
            orig_type,
            sqlstate or "unknown",
            orig if orig is not None else exc,
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": "database_unavailable",
                "detail": "Database operation failed or database is temporarily unreachable.",
                "path": request.url.path,
            },
        )

    @app.exception_handler(ObjectStorageError)
    async def object_storage_exception_handler(
        request: Request, exc: ObjectStorageError
    ) -> JSONResponse:
        logger.error("Object storage error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={
                "error": "object_storage_error",
                "detail": str(exc),
                "path": request.url.path,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled server exception on %s", request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": "internal_server_error",
                "detail": "An unexpected internal server error occurred.",
                "path": request.url.path,
            },
        )
