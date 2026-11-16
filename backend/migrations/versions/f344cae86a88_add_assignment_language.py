"""Add assignments.language (python or java).

Revision ID: f344cae86a88
Revises: 934aa67a5324
Create Date: 2026-11-15 00:00:00.000000

"""
from alembic import op


revision = "f344cae86a88"
down_revision = "934aa67a5324"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE assignments ADD COLUMN IF NOT EXISTS language VARCHAR NOT NULL DEFAULT 'python'")


def downgrade():
    op.execute("ALTER TABLE assignments DROP COLUMN IF EXISTS language")
