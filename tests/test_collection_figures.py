"""The figures at the top of the Overview page."""
from app.models import CollectingEvent, CollectionObject, Taxon, TaxonDetermination
from app.services.collection_figures import collection_figures, percent
from app.services.field_occurrence import create_field_occurrence
from tests.helpers import ensure_repo, take_event_away

NOW = "2026-01-01T00:00:00"


def test_percent_says_all_and_none_only_when_true():
    assert [percent(*x) for x in ((0, 0), (0, 5), (1, 1000), (112, 125), (999, 1000), (5, 5))] == \
        ["–", "0 %", "1 %", "90 %", "99 %", "100 %"]


def test_what_is_counted(session):
    before = collection_figures(session)
    assert before.specimens == before.species == 0

    def taxon(name, rank, parent=None, valid=None):
        t = Taxon(scientific_name=name, name_element=name.split()[-1], taxon_rank=rank, nomenclatural_code="ICZN",
                  parent_name_usage_id=parent and parent.id, accepted_name_usage_id=valid and valid.id,
                  created_at=NOW, updated_at=NOW)
        session.add(t)
        session.flush()
        return t
    genus = taxon("Aus", "genus")
    bus, cus = taxon("Aus bus", "species", genus), taxon("Aus cus", "species", genus)
    sub = taxon("Aus bus bus", "subspecies", bus)
    old = taxon("Aus dus", "species", genus, valid=cus)
    here = CollectingEvent(decimal_latitude="48.1", decimal_longitude="11.5", created_at=NOW, updated_at=NOW)
    nowhere = CollectingEvent(created_at=NOW, updated_at=NOW)
    session.add_all([here, nowhere, CollectingEvent(created_at=NOW, updated_at=NOW)])     # the last: no specimens
    session.flush()
    repo, ids = ensure_repo(session, "Doe"), []
    for i, (t, qualifier, ev) in enumerate((
            (bus, None, here), (sub, None, here), (old, None, here), (cus, None, nowhere),
            (genus, None, here), (bus, "cf.", here), (None, None, None))):
        co = CollectionObject(catalog_number=f"D-{i}", repository_id=repo, individual_count=3,
                              collecting_event_id=ev and ev.id, created_at=NOW, updated_at=NOW)
        session.add(co)
        session.flush()
        ids.append(co.id)
        if ev is None:
            plain = co.collecting_event
            take_event_away(session, co)
            session.delete(plain)
        if t:
            session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=t.id, is_current=1,
                                           identification_qualifier=qualifier, created_at=NOW, updated_at=NOW))
    session.flush()
    f = collection_figures(session)
    assert (f.specimens, f.species) == (7, 2)
    assert f.not_to_species == ids[4:]
    assert (f.no_coordinates, f.no_event, f.events_to_place) == ([ids[3]], [ids[6]], 1)
    assert (f.events - before.events, f.events_with_coordinates - before.events_with_coordinates) == (3, 1)

    # Something only seen changes nothing, whether at the place of a specimen or elsewhere (#193).
    meadow = CollectingEvent(decimal_latitude=48.2, decimal_longitude=11.6, created_at=NOW, updated_at=NOW)
    session.add(meadow)
    seen = taxon("Aus eus", "species", genus)
    session.flush()
    for ev in (here, meadow):
        create_field_occurrence(session, collecting_event_id=ev.id, taxon_id=seen.id)
    assert collection_figures(session) == f
