"""printed_label — which label was printed when, with the exact text it carried.

One row per printed label of a specimen, an identifier code or an event. Loose identification
labels belong to no record and are only in the archived PDF. ``auto_text`` and ``fields`` are the
label as the record gave it, before edits in the queue: they tell whether the record has changed
since. A new table; no existing one is touched. Never exported.

Revision ID: 0085
Revises: 0084
"""
from typing import Union

from alembic import op

revision: str = "0085"
down_revision: Union[str, None] = "0084"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE printed_label (
    id INTEGER PRIMARY KEY,
    label_type TEXT NOT NULL,
    collection_object_id INTEGER REFERENCES collection_object(id) ON DELETE CASCADE,
    label_code_id INTEGER REFERENCES label_code(id) ON DELETE CASCADE,
    collecting_event_id INTEGER REFERENCES collecting_event(id) ON DELETE CASCADE,
    printed_at TEXT NOT NULL,
    pdf_name TEXT,
    html TEXT NOT NULL,
    edited INTEGER NOT NULL DEFAULT 0,
    auto_text TEXT,
    fields TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT ck_printed_label_label_type CHECK (label_type IN ('data', 'determination', 'identifier')),
    CONSTRAINT ck_printed_label_edited CHECK (edited IN (0, 1)),
    CONSTRAINT ck_printed_label_exclusive_arc CHECK (
        (label_type = 'identifier' AND label_code_id IS NOT NULL
             AND collection_object_id IS NULL AND collecting_event_id IS NULL)
        OR (label_type = 'determination' AND collection_object_id IS NOT NULL
             AND label_code_id IS NULL AND collecting_event_id IS NULL)
        OR (label_type = 'data' AND label_code_id IS NULL
             AND (collection_object_id IS NULL) <> (collecting_event_id IS NULL)))
) STRICT""")
    for column in ("collection_object_id", "label_code_id", "collecting_event_id"):
        op.execute(f"CREATE INDEX ix_printed_label_{column} ON printed_label({column})")


def downgrade() -> None:
    op.execute("DROP TABLE printed_label")
