"""An incoming loan has any number of content lines; its total is their sum (user, 2026-12-30)

``loan.specimen_count`` and ``loan.description`` become the first line of ``loan_content``; a description without a
number is appended to the remarks, since no number is made up for it.

Both columns sit in a CHECK of the table, so ``loan`` is rebuilt. Foreign keys are on while migrating, and dropping
``loan`` would take its specimens and documents with it: the three tables are set aside, created anew as in 0080, and
filled again. Triggers come last, because a specimen given to the user later would be refused by the one on insert.

Revision ID: 0094
Revises: 0093
"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Union

from alembic import op

revision: str = "0094"
down_revision: Union[str, None] = "0093"
branch_labels = None
depends_on = None

_TABLES = ("loan", "loan_specimen", "loan_document")
_GONE = ("specimen_count", "description")

_CONTENT = """CREATE TABLE loan_content (
    id INTEGER PRIMARY KEY,
    loan_id INTEGER NOT NULL REFERENCES loan(id) ON DELETE CASCADE,
    specimen_count INTEGER NOT NULL CONSTRAINT ck_loan_content_count CHECK (specimen_count > 0),
    description TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT"""


def upgrade() -> None:
    bind = op.get_bind()
    # sqlite3 begins no transaction before DDL: without this, a stop on the way would leave the loans set aside.
    if not bind.connection.dbapi_connection.in_transaction:
        op.execute("BEGIN")
    # What the tables have besides their columns (indexes, triggers), as it is now.
    extras = [sql for (sql,) in bind.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') AND sql IS NOT NULL "
        "AND tbl_name IN ('loan', 'loan_specimen', 'loan_document') ORDER BY type")]
    creates = dict(bind.exec_driver_sql(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name IN ('loan', 'loan_specimen', 'loan_document')"
    ).fetchall())
    columns = {t: [r[1] for r in bind.exec_driver_sql(f"PRAGMA table_info({t})")] for t in _TABLES}
    for table in _TABLES:
        op.execute(f"CREATE TABLE _old_{table} AS SELECT * FROM {table}")
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE {table}")

    creates["loan"] = _without(creates["loan"])
    columns["loan"] = [c for c in columns["loan"] if c not in _GONE]
    for table in _TABLES:
        op.execute(creates[table])
        names = ", ".join(columns[table])
        op.execute(f"INSERT INTO {table} ({names}) SELECT {names} FROM _old_{table}")
    op.execute(_CONTENT)
    op.execute("CREATE INDEX ix_loan_content_loan ON loan_content (loan_id)")
    op.execute("INSERT INTO loan_content (loan_id, specimen_count, description, created_at, updated_at) "
               "SELECT id, specimen_count, description, created_at, updated_at FROM _old_loan "
               "WHERE specimen_count IS NOT NULL")
    op.execute("UPDATE loan SET remarks = COALESCE(remarks || char(10), '') || "
               "(SELECT description FROM _old_loan o WHERE o.id = loan.id) "
               "WHERE id IN (SELECT id FROM _old_loan WHERE specimen_count IS NULL AND description IS NOT NULL)")
    for table in _TABLES:
        op.execute(f"DROP TABLE _old_{table}")
    for sql in extras:
        op.execute(sql)


def _without(create: str) -> str:
    """The CREATE of ``loan`` without the two columns; refused if it does not read as expected."""
    for old, new in (
            ("    specimen_count INTEGER CONSTRAINT ck_loan_specimen_count\n"
             "        CHECK (specimen_count IS NULL OR specimen_count > 0),\n", ""),
            ("    description TEXT,\n", ""),
            ("(date_returned IS NULL AND specimen_count IS NULL AND description IS NULL)", "date_returned IS NULL")):
        if create.count(old) != 1:
            raise RuntimeError(f"0094: the table loan is not as 0080 made it ({old.strip()!r} not found once).")
        create = create.replace(old, new)
    return create


def downgrade() -> None:
    n = op.get_bind().exec_driver_sql("SELECT COUNT(*) FROM loan").scalar()
    if n:
        raise RuntimeError(f"0094 downgrade refused: {n} loan(s) and their contents would be lost.")
    for table in ("loan_content", "loan_document", "loan_specimen", "loan"):
        op.execute(f"DROP TABLE {table}")
    spec = spec_from_file_location("_loan_0080", Path(__file__).with_name("0080_loan.py"))
    first = module_from_spec(spec)
    spec.loader.exec_module(first)
    first.upgrade()
