"""identification_kept — specimens that stay under a name that is a synonym today (#185).

An identification by a specialist under an older name is no mistake. Marked here, the health
check no longer counts it. By specimen, not by determination: saving a specimen may write its
determinations anew. It holds for this name and this valid name only (`taxonomy_health`).

A new table; no existing one is touched. Never exported.

Revision ID: 0083
Revises: 0082
"""
from typing import Union

from alembic import op

revision: str = "0083"
down_revision: Union[str, None] = "0082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE identification_kept (
    collection_object_id INTEGER PRIMARY KEY REFERENCES collection_object(id) ON DELETE CASCADE,
    taxon_id INTEGER NOT NULL REFERENCES taxon(id) ON DELETE CASCADE,
    valid_taxon_id INTEGER NOT NULL REFERENCES taxon(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT""")


def downgrade() -> None:
    op.execute("DROP TABLE identification_kept")
