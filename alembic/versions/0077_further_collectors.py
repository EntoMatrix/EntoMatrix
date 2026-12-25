"""collecting_event_collector — the second, third … person of recordedBy.

``collecting_event.recorded_by_id`` stays and is the FIRST collector; this table holds the
others, in order. Additive on purpose: no rebuild of collecting_event, and one collector (by
far the usual case) is stored exactly as before.

Triggers, because the rules span two tables:
* a further collector needs a first one, and is never the same person as the first;
* the first cannot be removed, or become one of the others, while others exist.
So "who collected this" has one spelling per event, which the 100%-identical event match needs.

Revision ID: 0077
Revises: 0076
"""
from typing import Union

from alembic import op

revision: str = "0077"
down_revision: Union[str, None] = "0076"
branch_labels = None
depends_on = None

_FURTHER_BODY = """
WHEN (SELECT recorded_by_id FROM collecting_event WHERE id = NEW.collecting_event_id) IS NULL
  OR (SELECT recorded_by_id FROM collecting_event WHERE id = NEW.collecting_event_id) = NEW.person_id
BEGIN
    SELECT RAISE(ABORT, 'a further collector needs a first one, and must be somebody else');
END"""


def upgrade() -> None:
    op.execute("""CREATE TABLE collecting_event_collector (
    id INTEGER PRIMARY KEY,
    collecting_event_id INTEGER NOT NULL REFERENCES collecting_event(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL CONSTRAINT ck_cec_position CHECK (position >= 2),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT uq_cec_person UNIQUE (collecting_event_id, person_id),
    CONSTRAINT uq_cec_position UNIQUE (collecting_event_id, position)
) STRICT""")
    op.execute("CREATE INDEX ix_cec_person_id ON collecting_event_collector (person_id)")
    op.execute("CREATE TRIGGER trg_cec_first_collector_ins "
               "BEFORE INSERT ON collecting_event_collector" + _FURTHER_BODY)
    op.execute("CREATE TRIGGER trg_cec_first_collector_upd "
               "BEFORE UPDATE OF collecting_event_id, person_id ON collecting_event_collector"
               + _FURTHER_BODY)
    op.execute("""CREATE TRIGGER trg_ce_first_collector
BEFORE UPDATE OF recorded_by_id ON collecting_event
WHEN EXISTS (SELECT 1 FROM collecting_event_collector
             WHERE collecting_event_id = NEW.id
               AND (NEW.recorded_by_id IS NULL OR person_id = NEW.recorded_by_id))
BEGIN
    SELECT RAISE(ABORT, 'the first collector cannot be empty, or one of the further collectors');
END""")


def downgrade() -> None:
    bind = op.get_bind()
    n = bind.exec_driver_sql("SELECT COUNT(*) FROM collecting_event_collector").scalar()
    if n:
        raise RuntimeError(
            f"0077 downgrade refused: {n} further collector(s) would be lost. The old schema "
            "holds one collector per event.")
    op.execute("DROP TRIGGER trg_ce_first_collector")
    op.execute("DROP TABLE collecting_event_collector")
