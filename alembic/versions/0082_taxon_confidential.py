"""taxon.confidential — withhold a name with everything below it and all its synonyms.

The same local flag as on person, specimen and event (0043): never pushed to TaxonWorks, it
only says what an export leaves out. Set on one name; what it covers is computed
(`taxa.confidential_taxa`), never copied to specimens. Native ADD COLUMN: STRICT, CHECK, FK,
index and triggers of the table stay.

Revision ID: 0082
Revises: 0081
"""
from typing import Union

from alembic import op

revision: str = "0082"
down_revision: Union[str, None] = "0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE taxon ADD COLUMN confidential INTEGER NOT NULL DEFAULT 0 "
               "CONSTRAINT ck_taxon_confidential CHECK (confidential IN (0, 1))")


def downgrade() -> None:
    op.execute("ALTER TABLE taxon DROP COLUMN confidential")
