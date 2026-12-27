"""permit_field_occurrence: field occurrences the user put to a permit or project (docs/permits.md)

Only by hand: the conditions of a permit look for collection objects, and limits count what was
taken. One new STRICT table beside permit_specimen (0078), nothing is rebuilt. Downgrade drops it.

Revision ID: 0088
Revises: 0087
"""
from typing import Union

from alembic import op

revision: str = "0088"
down_revision: Union[str, None] = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE permit_field_occurrence (
            id                  INTEGER PRIMARY KEY,
            permit_id           INTEGER NOT NULL REFERENCES permit(id) ON DELETE CASCADE,
            field_occurrence_id INTEGER NOT NULL REFERENCES field_occurrence(id) ON DELETE CASCADE,
            created_at          TEXT    NOT NULL,
            updated_at          TEXT    NOT NULL,
            CONSTRAINT uq_permit_field_occurrence UNIQUE (permit_id, field_occurrence_id)
        ) STRICT
    """)
    op.execute("CREATE INDEX ix_permit_field_occurrence_fo ON permit_field_occurrence (field_occurrence_id)")


def downgrade() -> None:
    op.execute("DROP TABLE permit_field_occurrence")
