"""file_name_template: how exported pictures and files are named, under a name (#200, docs/export.md)

One new STRICT table, built like export_template (0087). Downgrade drops it.

Revision ID: 0090
Revises: 0089
"""
from typing import Union

from alembic import op

revision: str = "0090"
down_revision: Union[str, None] = "0089"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE file_name_template (
            id          INTEGER PRIMARY KEY,
            name        TEXT    NOT NULL,
            payload     TEXT    NOT NULL,
            is_default  INTEGER NOT NULL DEFAULT 0,
            sort_order  INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT    NOT NULL,
            updated_at  TEXT    NOT NULL,
            CONSTRAINT uq_file_name_template_name       UNIQUE (name),
            CONSTRAINT ck_file_name_template_is_default CHECK (is_default IN (0, 1))
        ) STRICT
    """)
    op.execute("CREATE UNIQUE INDEX uq_file_name_template_one_default "
               "ON file_name_template (is_default) WHERE is_default = 1")


def downgrade() -> None:
    op.execute("DROP TABLE file_name_template")
