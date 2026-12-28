"""The saved ways to name exported pictures and files (#200), like the templates of the table."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import FileNameTemplate
from app.services import file_names
from app.services.template_store import TemplateStore

TAXONWORKS = "For TaxonWorks"           # ready-made too, but no pieces: TaxonWorks says how (`media_export`)
_store = TemplateStore(FileNameTemplate, (*file_names.READY_MADE, TAXONWORKS))
list_templates, get_default, rename, delete, set_default = (
    _store.list_templates, _store.get_default, _store.rename, _store.delete, _store.set_default)


def create(session: Session, name: str, names: file_names.Names) -> FileNameTemplate:
    return _store.create(session, name, file_names.dumps(names))


def update(session: Session, template_id: int, names: file_names.Names) -> None:
    _store.update(session, template_id, file_names.dumps(names))


def load(session: Session, template_id: int) -> file_names.Names:
    return file_names.loads(_store.get(session, template_id).payload)


def usual(session: Session) -> file_names.Names:
    """The default, where nobody is asked: "Save a copy" in Records."""
    default = get_default(session)
    return file_names.loads(default.payload) if default is not None else file_names.USUAL
