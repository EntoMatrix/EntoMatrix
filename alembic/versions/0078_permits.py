"""permit — named sets of specimens: permits (collecting, export, Nagoya …) and projects.

Stored are the conditions and the user's own decisions (*added*, *excluded*). What a permit
covers automatically is always computed (``app/services/permits.py``), never stored.

Local only: nothing here is exported to TaxonWorks, whose "project" is the whole workspace.

Revision ID: 0078
Revises: 0077
"""
from typing import Union

from alembic import op

revision: str = "0078"
down_revision: Union[str, None] = "0077"
branch_labels = None
depends_on = None

_STAMPS = "created_at TEXT NOT NULL,\n    updated_at TEXT NOT NULL"
_DAY = "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"

_TABLES = (
    f"""CREATE TABLE permit (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL CONSTRAINT ck_permit_title_not_blank CHECK (length(trim(title)) > 0),
    type TEXT,
    reference_number TEXT,
    issued_by TEXT,
    mode TEXT NOT NULL CONSTRAINT ck_permit_mode CHECK (mode IN ('auto', 'manual')),
    date_from TEXT CONSTRAINT ck_permit_date_from CHECK (date_from IS NULL OR date_from GLOB {_DAY}),
    date_to TEXT CONSTRAINT ck_permit_date_to CHECK (date_to IS NULL OR date_to GLOB {_DAY}),
    area_wkt TEXT,
    area_name TEXT,
    remarks TEXT,
    {_STAMPS},
    CONSTRAINT ck_permit_dates_in_order CHECK (date_from IS NULL OR date_to IS NULL OR date_from <= date_to),
    CONSTRAINT ck_permit_area_has_name CHECK ((area_wkt IS NULL) = (area_name IS NULL))
) STRICT""",
    f"""CREATE TABLE permit_person (
    id INTEGER PRIMARY KEY,
    permit_id INTEGER NOT NULL REFERENCES permit(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE RESTRICT,
    {_STAMPS},
    CONSTRAINT uq_permit_person UNIQUE (permit_id, person_id)
) STRICT""",
    # A row with a taxon narrows the permit to it; a number limits it. A number without a taxon
    # limits the whole permit. No UNIQUE on the taxon: merging two names may make two rows equal.
    f"""CREATE TABLE permit_taxon (
    id INTEGER PRIMARY KEY,
    permit_id INTEGER NOT NULL REFERENCES permit(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CONSTRAINT ck_permit_taxon_kind CHECK (kind IN ('include', 'except')),
    taxon_id INTEGER REFERENCES taxon(id) ON DELETE RESTRICT,
    maximum INTEGER CONSTRAINT ck_permit_taxon_maximum CHECK (maximum IS NULL OR maximum > 0),
    {_STAMPS},
    CONSTRAINT ck_permit_taxon_not_empty CHECK (taxon_id IS NOT NULL OR maximum IS NOT NULL),
    CONSTRAINT ck_permit_taxon_except CHECK (kind = 'include' OR (taxon_id IS NOT NULL AND maximum IS NULL))
) STRICT""",
    f"""CREATE TABLE permit_specimen (
    id INTEGER PRIMARY KEY,
    permit_id INTEGER NOT NULL REFERENCES permit(id) ON DELETE CASCADE,
    collection_object_id INTEGER NOT NULL REFERENCES collection_object(id) ON DELETE CASCADE,
    decision TEXT NOT NULL CONSTRAINT ck_permit_specimen_decision CHECK (decision IN ('added', 'excluded')),
    {_STAMPS},
    CONSTRAINT uq_permit_specimen UNIQUE (permit_id, collection_object_id)
) STRICT""",
    # Not a further arc of media_attachment: that would rebuild a table in heavy use, and a
    # permit's scan has none of its per-record fields (caption, primary image).
    f"""CREATE TABLE permit_document (
    id INTEGER PRIMARY KEY,
    permit_id INTEGER NOT NULL REFERENCES permit(id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE RESTRICT,
    {_STAMPS},
    CONSTRAINT uq_permit_document UNIQUE (permit_id, media_id)
) STRICT""",
)


def upgrade() -> None:
    for ddl in _TABLES:
        op.execute(ddl)
    op.execute("CREATE INDEX ix_permit_specimen_co ON permit_specimen (collection_object_id)")


def downgrade() -> None:
    n = op.get_bind().exec_driver_sql("SELECT COUNT(*) FROM permit").scalar()
    if n:
        raise RuntimeError(f"0078 downgrade refused: {n} permit(s) or project(s) would be lost.")
    for table in ("permit_document", "permit_specimen", "permit_taxon", "permit_person", "permit"):
        op.execute(f"DROP TABLE {table}")
