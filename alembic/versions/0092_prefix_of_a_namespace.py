"""The prefix belongs to the namespace, and a new number always begins with it (user, 2026-12-28)

``repository.catalog_number_prefix`` becomes ``namespace.catalog_number_prefix``, as in TaxonWorks, so that a number
entered by hand for another collection has it as well. Collections that share a namespace and have different prefixes:
none is taken over, nothing is guessed. A trigger refuses a new number without the prefix of its namespace; the numbers
there are already stay as they are. The own collection takes its numbers from its code and is left out.

Columns are added and dropped natively, nothing is rebuilt.

Revision ID: 0092
Revises: 0091
"""
from typing import Union

from alembic import op

revision: str = "0092"
down_revision: Union[str, None] = "0091"
branch_labels = None
depends_on = None

_NUMBER = 'NEW."dwc:catalogNumber"'
_TRIGGER = f"""
    CREATE TRIGGER trg_catalog_number_prefix BEFORE INSERT ON catalog_number
    WHEN EXISTS (SELECT 1 FROM namespace n WHERE n.id = NEW.namespace_id AND n.catalog_number_prefix IS NOT NULL
                 AND (substr({_NUMBER}, 1, length(n.catalog_number_prefix)) <> n.catalog_number_prefix
                      OR length(trim({_NUMBER})) <= length(trim(n.catalog_number_prefix))))
         AND NOT EXISTS (SELECT 1 FROM repository r WHERE r.namespace_id = NEW.namespace_id AND r.is_default = 1)
    BEGIN
        SELECT RAISE(ABORT, 'a new catalogNumber begins with the prefix of its namespace');
    END"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE namespace ADD COLUMN catalog_number_prefix TEXT "
        "CONSTRAINT ck_namespace_catalog_number_prefix_not_blank CHECK ("
        "catalog_number_prefix IS NULL OR length(trim(catalog_number_prefix)) > 0)")
    op.execute(
        "UPDATE namespace SET catalog_number_prefix = "
        "(SELECT min(r.catalog_number_prefix) FROM repository r WHERE r.namespace_id = namespace.id) "
        "WHERE (SELECT count(DISTINCT COALESCE(r.catalog_number_prefix, '')) FROM repository r "
        "WHERE r.namespace_id = namespace.id) = 1")
    op.execute("ALTER TABLE repository DROP COLUMN catalog_number_prefix")
    op.execute(_TRIGGER)


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_catalog_number_prefix")
    op.execute(
        "ALTER TABLE repository ADD COLUMN catalog_number_prefix TEXT "
        "CONSTRAINT ck_repository_catalog_number_prefix_not_blank CHECK ("
        "catalog_number_prefix IS NULL OR length(trim(catalog_number_prefix)) > 0)")
    op.execute("UPDATE repository SET catalog_number_prefix = "
               "(SELECT n.catalog_number_prefix FROM namespace n WHERE n.id = repository.namespace_id)")
    op.execute("ALTER TABLE namespace DROP COLUMN catalog_number_prefix")
