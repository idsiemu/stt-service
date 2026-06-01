"""align user email index with orm metadata

Revision ID: 0004_align_user_email_index
Revises: 0003_oauth_device_flows
Create Date: 2026-05-23

"""
from __future__ import annotations

from alembic import op

revision = "0004_align_user_email_index"
down_revision = "0003_oauth_device_flows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_user_accounts_email", "user_accounts", type_="unique")
    op.drop_index("ix_user_accounts_email", table_name="user_accounts")
    op.create_index("ix_user_accounts_email", "user_accounts", ["email"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_user_accounts_email", table_name="user_accounts")
    op.create_unique_constraint("uq_user_accounts_email", "user_accounts", ["email"])
    op.create_index("ix_user_accounts_email", "user_accounts", ["email"], unique=False)
