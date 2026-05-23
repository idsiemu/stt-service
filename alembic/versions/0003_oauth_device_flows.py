"""oauth device flows

Revision ID: 0003_oauth_device_flows
Revises: 0002_user_auth_llm
Create Date: 2026-05-22

"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003_oauth_device_flows"
down_revision = "0002_user_auth_llm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "oauth_device_flows",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("encrypted_device_auth_id", sa.Text, nullable=False),
        sa.Column("user_code", sa.String(64), nullable=False),
        sa.Column("verification_uri", sa.String(512), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("interval_sec", sa.Integer, nullable=False, server_default="5"),
        sa.Column("expires_at", sa.DateTime, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime, nullable=True),
        sa.Column("llm_connection_id", sa.String(32), nullable=True),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["user_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["llm_connection_id"], ["llm_connections.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_oauth_device_flows_user_id", "oauth_device_flows", ["user_id"])
    op.create_index("ix_oauth_device_flows_user_status", "oauth_device_flows", ["user_id", "status"])
    op.create_index("ix_oauth_device_flows_expires", "oauth_device_flows", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_oauth_device_flows_expires", table_name="oauth_device_flows")
    op.drop_index("ix_oauth_device_flows_user_status", table_name="oauth_device_flows")
    op.drop_index("ix_oauth_device_flows_user_id", table_name="oauth_device_flows")
    op.drop_table("oauth_device_flows")
