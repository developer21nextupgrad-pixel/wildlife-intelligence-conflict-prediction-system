from datetime import datetime, timezone
import json
import uuid

from geoalchemy2 import Geometry
from pgvector.sqlalchemy import Vector as PGVector
from sqlalchemy import JSON, Boolean, DateTime, Text, func, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import CHAR, TypeDecorator


class PortableGeometry(TypeDecorator):
    """Native PostGIS Geometry on PostgreSQL (and offline DDL); WKT Text on SQLite engines."""

    impl = Text
    cache_ok = True

    def __init__(
        self,
        geometry_type: str,
        srid: int = 4326,
        spatial_index: bool = False,
        management: bool = False,
    ) -> None:
        super().__init__()
        self.geometry_type = geometry_type
        self.srid = srid
        self.spatial_index = spatial_index
        self.management = management

    def _pg_geometry(self) -> Geometry:
        return Geometry(
            geometry_type=self.geometry_type,
            srid=self.srid,
            spatial_index=self.spatial_index,
            management=self.management,
        )

    def load_dialect_impl(self, dialect):
        if dialect is None:
            # Offline Alembic SQL generation / GeoAlchemy2 DDL hooks expect a Geometry
            # type exposing attributes such as `spatial_index` and `management`.
            return self._pg_geometry()
        if dialect.name == "postgresql":
            return dialect.type_descriptor(self._pg_geometry())
        return dialect.type_descriptor(Text())


class PortableVector(TypeDecorator):
    """Native pgvector VECTOR(dim) on PostgreSQL; JSON float list on SQLite engines."""

    impl = JSON
    comparator_factory = PGVector.comparator_factory
    cache_ok = True

    def __init__(self, dim: int = 768) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):
        if dialect is None:
            return JSON()
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PGVector(self.dim))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return [float(x) for x in value]

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            return [float(x) for x in json.loads(value)]
        return [float(x) for x in value]



class GUID(TypeDecorator):
    """Platform-independent UUID type: uses native PostgreSQL UUID, CHAR(36) elsewhere."""

    impl = CHAR
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect is None:
            return CHAR(36)
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=True))
        return dialect.type_descriptor(CHAR(36))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if dialect is not None and dialect.name == "postgresql":
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        return str(value)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )


class DemoFlagMixin:
    is_demo: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        index=True,
    )
