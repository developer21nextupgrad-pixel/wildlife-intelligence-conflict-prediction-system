"""Night Watch Part 2 — Smart Emergency Notifications, WhatsApp Cloud API & Escalation schema.

Revision ID: 0017_nw_notify_escalation
Revises: 0016_night_watch_foundation
Create Date: 2026-12-15 22:45:00

Strictly additive, reversible migration that:
1. Adds optional officer WhatsApp contact/user-link/active columns to ``forest_officers``.
2. Extends ``alert_delivery_attempts`` with Meta WhatsApp Cloud API message correlation,
   provider status tracking, failure classification, exponential backoff retry metadata,
   dead-letter timestamp, and escalation-level linkage.
3. Creates ``night_watch_escalation_policies`` for configurable global/range/zone escalation rules.
4. Creates ``night_watch_escalation_events`` for immutable escalation & officer lifecycle audit logs.
5. Creates ``whatsapp_webhook_events`` for replay-safe inbound Meta webhook tracking.

Safety guarantees:
- Does NOT drop, rename, or mutate existing production tables or records.
- Compatible with PostgreSQL/PostGIS, SQLite (via batch_alter_table), and Alembic offline SQL mode.
- Revision ID length is 25 characters (<= VARCHAR(32) alembic_version limit).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.models.base import GUID


revision: str = "0017_nw_notify_escalation"
down_revision: Union[str, Sequence[str], None] = "0016_night_watch_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_offline_mode() -> bool:
    try:
        return bool(context.is_offline_mode())
    except (NameError, AttributeError):
        return False


def _is_postgres(bind) -> bool:
    if _is_offline_mode():
        dialect = context.get_context().dialect
        return bool(dialect and dialect.name == "postgresql")
    return bool(bind is not None and bind.dialect.name == "postgresql")


def _get_inspector(bind) -> sa.Inspector | None:
    if _is_offline_mode():
        return None
    return sa.inspect(bind)


def _has_table(
    inspector: sa.Inspector | None, table_name: str, *, offline_default: bool = False
) -> bool:
    if inspector is None:
        return offline_default
    return table_name in set(inspector.get_table_names())


def _has_column(
    inspector: sa.Inspector | None,
    table_name: str,
    column_name: str,
    *,
    offline_default: bool = False,
) -> bool:
    if inspector is None:
        return offline_default
    cols = {c["name"] for c in inspector.get_columns(table_name)}
    return column_name in cols


def _has_index(
    inspector: sa.Inspector | None,
    table_name: str,
    index_name: str,
    *,
    offline_default: bool = False,
) -> bool:
    if inspector is None:
        return offline_default
    indexes = {idx["name"] for idx in inspector.get_indexes(table_name)}
    return index_name in indexes


def _json_type(is_pg: bool):
    return postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)
    is_pg = _is_postgres(bind)
    json_t = _json_type(is_pg)

    # 1. Extend existing forest_officers with additive WhatsApp & user-link fields
    if _has_table(inspector, "forest_officers", offline_default=True):
        with op.batch_alter_table("forest_officers") as batch_op:
            if not _has_column(inspector, "forest_officers", "whatsapp_phone", offline_default=False):
                batch_op.add_column(sa.Column("whatsapp_phone", sa.String(length=32), nullable=True))
            if not _has_column(inspector, "forest_officers", "user_id", offline_default=False):
                batch_op.add_column(sa.Column("user_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_forest_officers_user_id",
                    "users",
                    ["user_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "forest_officers", "is_active", offline_default=False):
                batch_op.add_column(
                    sa.Column(
                        "is_active",
                        sa.Boolean(),
                        nullable=False,
                        server_default=sa.text("true"),
                    )
                )
        if not _has_index(inspector, "forest_officers", "ix_forest_officers_user_id", offline_default=False):
            op.create_index("ix_forest_officers_user_id", "forest_officers", ["user_id"])

    # 2. Extend existing alert_delivery_attempts with provider tracking & retry queue fields
    if _has_table(inspector, "alert_delivery_attempts", offline_default=True):
        with op.batch_alter_table("alert_delivery_attempts") as batch_op:
            if not _has_column(inspector, "alert_delivery_attempts", "provider_message_id", offline_default=False):
                batch_op.add_column(sa.Column("provider_message_id", sa.String(length=160), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "provider_status", offline_default=False):
                batch_op.add_column(sa.Column("provider_status", sa.String(length=48), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "provider_response_json", offline_default=False):
                batch_op.add_column(sa.Column("provider_response_json", sa.JSON(), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "failure_category", offline_default=False):
                batch_op.add_column(sa.Column("failure_category", sa.String(length=48), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "escalation_level", offline_default=False):
                batch_op.add_column(
                    sa.Column(
                        "escalation_level",
                        sa.Integer(),
                        nullable=False,
                        server_default=sa.text("0"),
                    )
                )
            if not _has_column(inspector, "alert_delivery_attempts", "retry_count", offline_default=False):
                batch_op.add_column(
                    sa.Column(
                        "retry_count",
                        sa.Integer(),
                        nullable=False,
                        server_default=sa.text("0"),
                    )
                )
            if not _has_column(inspector, "alert_delivery_attempts", "max_retries", offline_default=False):
                batch_op.add_column(
                    sa.Column(
                        "max_retries",
                        sa.Integer(),
                        nullable=False,
                        server_default=sa.text("3"),
                    )
                )
            if not _has_column(inspector, "alert_delivery_attempts", "next_retry_at", offline_default=False):
                batch_op.add_column(sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "sent_at", offline_default=False):
                batch_op.add_column(sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "delivered_at", offline_default=False):
                batch_op.add_column(sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "dead_lettered_at", offline_default=False):
                batch_op.add_column(sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "template_name", offline_default=False):
                batch_op.add_column(sa.Column("template_name", sa.String(length=128), nullable=True))
            if not _has_column(inspector, "alert_delivery_attempts", "updated_at", offline_default=False):
                batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

        if not _has_index(
            inspector, "alert_delivery_attempts", "ix_alert_delivery_attempts_provider_msg", offline_default=False
        ):
            op.create_index(
                "ix_alert_delivery_attempts_provider_msg",
                "alert_delivery_attempts",
                ["provider_message_id"],
            )
        if not _has_index(
            inspector, "alert_delivery_attempts", "ix_alert_delivery_attempts_retry_queue", offline_default=False
        ):
            op.create_index(
                "ix_alert_delivery_attempts_retry_queue",
                "alert_delivery_attempts",
                ["status", "next_retry_at"],
            )

    # 3. Create night_watch_escalation_policies
    if not _has_table(inspector, "night_watch_escalation_policies", offline_default=False):
        op.create_table(
            "night_watch_escalation_policies",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("scope_type", sa.String(length=24), nullable=False, server_default="global"),
            sa.Column("forest_range", sa.String(length=120), nullable=True),
            sa.Column("risk_zone_id", GUID(), nullable=True),
            sa.Column("min_severity", sa.String(length=24), nullable=False, server_default="Medium"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("ack_timeout_minutes", sa.Integer(), nullable=False, server_default=sa.text("10")),
            sa.Column("max_escalation_levels", sa.Integer(), nullable=False, server_default=sa.text("2")),
            sa.Column("retry_interval_minutes", sa.Integer(), nullable=False, server_default=sa.text("5")),
            sa.Column("max_notification_retries", sa.Integer(), nullable=False, server_default=sa.text("3")),
            sa.Column(
                "critical_immediate_dispatch",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column(
                "critical_notify_supervisor",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("channels_json", json_t, nullable=False),
            sa.Column("primary_officer_id", GUID(), nullable=True),
            sa.Column("backup_officer_id", GUID(), nullable=True),
            sa.Column("supervisor_officer_id", GUID(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(length=160), nullable=True),
            sa.Column("updated_by", sa.String(length=160), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(["risk_zone_id"], ["risk_zones.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["primary_officer_id"], ["forest_officers.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["backup_officer_id"], ["forest_officers.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["supervisor_officer_id"], ["forest_officers.id"], ondelete="SET NULL"),
            sa.CheckConstraint(
                "scope_type IN ('global', 'forest_range', 'risk_zone')",
                name="ck_nw_esc_policy_scope_type",
            ),
            sa.CheckConstraint(
                "min_severity IN ('Low', 'Medium', 'High', 'Critical')",
                name="ck_nw_esc_policy_min_severity",
            ),
            sa.CheckConstraint(
                "ack_timeout_minutes >= 1 AND ack_timeout_minutes <= 240",
                name="ck_nw_esc_policy_ack_timeout",
            ),
            sa.CheckConstraint(
                "max_escalation_levels >= 1 AND max_escalation_levels <= 3",
                name="ck_nw_esc_policy_max_levels",
            ),
            sa.CheckConstraint(
                "retry_interval_minutes >= 1 AND retry_interval_minutes <= 120",
                name="ck_nw_esc_policy_retry_interval",
            ),
            sa.CheckConstraint(
                "max_notification_retries >= 0 AND max_notification_retries <= 10",
                name="ck_nw_esc_policy_max_retries",
            ),
        )
        op.create_index(
            "ix_nw_esc_policy_scope_enabled",
            "night_watch_escalation_policies",
            ["scope_type", "enabled"],
        )
        op.create_index(
            "ix_nw_esc_policy_range_enabled",
            "night_watch_escalation_policies",
            ["forest_range", "enabled"],
        )
        op.create_index(
            "ix_nw_esc_policy_zone_enabled",
            "night_watch_escalation_policies",
            ["risk_zone_id", "enabled"],
        )

    # 4. Create night_watch_escalation_events
    if not _has_table(inspector, "night_watch_escalation_events", offline_default=False):
        op.create_table(
            "night_watch_escalation_events",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("alert_id", GUID(), nullable=False),
            sa.Column("policy_id", GUID(), nullable=True),
            sa.Column("escalation_level", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("event_type", sa.String(length=48), nullable=False),
            sa.Column("target_officer_id", GUID(), nullable=True),
            sa.Column("target_officer_name", sa.String(length=160), nullable=True),
            sa.Column("previous_officer_id", GUID(), nullable=True),
            sa.Column("previous_status", sa.String(length=48), nullable=True),
            sa.Column("new_status", sa.String(length=48), nullable=True),
            sa.Column("actor_name", sa.String(length=160), nullable=False),
            sa.Column("actor_role", sa.String(length=48), nullable=True),
            sa.Column("acted_by_user_id", GUID(), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("idempotency_key", sa.String(length=220), nullable=True),
            sa.Column("metadata_json", json_t, nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("idempotency_key", name="uq_nw_esc_ev_idempotency_key"),
            sa.ForeignKeyConstraint(["alert_id"], ["alerts.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(
                ["policy_id"], ["night_watch_escalation_policies.id"], ondelete="SET NULL"
            ),
            sa.ForeignKeyConstraint(["target_officer_id"], ["forest_officers.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["previous_officer_id"], ["forest_officers.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["acted_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.CheckConstraint(
                "escalation_level >= 0 AND escalation_level <= 10",
                name="ck_nw_esc_ev_level",
            ),
        )
        op.create_index(
            "ix_nw_esc_ev_alert_created",
            "night_watch_escalation_events",
            ["alert_id", "created_at"],
        )
        op.create_index(
            "ix_nw_esc_ev_alert_level",
            "night_watch_escalation_events",
            ["alert_id", "escalation_level"],
        )
        op.create_index("ix_nw_esc_ev_type", "night_watch_escalation_events", ["event_type"])

    # 5. Create whatsapp_webhook_events
    if not _has_table(inspector, "whatsapp_webhook_events", offline_default=False):
        op.create_table(
            "whatsapp_webhook_events",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("dedup_key", sa.String(length=220), nullable=False),
            sa.Column("provider_message_id", sa.String(length=160), nullable=True),
            sa.Column("provider_status", sa.String(length=48), nullable=True),
            sa.Column("recipient_masked", sa.String(length=32), nullable=True),
            sa.Column("delivery_attempt_id", GUID(), nullable=True),
            sa.Column(
                "signature_verified",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("processing_outcome", sa.String(length=48), nullable=False),
            sa.Column("raw_status_json", json_t, nullable=True),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("dedup_key", name="uq_wa_webhook_dedup_key"),
            sa.ForeignKeyConstraint(
                ["delivery_attempt_id"], ["alert_delivery_attempts.id"], ondelete="SET NULL"
            ),
        )
        op.create_index("ix_wa_webhook_msg_id", "whatsapp_webhook_events", ["provider_message_id"])
        op.create_index("ix_wa_webhook_received_at", "whatsapp_webhook_events", ["received_at"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)

    if _has_table(inspector, "whatsapp_webhook_events", offline_default=True):
        op.drop_table("whatsapp_webhook_events")

    if _has_table(inspector, "night_watch_escalation_events", offline_default=True):
        op.drop_table("night_watch_escalation_events")

    if _has_table(inspector, "night_watch_escalation_policies", offline_default=True):
        op.drop_table("night_watch_escalation_policies")

    if _has_table(inspector, "alert_delivery_attempts", offline_default=True):
        if _has_index(
            inspector, "alert_delivery_attempts", "ix_alert_delivery_attempts_retry_queue", offline_default=True
        ):
            op.drop_index("ix_alert_delivery_attempts_retry_queue", table_name="alert_delivery_attempts")
        if _has_index(
            inspector, "alert_delivery_attempts", "ix_alert_delivery_attempts_provider_msg", offline_default=True
        ):
            op.drop_index("ix_alert_delivery_attempts_provider_msg", table_name="alert_delivery_attempts")
        with op.batch_alter_table("alert_delivery_attempts") as batch_op:
            for col in (
                "updated_at",
                "template_name",
                "dead_lettered_at",
                "delivered_at",
                "sent_at",
                "next_retry_at",
                "max_retries",
                "retry_count",
                "escalation_level",
                "failure_category",
                "provider_response_json",
                "provider_status",
                "provider_message_id",
            ):
                if _has_column(inspector, "alert_delivery_attempts", col, offline_default=True):
                    batch_op.drop_column(col)

    if _has_table(inspector, "forest_officers", offline_default=True):
        if _has_index(inspector, "forest_officers", "ix_forest_officers_user_id", offline_default=True):
            op.drop_index("ix_forest_officers_user_id", table_name="forest_officers")
        with op.batch_alter_table("forest_officers") as batch_op:
            for col in ("is_active", "user_id", "whatsapp_phone"):
                if _has_column(inspector, "forest_officers", col, offline_default=True):
                    batch_op.drop_column(col)
