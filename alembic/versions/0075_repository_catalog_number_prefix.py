"""repository.catalog_number_prefix — what a collection's catalog numbers start with

Digitize → "other collection" puts it into the catalogNumber field, so only the number is
typed. A help for typing, nothing else: no existing or later record depends on it, and a
number without it stays valid. Free text, because the separator differs ("MHC-", "NHMW ");
a trailing space therefore counts. The own (default) collection does not use it: its numbers
are reserved codes, prefixed with dwc:collectionCode.

Native ADD COLUMN, so the table keeps STRICT, CHECKs, indexes and triggers.

Revision ID: 0075
Revises: 0074
"""
from typing import Union

from alembic import op

revision: str = "0075"
down_revision: Union[str, None] = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE repository ADD COLUMN catalog_number_prefix TEXT "
        "CONSTRAINT ck_repository_catalog_number_prefix_not_blank CHECK ("
        "catalog_number_prefix IS NULL OR length(trim(catalog_number_prefix)) > 0)")


def downgrade() -> None:
    op.execute("ALTER TABLE repository DROP COLUMN catalog_number_prefix")
