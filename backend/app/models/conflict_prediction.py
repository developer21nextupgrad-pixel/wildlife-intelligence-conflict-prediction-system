from datetime import datetime
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, TimestampMixin, utc_now


class PatrolRecommendationAction(TimestampMixin, Base):
    """Persisted officer acknowledge/dismiss audit records for conflict patrol recommendations.

    Advisory patrol recommendations never auto-dispatch patrols, never mutate existing
    `patrols` rows, and never create confirmed incidents. Officer review decisions are
    persisted here with full attribution.
    """

    __tablename__ = "patrol_recommendation_actions"
    __table_args__ = (
        CheckConstraint(
            "horizon_hours IN (24, 48, 72)",
            name="ck_patrol_rec_actions_horizon",
        ),
        CheckConstraint(
            "status IN ('acknowledged', 'dismissed')",
            name="ck_patrol_rec_actions_status",
        ),
        CheckConstraint(
            "risk_score >= 0 AND risk_score <= 100",
            name="ck_patrol_rec_actions_risk_score",
        ),
        Index(
            "ix_patrol_rec_actions_key_acted",
            "recommendation_key",
            "acted_at",
        ),
        Index(
            "ix_patrol_rec_actions_zone_horizon",
            "zone_id",
            "horizon_hours",
        ),
        Index("ix_patrol_rec_actions_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    recommendation_key: Mapped[str] = mapped_column(String(160), nullable=False)
    zone_id: Mapped[str] = mapped_column(String(120), nullable=False)
    zone_name: Mapped[str] = mapped_column(String(200), nullable=False)
    horizon_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    species: Mapped[str | None] = mapped_column(String(120), nullable=True)
    risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_category: Mapped[str] = mapped_column(String(24), nullable=False, default="Low")
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    acted_by: Mapped[str] = mapped_column(String(160), nullable=False)
    acted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
            name="fk_patrol_rec_actions_acted_by_user_id",
        ),
        nullable=True,
    )
    acted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
