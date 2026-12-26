"""taxonomy_compare, taxonomy_finding — the last comparison with TaxonWorks (#185).

The dashboard shows when the taxonomy was last compared and what is still open, also offline
and after a restart. "Keep mine" has to be remembered as well.

Two new tables; no existing one is touched. Nothing here is exported.

Revision ID: 0081
Revises: 0080
"""
from typing import Union

from alembic import op

revision: str = "0081"
down_revision: Union[str, None] = "0080"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE taxonomy_compare (
    id INTEGER PRIMARY KEY CONSTRAINT ck_taxonomy_compare_one_row CHECK (id = 1),
    compared_at TEXT NOT NULL,
    host TEXT NOT NULL,
    name_count INTEGER NOT NULL
) STRICT""")
    op.execute("""CREATE TABLE taxonomy_finding (
    id INTEGER PRIMARY KEY,
    taxon_id INTEGER NOT NULL REFERENCES taxon(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CONSTRAINT ck_taxonomy_finding_kind
        CHECK (kind IN ('synonymy', 'classification', 'unknown')),
    signature TEXT NOT NULL,
    payload TEXT NOT NULL,
    kept INTEGER NOT NULL DEFAULT 0 CONSTRAINT ck_taxonomy_finding_kept CHECK (kept IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT uq_taxonomy_finding UNIQUE (taxon_id, kind)
) STRICT""")


def downgrade() -> None:
    op.execute("DROP TABLE taxonomy_finding")
    op.execute("DROP TABLE taxonomy_compare")
