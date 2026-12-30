"""The scans of a permit, project or loan can be named (user, 2026-12-30)

The name belongs to the link, not to the media asset: the same scan may be called differently in another place.

Revision ID: 0095
Revises: 0094
"""
from typing import Union

from alembic import op

revision: str = "0095"
down_revision: Union[str, None] = "0094"
branch_labels = None
depends_on = None

_TABLES = ("loan_document", "permit_document")


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN title TEXT")


def downgrade() -> None:
    for table in _TABLES:
        n = op.get_bind().exec_driver_sql(f"SELECT COUNT(*) FROM {table} WHERE title IS NOT NULL").scalar()
        if n:
            raise RuntimeError(f"0095 downgrade refused: {n} name(s) of documents would be lost.")
        op.execute(f"ALTER TABLE {table} DROP COLUMN title")
