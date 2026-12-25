"""repository.catalog_number_incremental — are this collection's catalog numbers counted up?

Only then does Digitize → "other collection" offer "+1" (previous number + 1). Off by default:
many collections' identifiers are not consecutive, some are not even numerical.

Native ADD COLUMN, so the table keeps STRICT, CHECKs, indexes and triggers.

Revision ID: 0076
Revises: 0075
"""
from typing import Union

from alembic import op

revision: str = "0076"
down_revision: Union[str, None] = "0075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE repository ADD COLUMN catalog_number_incremental INTEGER NOT NULL DEFAULT 0 "
        "CONSTRAINT ck_repository_catalog_number_incremental CHECK ("
        "catalog_number_incremental IN (0, 1))")


def downgrade() -> None:
    op.execute("ALTER TABLE repository DROP COLUMN catalog_number_incremental")
