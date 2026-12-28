"""Catalog numbers belong to a namespace, not to a collection (user, 2026-12-28, docs/data_model.md "Catalog numbers")

``namespace``: a series of numbers. Every collection has one (``repository.namespace_id``), made by a trigger when the
collection is. ``catalog_number``: every number ever given, once per namespace, with the object that has it; the row
stays when the object is deleted, so a number is never given twice. ``collection_object."dwc:catalogNumber"`` stays the
number the object goes by, and triggers enter it here: nothing can write a number past the list.

Also from now on: a number cannot be taken away or exchanged within a namespace, and a collection object needs a
collecting event.

Existing numbers: `_enter_existing`. Nothing is rebuilt.

Revision ID: 0091
Revises: 0090
"""
from typing import Union

from alembic import op

revision: str = "0091"
down_revision: Union[str, None] = "0090"
branch_labels = None
depends_on = None

_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
# The code of the collection, else its name; its name with an addition if another collection's namespace is called so.
_NAME = """CASE WHEN EXISTS (SELECT 1 FROM repository o JOIN namespace n ON n.id = o.namespace_id
                             WHERE n.name = COALESCE(NEW."dwc:collectionCode", NEW.collection_full_name))
                THEN NEW.collection_full_name || ' (numbers)'
                ELSE COALESCE(NEW."dwc:collectionCode", NEW.collection_full_name) END"""
_MINE = "(SELECT r.namespace_id FROM repository r WHERE r.id = NEW.repository_id)"
_NOTED = """EXISTS (SELECT 1 FROM catalog_number c WHERE c.collection_object_id = NEW.id
                    AND c."dwc:catalogNumber" = NEW."dwc:catalogNumber")"""
_ENTER = f"""INSERT INTO catalog_number
                (namespace_id, "dwc:catalogNumber", collection_object_id, repository_id, created_at, updated_at)
            VALUES ({_MINE}, NEW."dwc:catalogNumber", NEW.id, NEW.repository_id, {_NOW}, {_NOW});"""
_TRIGGERS = {
    "trg_repository_namespace": f"""
        AFTER INSERT ON repository WHEN NEW.namespace_id IS NULL
        BEGIN
            INSERT OR IGNORE INTO namespace (name, created_at, updated_at) VALUES ({_NAME}, {_NOW}, {_NOW});
            UPDATE repository SET namespace_id = (SELECT id FROM namespace WHERE name = {_NAME}) WHERE id = NEW.id;
        END""",
    "trg_repository_needs_namespace": """
        BEFORE UPDATE OF namespace_id ON repository WHEN NEW.namespace_id IS NULL AND OLD.namespace_id IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'a collection needs a namespace for its catalog numbers');
        END""",
    "trg_co_number_noted_ins": f"""
        AFTER INSERT ON collection_object WHEN NEW."dwc:catalogNumber" IS NOT NULL
        BEGIN
            {_ENTER}
        END""",
    "trg_co_number_noted_upd": f"""
        AFTER UPDATE OF "dwc:catalogNumber" ON collection_object
        WHEN NEW."dwc:catalogNumber" IS NOT NULL AND NOT {_NOTED}
        BEGIN
            {_ENTER}
        END""",
    "trg_co_number_stays": f"""
        BEFORE UPDATE OF "dwc:catalogNumber" ON collection_object
        WHEN OLD."dwc:catalogNumber" IS NOT NULL AND (NEW."dwc:catalogNumber" IS NULL OR (NOT {_NOTED}
             AND EXISTS (SELECT 1 FROM catalog_number c
                         WHERE c.collection_object_id = NEW.id AND c.namespace_id = {_MINE})))
        BEGIN
            SELECT RAISE(ABORT, 'a catalogNumber cannot be removed or exchanged');
        END""",
    "trg_catalog_number_stays": """
        BEFORE DELETE ON catalog_number WHEN OLD.repository_id IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'a catalogNumber that was given stays used');
        END""",
    "trg_co_needs_event_ins": """
        BEFORE INSERT ON collection_object WHEN NEW.collecting_event_id IS NULL
        BEGIN
            SELECT RAISE(ABORT, 'a collection object needs a collecting event');
        END""",
    "trg_co_needs_event_upd": """
        BEFORE UPDATE OF collecting_event_id ON collection_object
        WHEN NEW.collecting_event_id IS NULL AND OLD.collecting_event_id IS NOT NULL
        BEGIN
            SELECT RAISE(ABORT, 'a collection object needs a collecting event');
        END""",
}


def _enter_existing(connection) -> None:
    """Whose number is it? That of the collection it is in. Only one that looks as the app
    itself gives them for the own collection (code, "-", digits; or an identifier in `label_code`) is the own one's, and was
    given away. A code at the beginning alone proves nothing: "ZSM-Lep-0001" may be a number of "ZSM Lepidoptera", and would be
    exported as one from elsewhere (review of 0.2.1)."""
    repos = connection.exec_driver_sql(
        'SELECT id, namespace_id, "dwc:collectionCode", catalog_number_prefix, is_default FROM repository ORDER BY id').fetchall()
    given_out = {code for (code,) in connection.exec_driver_sql("SELECT code FROM label_code")}
    namespace = {r[0]: r[1] for r in repos}
    objects = connection.exec_driver_sql(
        'SELECT id, repository_id, "dwc:catalogNumber" FROM collection_object '
        'WHERE "dwc:catalogNumber" IS NOT NULL ORDER BY id').fetchall()
    home, elsewhere = {}, []
    for co_id, repo_id, number in objects:
        coded = sorted((r for r in repos if r[2] and r[4] and number.startswith(f"{r[2]}-")
                        and (number in given_out or number[len(r[2]) + 1:].isdigit())), key=lambda r: (-len(r[2]), r[0]))
        prefix = next(r[3] for r in repos if r[0] == repo_id)
        if not coded or (prefix and number.startswith(prefix)) or repo_id in [r[0] for r in coded]:
            home[co_id] = repo_id
        else:
            elsewhere.append((co_id, repo_id, number, coded[0][0]))
    used = {(home[co_id], number) for co_id, _, number in objects if co_id in home}
    for co_id, repo_id, number, giver in elsewhere:
        home[co_id] = repo_id if (giver, number) in used else giver
        used.add((home[co_id], number))
    for co_id, _, number in objects:
        connection.exec_driver_sql(
            'INSERT INTO catalog_number (namespace_id, "dwc:catalogNumber", collection_object_id, repository_id, '
            f"created_at, updated_at) VALUES (?, ?, ?, ?, {_NOW}, {_NOW})",
            (namespace[home[co_id]], number, co_id, home[co_id]))


def upgrade() -> None:
    op.execute("""
        CREATE TABLE namespace (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CONSTRAINT uq_namespace_name UNIQUE (name),
            CONSTRAINT ck_namespace_name_not_blank CHECK (length(trim(name)) > 0)
        ) STRICT
    """)
    op.execute("""
        CREATE TABLE catalog_number (
            id                   INTEGER PRIMARY KEY,
            namespace_id         INTEGER NOT NULL REFERENCES namespace(id) ON DELETE RESTRICT,
            "dwc:catalogNumber"  TEXT    NOT NULL,
            collection_object_id INTEGER REFERENCES collection_object(id) ON DELETE SET NULL,
            repository_id        INTEGER REFERENCES repository(id) ON DELETE RESTRICT,
            created_at           TEXT    NOT NULL,
            updated_at           TEXT    NOT NULL,
            CONSTRAINT uq_catalog_number UNIQUE (namespace_id, "dwc:catalogNumber"),
            CONSTRAINT ck_catalog_number_not_blank CHECK (length(trim("dwc:catalogNumber")) > 0)
        ) STRICT
    """)
    op.execute("CREATE INDEX ix_catalog_number_collection_object_id ON catalog_number (collection_object_id)")
    op.execute('CREATE INDEX ix_catalog_number_number ON catalog_number ("dwc:catalogNumber")')
    op.execute("ALTER TABLE repository ADD COLUMN namespace_id INTEGER REFERENCES namespace(id) ON DELETE RESTRICT")

    # The collections there are, as the trigger does it for a new one. Those with a code first: it is theirs.
    connection = op.get_bind()
    taken: set[str] = set()
    for repo_id, code, full_name in connection.exec_driver_sql(
            'SELECT id, "dwc:collectionCode", collection_full_name FROM repository '
            'ORDER BY "dwc:collectionCode" IS NULL, id').fetchall():
        name = code or full_name
        name = f"{full_name} (numbers)" if name in taken else name
        taken.add(name)
        connection.exec_driver_sql(f"INSERT INTO namespace (name, created_at, updated_at) VALUES (?, {_NOW}, {_NOW})", (name,))
        connection.exec_driver_sql("UPDATE repository SET namespace_id = (SELECT id FROM namespace WHERE name = ?) "
                                   "WHERE id = ?", (name, repo_id))
    _enter_existing(connection)
    for name, body in _TRIGGERS.items():
        op.execute(f"CREATE TRIGGER {name} {body}")


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TABLE catalog_number")
    op.execute("ALTER TABLE repository DROP COLUMN namespace_id")
    op.execute("DROP TABLE namespace")
