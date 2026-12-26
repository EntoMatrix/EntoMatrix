"""permit.area_source — whose boundary an area is, of which year, under which licence (#188).

An area can now come from OpenStreetMap or geoBoundaries, whose licences ask for their name,
or be drawn. NULL for a file or pasted text: ``area_name`` says enough there.

Native ADD COLUMN: STRICT, CHECKs and triggers of the table stay.

Revision ID: 0084
Revises: 0083
"""
from typing import Union

from alembic import op

revision: str = "0084"
down_revision: Union[str, None] = "0083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE permit ADD COLUMN area_source TEXT "
               "CONSTRAINT ck_permit_area_source_needs_area "
               "CHECK (area_source IS NULL OR area_wkt IS NOT NULL)")


def downgrade() -> None:
    op.execute("ALTER TABLE permit DROP COLUMN area_source")
