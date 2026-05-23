"""user auth and llm connections

Revision ID: 0002_user_auth_llm
Revises: 0001_init
Create Date: 2026-05-21

"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_user_auth_llm"
down_revision = "0001_init"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_accounts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(512), nullable=False),
        sa.Column("display_name", sa.String(128), nullable=True),
        sa.Column("disabled_at", sa.DateTime, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email", name="uq_user_accounts_email"),
    )
    op.create_index("ix_user_accounts_email", "user_accounts", ["email"])

    op.add_column("recordings", sa.Column("user_id", sa.String(32), nullable=True))
    op.add_column("recordings", sa.Column("title", sa.String(255), nullable=True))
    op.add_column("recordings", sa.Column("started_at", sa.DateTime, nullable=True))
    op.add_column("recordings", sa.Column("ended_at", sa.DateTime, nullable=True))
    op.create_index("ix_recordings_user_id", "recordings", ["user_id"])
    op.create_foreign_key(
        "fk_recordings_user_id_user_accounts",
        "recordings",
        "user_accounts",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )

    for table in ("chunks", "segments", "jobs", "voice_profiles", "events"):
        op.add_column(table, sa.Column("user_id", sa.String(32), nullable=True))
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])
        op.create_foreign_key(
            f"fk_{table}_user_id_user_accounts",
            table,
            "user_accounts",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )

    op.create_index("ix_chunks_user_recording_index", "chunks", ["user_id", "recording_id", "chunk_index"])
    op.create_index("ix_segments_user_recording_start", "segments", ["user_id", "recording_id", "start_sec"])
    op.create_index("ix_jobs_user_status_created", "jobs", ["user_id", "status", "created_at"])
    op.create_index("ix_voice_profiles_user_recording", "voice_profiles", ["user_id", "recording_id"])
    op.create_index("ix_events_user_recording_id", "events", ["user_id", "recording_id", "id"])

    op.create_table(
        "llm_connections",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("account_email", sa.String(255), nullable=True),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="connected"),
        sa.Column("encrypted_access_token", sa.Text, nullable=True),
        sa.Column("encrypted_refresh_token", sa.Text, nullable=True),
        sa.Column("encrypted_api_key", sa.Text, nullable=True),
        sa.Column("token_expires_at", sa.DateTime, nullable=True),
        sa.Column("scopes", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_at", sa.DateTime, nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["user_accounts.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_llm_connections_user_id", "llm_connections", ["user_id"])
    op.create_index("ix_llm_connections_user_status", "llm_connections", ["user_id", "status"])

    op.create_table(
        "meeting_summaries",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("recording_id", sa.String(64), nullable=False),
        sa.Column("llm_connection_id", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("summary_type", sa.String(64), nullable=False),
        sa.Column("markdown", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["user_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recording_id"], ["recordings.recording_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["llm_connection_id"], ["llm_connections.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_meeting_summaries_user_id", "meeting_summaries", ["user_id"])
    op.create_index("ix_meeting_summaries_user_recording", "meeting_summaries", ["user_id", "recording_id"])


def downgrade() -> None:
    op.drop_index("ix_meeting_summaries_user_recording", table_name="meeting_summaries")
    op.drop_index("ix_meeting_summaries_user_id", table_name="meeting_summaries")
    op.drop_table("meeting_summaries")

    op.drop_index("ix_llm_connections_user_status", table_name="llm_connections")
    op.drop_index("ix_llm_connections_user_id", table_name="llm_connections")
    op.drop_table("llm_connections")

    op.drop_index("ix_events_user_recording_id", table_name="events")
    op.drop_index("ix_voice_profiles_user_recording", table_name="voice_profiles")
    op.drop_index("ix_jobs_user_status_created", table_name="jobs")
    op.drop_index("ix_segments_user_recording_start", table_name="segments")
    op.drop_index("ix_chunks_user_recording_index", table_name="chunks")

    for table in ("events", "voice_profiles", "jobs", "segments", "chunks"):
        op.drop_constraint(f"fk_{table}_user_id_user_accounts", table, type_="foreignkey")
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_column(table, "user_id")

    op.drop_constraint("fk_recordings_user_id_user_accounts", "recordings", type_="foreignkey")
    op.drop_index("ix_recordings_user_id", table_name="recordings")
    op.drop_column("recordings", "ended_at")
    op.drop_column("recordings", "started_at")
    op.drop_column("recordings", "title")
    op.drop_column("recordings", "user_id")

    op.drop_index("ix_user_accounts_email", table_name="user_accounts")
    op.drop_table("user_accounts")
