"""loan — specimens that are away for a while, in both directions (#186).

*out*: specimens lent to a person or a collection. *in*: specimens lent to the user; always from
a defined collection, because digitizing them locks it.

Whether a loan is open, overdue or returned, and where a specimen is now, is computed
(``app/services/loans.py``). Stored is when each specimen came back, and for an incoming loan
when the whole loan went back: most of its specimens may never be in the database.

Triggers, because the rules span two tables:
* a specimen is in one open outgoing loan at most;
* an incoming loan takes specimens of its own collection only (when they are added; a specimen
  given to the user later may change its collection and keeps its past loan);
* a loan never changes its direction.

Local only: nothing here is exported to TaxonWorks.

Revision ID: 0080
Revises: 0079
"""
from typing import Union

from alembic import op

revision: str = "0080"
down_revision: Union[str, None] = "0079"
branch_labels = None
depends_on = None

_STAMPS = "created_at TEXT NOT NULL,\n    updated_at TEXT NOT NULL"
_DAY = "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"

_TABLES = (
    f"""CREATE TABLE loan (
    id INTEGER PRIMARY KEY,
    direction TEXT NOT NULL CONSTRAINT ck_loan_direction CHECK (direction IN ('out', 'in')),
    repository_id INTEGER REFERENCES repository(id) ON DELETE RESTRICT,
    person_id INTEGER REFERENCES person(id) ON DELETE RESTRICT,
    reference_number TEXT,
    purpose TEXT,
    date_start TEXT CONSTRAINT ck_loan_date_start CHECK (date_start IS NULL OR date_start GLOB {_DAY}),
    date_due TEXT CONSTRAINT ck_loan_date_due CHECK (date_due IS NULL OR date_due GLOB {_DAY}),
    date_returned TEXT CONSTRAINT ck_loan_date_returned
        CHECK (date_returned IS NULL OR date_returned GLOB {_DAY}),
    specimen_count INTEGER CONSTRAINT ck_loan_specimen_count
        CHECK (specimen_count IS NULL OR specimen_count > 0),
    description TEXT,
    remarks TEXT,
    {_STAMPS},
    CONSTRAINT ck_loan_has_partner CHECK (repository_id IS NOT NULL OR person_id IS NOT NULL),
    CONSTRAINT ck_loan_in_has_collection CHECK (direction = 'out' OR repository_id IS NOT NULL),
    CONSTRAINT ck_loan_in_only CHECK (direction = 'in'
        OR (date_returned IS NULL AND specimen_count IS NULL AND description IS NULL)),
    CONSTRAINT ck_loan_dates_in_order CHECK (date_start IS NULL OR date_due IS NULL OR date_start <= date_due)
) STRICT""",
    f"""CREATE TABLE loan_specimen (
    id INTEGER PRIMARY KEY,
    loan_id INTEGER NOT NULL REFERENCES loan(id) ON DELETE CASCADE,
    collection_object_id INTEGER NOT NULL REFERENCES collection_object(id) ON DELETE CASCADE,
    date_returned TEXT CONSTRAINT ck_loan_specimen_date_returned
        CHECK (date_returned IS NULL OR date_returned GLOB {_DAY}),
    {_STAMPS},
    CONSTRAINT uq_loan_specimen UNIQUE (loan_id, collection_object_id)
) STRICT""",
    f"""CREATE TABLE loan_document (
    id INTEGER PRIMARY KEY,
    loan_id INTEGER NOT NULL REFERENCES loan(id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE RESTRICT,
    {_STAMPS},
    CONSTRAINT uq_loan_document UNIQUE (loan_id, media_id)
) STRICT""",
)

_ONE_OPEN = """ON loan_specimen
WHEN NEW.date_returned IS NULL
 AND (SELECT direction FROM loan WHERE id = NEW.loan_id) = 'out'
 AND EXISTS (SELECT 1 FROM loan_specimen ls JOIN loan l ON l.id = ls.loan_id
             WHERE ls.collection_object_id = NEW.collection_object_id AND l.direction = 'out'
               AND ls.date_returned IS NULL AND ls.id IS NOT NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'this specimen is still out on another loan');
END"""
_OWN_COLLECTION = """ON loan_specimen
WHEN (SELECT direction FROM loan WHERE id = NEW.loan_id) = 'in'
 AND (SELECT repository_id FROM loan WHERE id = NEW.loan_id)
     <> (SELECT repository_id FROM collection_object WHERE id = NEW.collection_object_id)
BEGIN
    SELECT RAISE(ABORT, 'an incoming loan holds specimens of its own collection only');
END"""


def upgrade() -> None:
    for ddl in _TABLES:
        op.execute(ddl)
    op.execute("CREATE INDEX ix_loan_specimen_co ON loan_specimen (collection_object_id)")
    op.execute(f"CREATE TRIGGER trg_loan_specimen_one_open_ins BEFORE INSERT {_ONE_OPEN}")
    op.execute("CREATE TRIGGER trg_loan_specimen_one_open_upd BEFORE UPDATE OF loan_id, "
               f"collection_object_id, date_returned {_ONE_OPEN}")
    op.execute(f"CREATE TRIGGER trg_loan_specimen_collection_ins BEFORE INSERT {_OWN_COLLECTION}")
    op.execute("CREATE TRIGGER trg_loan_specimen_collection_upd BEFORE UPDATE OF loan_id, "
               f"collection_object_id {_OWN_COLLECTION}")
    op.execute("""CREATE TRIGGER trg_loan_direction BEFORE UPDATE OF direction ON loan
WHEN NEW.direction <> OLD.direction
BEGIN
    SELECT RAISE(ABORT, 'a loan does not change its direction');
END""")


def downgrade() -> None:
    n = op.get_bind().exec_driver_sql("SELECT COUNT(*) FROM loan").scalar()
    if n:
        raise RuntimeError(f"0080 downgrade refused: {n} loan(s) would be lost.")
    for table in ("loan_document", "loan_specimen", "loan"):
        op.execute(f"DROP TABLE {table}")
