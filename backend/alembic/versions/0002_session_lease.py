"""Genie session lease: a turn owns the session through a short-transaction lease instead of a row lock
held across LLM and MCP calls.

Revision ID: 0002_session_lease
Revises: 0001_initial
Create Date: 2026-12-25
"""

from alembic import op

revision = "0002_session_lease"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
ALTER TABLE genie_sessions
  ADD COLUMN lease_owner      uuid,
  ADD COLUMN lease_expires_at timestamptz,
  ADD CONSTRAINT genie_sessions_lease_pair CHECK ((lease_owner IS NULL) = (lease_expires_at IS NULL));
""")


def downgrade() -> None:
    op.execute("""
ALTER TABLE genie_sessions
  DROP CONSTRAINT IF EXISTS genie_sessions_lease_pair,
  DROP COLUMN IF EXISTS lease_expires_at,
  DROP COLUMN IF EXISTS lease_owner;
""")
