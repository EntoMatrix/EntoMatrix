"""export_template: the columns of a table export under a name (docs/export.md)

One new STRICT table, built like saved_search (0065). Downgrade drops it.

Revision ID: 0087
Revises: 0086
"""
from typing import Union

from alembic import op

revision: str = "0087"
down_revision: Union[str, None] = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE export_template (
            id          INTEGER PRIMARY KEY,
            name        TEXT    NOT NULL,
            payload     TEXT    NOT NULL,
            is_default  INTEGER NOT NULL DEFAULT 0,
            sort_order  INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT    NOT NULL,
            updated_at  TEXT    NOT NULL,
            CONSTRAINT uq_export_template_name       UNIQUE (name),
            CONSTRAINT ck_export_template_is_default CHECK (is_default IN (0, 1))
        ) STRICT
    """)
    op.execute("CREATE UNIQUE INDEX uq_export_template_one_default "
               "ON export_template (is_default) WHERE is_default = 1")


def downgrade() -> None:
    op.execute("DROP TABLE export_template")
