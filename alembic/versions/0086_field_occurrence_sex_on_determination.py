"""field_occurrence."dwc:sex" moves to its identification, where a specimen's is since 0025 (#193).

One home for the same fact: the identification list, its renderers and Explore read the sex of an
identification, whoever its subject is. Refuses to run if a sex would be lost: an observation with
one but without a current identification, or with a different one there.

Native DROP COLUMN: STRICT, CHECKs and foreign keys of the table stay; nothing refers to the column.

Revision ID: 0086
Revises: 0085
"""
from typing import Union

from alembic import op
from sqlalchemy import text

revision: str = "0086"
down_revision: Union[str, None] = "0085"
branch_labels = None
depends_on = None


def upgrade() -> None:
    lost = op.get_bind().execute(text("""
        SELECT fo.id FROM field_occurrence fo
        LEFT JOIN taxon_determination td ON td.field_occurrence_id = fo.id AND td.is_current = 1
        WHERE fo."dwc:sex" IS NOT NULL AND (td.id IS NULL OR td."dwc:sex" <> fo."dwc:sex")""")).scalars().all()
    if lost:
        raise RuntimeError(f"The sex of these observations has no place in their identification: {lost}")
    op.execute("""
        UPDATE taxon_determination SET "dwc:sex" = (
            SELECT fo."dwc:sex" FROM field_occurrence fo WHERE fo.id = taxon_determination.field_occurrence_id)
        WHERE is_current = 1 AND field_occurrence_id IN (
            SELECT id FROM field_occurrence WHERE "dwc:sex" IS NOT NULL)""")
    op.execute('ALTER TABLE field_occurrence DROP COLUMN "dwc:sex"')


def downgrade() -> None:
    op.execute('ALTER TABLE field_occurrence ADD COLUMN "dwc:sex" TEXT')
    op.execute("""
        UPDATE field_occurrence SET "dwc:sex" = (
            SELECT td."dwc:sex" FROM taxon_determination td
            WHERE td.field_occurrence_id = field_occurrence.id AND td.is_current = 1)""")
