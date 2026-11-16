"""Add code_drafts.files and assignments.starter_files for multi-file workspaces.

Revision ID: 934aa67a5324
Revises: d2e3f4a5b6c7
Create Date: 2026-11-15 00:00:00.000000

"""
from alembic import op


revision = "934aa67a5324"
down_revision = "d2e3f4a5b6c7"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE code_drafts ADD COLUMN IF NOT EXISTS files JSON")
    op.execute("ALTER TABLE assignments ADD COLUMN IF NOT EXISTS starter_files JSON")


def downgrade():
    op.execute("ALTER TABLE assignments DROP COLUMN IF EXISTS starter_files")
    op.execute("ALTER TABLE code_drafts DROP COLUMN IF EXISTS files")
