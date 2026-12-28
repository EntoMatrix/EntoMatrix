"""permit.explore_filter: a permit or project that finds its records by a filter set in Explore (docs/permits.md)

JSON as in saved_search.payload, with the identifications that count: {"groups": [...], "id_scope": [...]}.
NULL: its own filters hold. A plain ADD COLUMN keeps everything else of the table.

Revision ID: 0089
Revises: 0088
"""
from typing import Union

from alembic import op

revision: str = "0089"
down_revision: Union[str, None] = "0088"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE permit ADD COLUMN explore_filter TEXT "
               "CONSTRAINT ck_permit_explore_filter_is_json CHECK (explore_filter IS NULL OR json_valid(explore_filter))")


def downgrade() -> None:
    op.execute("ALTER TABLE permit DROP COLUMN explore_filter")
