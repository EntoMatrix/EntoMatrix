"""An entry is found again whatever its capitals, umlauts included."""
import pytest

from app.models import AnnotationTerm, Repository
from app.models.base import _utcnow
from app.services import annotations, bulk_import, vocabularies
from app.services.biological import create_relationship

VOCABULARIES = {type(v).__name__ + v.model.__name__: v for v in vars(vocabularies).values()
                if hasattr(v, "get_or_create") and not isinstance(v, type)}


@pytest.mark.parametrize("vocab", VOCABULARIES.values(), ids=list(VOCABULARIES))
@pytest.mark.parametrize("name, again", [("Österreich", "österreich"), ("ägäis", "Ägäis"), ("Überlingen", "ÜBERLINGEN"), ("Test", "test")])
def test_an_entry_is_used_again(session, vocab, name, again):
    one = vocab.get_or_create(session, name)
    assert vocab.get_or_create(session, name) is one
    assert vocab.get_or_create(session, again) is one
    assert vocab.get_or_create(session, name + "x") is not one


def test_the_one_written_exactly_so_is_taken(session):
    habitat = vocabularies.habitat_vocab
    one, two = habitat.create(session, name="Öde"), habitat.create(session, name="öde")
    assert (habitat.get_or_create(session, "Öde"), habitat.get_or_create(session, "öde")) == (one, two)


def test_names_that_are_taken(session):
    create_relationship(session, "Überträgt")
    with pytest.raises(ValueError, match="already exists"):
        create_relationship(session, "überträgt")
    now = _utcnow()
    session.add_all([AnnotationTerm(kind="data_attribute", name="Öffnung", allow_specimen=1),
                     Repository(collection_full_name="Österreichische Sammlung", created_at=now, updated_at=now)])
    session.flush()
    assert annotations.name_taken(session, "data_attribute", "öffnung") and not annotations.name_taken(session, "keyword", "Öffnung")
    assert bulk_import._resolve_repo(session, "österreichische Sammlung")[1] is None
