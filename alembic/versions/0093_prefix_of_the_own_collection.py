"""The own collection's numbers begin with the prefix of its namespace, like those of any other (user, 2026-12-28)

Until now they were built from its code, and the trigger left them out. The prefix is written down once, as code + "-",
so new numbers go on as before; from then on a changed code does not change them. If other collections share the
namespace, they take it over: the identifiers that are reserved, and perhaps printed, begin with it.

Triggers: the own collection always has a prefix. A number without it is refused, except an identifier that was reserved
before the prefix changed. Nothing is rebuilt; the numbers that are there stay as they are.

Revision ID: 0093
Revises: 0092
"""
from typing import Union

from alembic import op

revision: str = "0093"
down_revision: Union[str, None] = "0092"
branch_labels = None
depends_on = None

_NUMBER = 'NEW."dwc:catalogNumber"'
_LACKS = f"""EXISTS (SELECT 1 FROM namespace n WHERE n.id = NEW.namespace_id AND n.catalog_number_prefix IS NOT NULL
                 AND (substr({_NUMBER}, 1, length(n.catalog_number_prefix)) <> n.catalog_number_prefix
                      OR length(trim({_NUMBER})) <= length(trim(n.catalog_number_prefix))))"""
_OWN = "EXISTS (SELECT 1 FROM repository r WHERE r.namespace_id = NEW.namespace_id AND r.is_default = 1)"
_REFUSE = """
    BEGIN
        SELECT RAISE(ABORT, 'a new catalogNumber begins with the prefix of its namespace');
    END"""
_NUMBER_PREFIX = f"""
    CREATE TRIGGER trg_catalog_number_prefix BEFORE INSERT ON catalog_number
    WHEN {_LACKS}
         AND NOT ({_OWN} AND EXISTS (SELECT 1 FROM label_code l WHERE l.code = {_NUMBER})){_REFUSE}"""
_NUMBER_PREFIX_0092 = f"""
    CREATE TRIGGER trg_catalog_number_prefix BEFORE INSERT ON catalog_number
    WHEN {_LACKS}
         AND NOT {_OWN}{_REFUSE}"""
_GIVE = """
    WHEN NEW.is_default = 1 AND NEW.namespace_id IS NOT NULL
    BEGIN
        UPDATE namespace SET catalog_number_prefix = NEW."dwc:collectionCode" || '-'
        WHERE id = NEW.namespace_id AND catalog_number_prefix IS NULL;
    END"""
_TRIGGERS = {
    "trg_own_collection_prefix_ins": f"AFTER INSERT ON repository{_GIVE}",
    "trg_own_collection_prefix_upd": f"AFTER UPDATE OF is_default, namespace_id ON repository{_GIVE}",
    "trg_own_collection_keeps_prefix": """BEFORE UPDATE OF catalog_number_prefix ON namespace
    WHEN NEW.catalog_number_prefix IS NULL
         AND EXISTS (SELECT 1 FROM repository r WHERE r.namespace_id = NEW.id AND r.is_default = 1)
    BEGIN
        SELECT RAISE(ABORT, 'the own collection needs a prefix for its catalog numbers');
    END""",
}


def upgrade() -> None:
    op.execute(
        "UPDATE namespace SET catalog_number_prefix = "
        "(SELECT r.\"dwc:collectionCode\" || '-' FROM repository r WHERE r.namespace_id = namespace.id AND r.is_default = 1) "
        "WHERE id IN (SELECT namespace_id FROM repository WHERE is_default = 1)")
    op.execute("DROP TRIGGER trg_catalog_number_prefix")
    op.execute(_NUMBER_PREFIX)
    for name, body in _TRIGGERS.items():
        op.execute(f"CREATE TRIGGER {name} {body}")


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TRIGGER trg_catalog_number_prefix")
    op.execute(_NUMBER_PREFIX_0092)
    op.execute("UPDATE namespace SET catalog_number_prefix = NULL "
               "WHERE id IN (SELECT namespace_id FROM repository WHERE is_default = 1)")
