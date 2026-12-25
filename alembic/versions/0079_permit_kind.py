"""permit.kind — a permit or a project, no longer told apart only by a free text.

A native ADD COLUMN, so the table keeps STRICT, its CHECKs and its foreign keys. Entries made
before stay NULL: which of them are projects only the user knows, and the app asks. From here
on every new entry has a kind and none loses it (two triggers; an ADD COLUMN cannot be NOT NULL
without a default, and a default would be a guess).

Revision ID: 0079
Revises: 0078
"""
from typing import Union

from alembic import op

revision: str = "0079"
down_revision: Union[str, None] = "0078"
branch_labels = None
depends_on = None

_BODY = """ON permit WHEN NEW.kind IS NULL
BEGIN
    SELECT RAISE(ABORT, 'permit.kind must be permit or project');
END"""


def upgrade() -> None:
    op.execute("""ALTER TABLE permit ADD COLUMN kind TEXT
        CONSTRAINT ck_permit_kind CHECK (kind IN ('permit', 'project'))
        CONSTRAINT ck_permit_project_has_no_office CHECK (kind <> 'project'
            OR (type IS NULL AND reference_number IS NULL AND issued_by IS NULL))""")
    op.execute(f"CREATE TRIGGER trg_permit_kind_ins BEFORE INSERT {_BODY}")
    op.execute(f"CREATE TRIGGER trg_permit_kind_upd BEFORE UPDATE OF kind {_BODY}")


def downgrade() -> None:
    n = op.get_bind().exec_driver_sql("SELECT COUNT(*) FROM permit WHERE kind IS NOT NULL").scalar()
    if n:
        raise RuntimeError(f"0079 downgrade refused: whether {n} entries are a permit or a "
                           "project would be lost.")
    op.execute("DROP TRIGGER trg_permit_kind_ins")
    op.execute("DROP TRIGGER trg_permit_kind_upd")
    op.execute("ALTER TABLE permit DROP COLUMN kind")
