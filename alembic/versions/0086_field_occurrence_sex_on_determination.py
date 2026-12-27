"""field_occurrence."dwc:sex" moves to its identification, where a specimen's is since 0025 (#193).

One home for the same fact: the identification list, its renderers and Explore read the sex of an
identification, whoever its subject is. Refuses to run if a sex would be lost: an observation with
one but without a current identification, or with a different one there.

Hosts whose association was removed go too. Until now an observation could only be the host of a
specimen, and removing the association left it behind, unseen; from here on it would be shown as
something the user recorded. One is kept if it carries anything of its own:
a link, a picture, a remark, a count, a life stage, a sex, the confidential mark, a second identification,
or an identification that says more than a name by the collector, which every host was given.

Native DROP COLUMN: STRICT, CHECKs and foreign keys of the table stay; nothing refers to the column.

Revision ID: 0086
Revises: 0085
"""
import logging
from typing import Union

from alembic import op
from sqlalchemy import text

revision: str = "0086"
down_revision: Union[str, None] = "0085"
branch_labels = None
depends_on = None


_CARRIES = ("external_identifier", "media_attachment")


def upgrade() -> None:
    unseen = ("SELECT id FROM field_occurrence fo WHERE NOT EXISTS (SELECT 1 FROM biological_association b "
              "WHERE b.object_field_occurrence_id = fo.id)"
              + "".join(f" AND NOT EXISTS (SELECT 1 FROM {t} x WHERE x.field_occurrence_id = fo.id)" for t in _CARRIES))
    unseen += ''' AND coalesce("dwc:occurrenceRemarks", '') = '' AND coalesce("dwc:lifeStage", '') = ''
        AND coalesce("dwc:sex", '') = '' AND "dwc:individualCount" = 1 AND confidential = 0
        AND (SELECT count(*) FROM taxon_determination d WHERE d.field_occurrence_id = fo.id) < 2
        AND NOT EXISTS (SELECT 1 FROM taxon_determination d JOIN collecting_event e ON e.id = fo.collecting_event_id
            WHERE d.field_occurrence_id = fo.id AND (
                coalesce(d."dwc:dateIdentified", '') || coalesce(d."dwc:identificationQualifier", '')
                || coalesce(d."dwc:typeStatus", '') || coalesce(d."dwc:identificationRemarks", '')
                || coalesce(d."dwc:sex", '') <> ''
                OR (d.identified_by_id IS NOT NULL AND d.identified_by_id IS NOT e.recorded_by_id)))'''
    ids = op.get_bind().execute(text(unseen)).scalars().all()
    if ids:
        among = ",".join(map(str, ids))
        op.execute(f"DELETE FROM taxon_determination WHERE field_occurrence_id IN ({among})")
        op.execute(f"DELETE FROM field_occurrence WHERE id IN ({among})")
        logging.getLogger("alembic").info("Removed the hosts %s, whose association was removed before", ids)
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
