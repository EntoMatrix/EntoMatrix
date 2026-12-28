"""Which specimens a permit covers, which are "to check" and why, and how its limits count."""
import dataclasses
import json

from dataclasses import replace

import pytest
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import (CollectionObject, Permit, PermitPerson, PermitSpecimen, Repository, Taxon,
                        TaxonDetermination)
from app.services import events, explore, media, permits, persons, taxa
from app.services.permits import (ADDED, CHECK, COVERED, EXCLUDED, IN, NOT_COVERED, OUT, UNSURE, Conditions,
                                  Facts, PermitInput, TaxonRow, TaxonTree, judge)

NOW = "2026-01-01T00:00:00"
AREA = "POLYGON ((11.0 47.0, 11.2 47.0, 11.2 47.1, 11.0 47.1, 11.0 47.0))"
INSIDE = dict(lat=47.05, lon=11.1, uncertainty_m=100.0)


@pytest.fixture
def names(session):
    """A small classification, with the gaps real ones have."""
    ids: dict[str, int] = {}

    def add(name, rank, parent=None, accepted=None, code="ICZN"):
        t = Taxon(scientific_name=name, name_element=name.split()[-1], taxon_rank=rank,
                  nomenclatural_code=code, created_at=NOW, updated_at=NOW,
                  parent_name_usage_id=ids.get(parent), accepted_name_usage_id=ids.get(accepted))
        session.add(t)
        session.flush()
        ids[name] = t.id

    add("Coleopteraa", "order")
    add("Dipteraa", "order")
    add("Carabidaea", "family", "Coleopteraa")
    add("Curculionidaea", "family", "Coleopteraa")
    add("Syrphidaea", "family", "Dipteraa")
    add("Looseidae", "family")                          # a family without an order
    add("Carabusa", "genus", "Carabidaea")
    add("Carabusa auronitens", "species", "Carabusa")
    add("Carabusa menetriesi", "species", "Carabusa")
    add("Otiora", "genus", "Curculionidaea")
    add("Otiora armadillo", "species", "Otiora")
    add("Curculioa", "genus", "Coleopteraa")            # no family between
    add("Curculioa oldname", "species", "Curculioa", accepted="Otiora armadillo")
    add("Quercusa", "genus", code="ICN")
    return ids


def _c(**kw):
    return Conditions(id=1, title="P", kind="permit", mode="auto", **kw)


class _NoTree:
    name = {}


def _state(c, f, tree=_NoTree()):
    return judge(c, f, tree)


# ── time frame ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("day, state, why", [
    ("2024-04-01", IN, ""), ("2024-10-31", IN, ""), ("2024-03-31", OUT, ""), ("2024-11-01", OUT, ""),
    ("2024-06", IN, ""), ("2024-06-15/2024-06-20", IN, ""),
    ("2024", UNSURE, "Incomplete date 2024 is only partly"),
    ("2023", OUT, ""), ("2024-10-28/2024-11-04", UNSURE, "Date range 2024-10-28/2024-11-04 is only"),
    ("2023-01-01/2025-01-01", UNSURE, "Date range"), (None, UNSURE, "No collecting date"),
    ("June 2024", UNSURE, "cannot be read"), ("2024-02-30", UNSURE, "cannot be read"),
])
def test_time_frame(day, state, why):
    got, reasons = _state(_c(date_from="2024-04-01", date_to="2024-10-31"), Facts(event_date=day))
    assert got == state and (why in reasons[0] if why else not reasons)


def test_open_ended_time_frame():
    assert _state(_c(date_from="2024-04-01"), Facts(event_date="2030-01-01"))[0] == IN
    assert _state(_c(date_to="2024-04-01"), Facts(event_date="1890"))[0] == IN


# ── people ───────────────────────────────────────────────────────────────────

def test_people():
    c = _c(people=frozenset({1, 2}))
    assert _state(c, Facts(people=frozenset({9, 2})))[0] == IN       # the second collector
    assert _state(c, Facts(people=frozenset({9})))[0] == OUT
    assert _state(c, Facts()) == (UNSURE, ["No collector"])


# ── area ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("place, state, why", [
    (INSIDE, IN, ""), (dict(INSIDE, uncertainty_m=20000.0), UNSURE, "circle (20 km) crosses"),
    (dict(INSIDE, uncertainty_m=None), UNSURE, "inside the area"),
    (dict(lat=47.05, lon=11.21, uncertainty_m=100.0), OUT, ""),
    (dict(lat=47.05, lon=11.21, uncertainty_m=2000.0), UNSURE, "crosses"),
    (dict(lat=47.05, lon=11.21), UNSURE, "the point is 760 m outside"),
    (dict(lat=47.05, lon=13.0), OUT, ""), ({}, UNSURE, "No coordinates"),
    (dict(lat=47.05, lon=11.1, uncertainty_m=0.0), IN, ""),
])
def test_area(place, state, why):
    got, reasons = _state(_c(area_wkt=AREA), Facts(**place))
    assert got == state and (why in reasons[0] if why else not reasons)


# ── taxa ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, qualifier, scope, state, why", [
    ("Carabusa auronitens", None, "Coleopteraa", IN, ""),
    ("Carabusa auronitens", None, "Curculionidaea", OUT, ""),
    ("Syrphidaea", None, "Coleopteraa", OUT, ""),
    ("Quercusa", None, "Coleopteraa", OUT, ""),                      # another code
    ("Curculioa oldname", None, "Curculionidaea", IN, ""),           # by its accepted name
    ("Curculioa oldname", None, "Carabidaea", OUT, ""),
    ("Coleopteraa", None, "Carabidaea", UNSURE, "Identified only as Coleopteraa"),
    ("Carabusa", None, "Carabusa auronitens", UNSURE, "Identified only as Carabusa"),
    ("Otiora", None, "Carabusa auronitens", OUT, ""),
    ("Looseidae", None, "Coleopteraa", UNSURE, "names no order"),
    ("Curculioa", None, "Carabidaea", UNSURE, "names no family"),
    ("Looseidae", None, "Carabidaea", OUT, ""),                      # two different families
    ("Carabusa auronitens", "cf.", "Carabidaea", UNSURE, "uncertain (cf.)"),
    ("Carabusa auronitens", "cf.", "Curculionidaea", OUT, ""),
    ("Carabusa menetriesi", "cf.", "Carabusa auronitens", UNSURE, "uncertain (cf.)"),
    ("Carabusa", "sp.", "Carabidaea", IN, ""),                       # the family is certain
    (None, None, "Carabidaea", UNSURE, "No identification"),
])
def test_taxa(session, names, name, qualifier, scope, state, why):
    c = _c(include=(TaxonRow(names[scope]),))
    got, reasons = judge(c, Facts(taxon_id=names.get(name), qualifier=qualifier), TaxonTree(session))
    assert got == state, reasons
    assert why in reasons[0] if why else not reasons


@pytest.mark.parametrize("name, qualifier, state", [
    ("Carabusa auronitens", None, IN), ("Carabusa menetriesi", None, OUT),
    ("Carabusa menetriesi", "cf.", UNSURE), ("Carabusa", None, UNSURE), ("Otiora", None, IN)])
def test_excepted_taxa(session, names, name, qualifier, state):
    c = _c(include=(TaxonRow(names["Coleopteraa"]),), excepted=(names["Carabusa menetriesi"],))
    assert judge(c, Facts(taxon_id=names[name], qualifier=qualifier), TaxonTree(session))[0] == state


def test_one_clear_no_beats_every_doubt():
    c = _c(date_from="2024-01-01", people=frozenset({1}), area_wkt=AREA)
    assert _state(c, Facts(event_date="1999")) == (OUT, [])
    state, reasons = _state(c, Facts(event_date="2024"))
    assert state == UNSURE and reasons == ["No collector", "No coordinates"]


# ── a permit in the database ─────────────────────────────────────────────────

@pytest.fixture
def world(session, names):
    repo = Repository(collection_full_name="Permit test", collection_code="PTC",
                      created_at=NOW, updated_at=NOW)
    session.add(repo)
    session.flush()

    def specimen(number, name=None, count=1, people="Ann Holder", day="2024-06-15",
                 qualifier=None, **place):
        ev = events.create_collecting_event(
            session, event_date=day, **persons.recorded_by_ids(session, people), **{
                "decimal_latitude": 47.05, "decimal_longitude": 11.1,
                "coordinate_uncertainty_in_meters": 100, **place})
        co = CollectionObject(catalog_number=number, repository_id=repo.id, individual_count=count,
                              basis_of_record="PreservedSpecimen", collecting_event_id=ev.id,
                              created_at=NOW, updated_at=NOW)
        session.add(co)
        session.flush()
        if name:
            session.add(TaxonDetermination(
                collection_object_id=co.id, taxon_id=names[name], is_current=1,
                identification_qualifier=qualifier, created_at=NOW, updated_at=NOW))
            session.flush()
        return co.id
    return specimen


def _view(session, permit):
    return next(v for v in permits.views(session) if v.conditions.id == permit.id)


def _groups(v):
    return {g: [e.facts.co_id for e in v.group(g)] for g in (COVERED, CHECK, ADDED, EXCLUDED)}


def _holder(session):
    return persons.get_or_create_person(session, full_name="Ann Holder").id


def test_groups_decisions_and_limits(session, names, world):
    a = world("PTC-1", "Carabusa auronitens", 3)
    b = world("PTC-2", "Otiora armadillo", 4, people="Somebody Else | Ann Holder")
    c = world("PTC-3", "Coleopteraa", 2)
    d = world("PTC-4", "Carabusa auronitens", 5, people="Somebody Else")
    permit = permits.save_permit(session, None, PermitInput(
        title=" Alps ", kind="permit", date_from="2024-04-01", date_to="2024-10-31", people=[_holder(session)],
        area_wkt=AREA, area_name="alps.gpkg",
        include=[TaxonRow(names["Coleopteraa"]), TaxonRow(names["Carabidaea"], 5),
                 TaxonRow(names["Curculionidaea"], 3), TaxonRow(None, 100)]))
    assert permit.title == "Alps"
    v = _view(session, permit)
    assert _groups(v) == {COVERED: [a, b, c], CHECK: [], ADDED: [], EXCLUDED: []}
    carab, curc, total = v.limits
    # c is certainly a beetle (covered), but nobody knows of which family
    assert (carab.sure, carab.unsure, carab.over, carab.may_be_over) == (3, 2, 0, False)
    assert (curc.sure, curc.unsure, curc.over, curc.may_be_over) == (4, 2, 1, False)
    assert (total.label, total.sure, total.unsure) == ("All collection objects", 9, 0)

    permits.decide(session, permit.id, [d], ADDED)
    permits.decide(session, permit.id, [b], EXCLUDED)
    v = _view(session, permit)
    assert _groups(v) == {COVERED: [a, c], CHECK: [], ADDED: [], EXCLUDED: [b]}
    (not_covered,) = v.group(NOT_COVERED)
    assert (not_covered.facts.co_id, not_covered.reasons, not_covered.added) == (d, ("Not one of the collectors",), True)
    assert v.limits[0].sure == 3 and v.limits[1].sure == 0 and v.limits[2].sure == 5          # d counts nowhere
    assert permits.record_ids(session, permit.id)[0] == [a, c, d]                             # but belongs to it
    assert permits.new_of(session, permit.id, [d]) == ([], [])
    permits.decide(session, permit.id, [b, d], None)
    assert _groups(_view(session, permit))[COVERED] == [a, b, c]


def test_to_check_is_counted_apart(session, names, world):
    world("PTC-1", "Carabusa auronitens", 4)
    x = world("PTC-2", "Carabusa auronitens", 2, coordinate_uncertainty_in_meters=50000)
    permit = permits.save_permit(session, None, PermitInput(
        title="P", kind="permit", area_wkt=AREA, area_name="x", include=[TaxonRow(names["Carabidaea"], 5)]))
    v = _view(session, permit)
    assert _groups(v)[CHECK] == [x] and v.individuals(COVERED) == 4
    assert (v.limits[0].sure, v.limits[0].unsure, v.limits[0].may_be_over) == (4, 2, True)
    permits.decide(session, permit.id, [x], ADDED)              # the user's word settles it, the doubt stays to be read
    v = _view(session, permit)
    assert [(e.added, len(e.reasons)) for e in v.group(COVERED)] == [(False, 0), (True, 1)] and not v.group(CHECK)
    assert (v.limits[0].sure, v.limits[0].unsure) == (6, 0)


def test_manual_permit_holds_only_what_was_added_and_warns(session, names, world):
    a = world("PTC-1", "Carabusa auronitens", day="1999")
    b = world("PTC-2", "Otiora armadillo", decimal_latitude=10)
    world("PTC-3", "Carabusa auronitens")
    permit = permits.save_permit(session, None, PermitInput(
        title="Export", kind="permit", mode="manual", date_from="2025-01-01", area_wkt=AREA, area_name="x",
        include=[TaxonRow(names["Carabidaea"], 1)]))
    permits.decide(session, permit.id, [a, b, b], ADDED)
    v = _view(session, permit)
    assert _groups(v) == {COVERED: [], CHECK: [], ADDED: [a, b], EXCLUDED: []}
    assert [e.reasons for e in v.entries] == [(), ("Outside the area", "Not one of the taxa")]


def test_auto_without_a_condition_finds_nothing(session, world):
    world("PTC-1")
    permit = permits.save_permit(session, None, PermitInput(
        title="Empty", kind="permit", include=[TaxonRow(None, 5)]))
    assert _view(session, permit).entries == []


def test_checker_judges_what_is_being_typed(session, names, world):
    world("PTC-1", "Carabusa auronitens", 19)
    auto = permits.save_permit(session, None, PermitInput(
        title="Auto", kind="permit", include=[TaxonRow(names["Carabidaea"], 20)]))
    manual = permits.save_permit(session, None, PermitInput(
        title="Manual", kind="permit", mode="manual", include=[TaxonRow(names["Curculionidaea"], 1)]))
    checker = permits.Checker(session)
    ground = names["Carabusa auronitens"]
    one, = checker.check([Facts(taxon_id=ground)])
    assert (one.title, one.covered, one.chosen, one.full) == ("Auto", 1, False, ("Carabidaea 20 of 20",))
    two, = checker.check([Facts(taxon_id=ground)] * 2)
    assert two.covered == 2 and two.full == ("Carabidaea 21 of 20",)
    both = {m.title: m for m in checker.check([Facts(taxon_id=ground)], chosen=[manual.id])}
    assert both["Manual"].reasons == ("Not one of the taxa",) and both["Manual"].full == ()
    assert checker.check([Facts(taxon_id=names["Otiora"])]) == []
    assert checker.check([Facts()], chosen=[auto.id])[0].reasons == ()     # not entered yet
    doubtful, = checker.check([Facts(taxon_id=ground), Facts(taxon_id=ground, qualifier="cf.")])
    year = permits.save_permit(session, None, PermitInput(
        title="Year", kind="permit", date_from="2024-01-01", date_to="2024-12-31", people=[_holder(session)]))
    late, = [m for m in permits.Checker(session).check(
        [Facts(event_date="2025-06-01", people=frozenset({-1}))], chosen=[year.id]) if m.chosen]
    assert late.reasons == ("Outside the time frame", "Not one of the collectors")
    assert doubtful.covered == 1
    assert doubtful.reasons == ("Row 2: The identification is uncertain (cf.)",)
    assert checker.knows(ground) and not checker.knows(99999)


def test_people_of_a_typed_text(session):
    ann = _holder(session)
    assert permits.people_ids(session, "Ann Holder | New Person") == {ann, -1}
    assert permits.people_ids(session, None) == frozenset()


def test_permits_of_a_specimen(session, names, world):
    a = world("PTC-1", "Carabusa auronitens")
    permit = permits.save_permit(session, None, PermitInput(
        title="P", kind="permit", include=[TaxonRow(names["Carabidaea"])]))
    (c, e), = permits.permits_of(session, a)
    assert (c.id, e.group) == (permit.id, COVERED)
    permits.decide(session, permit.id, [a], EXCLUDED)
    assert permits.permits_of(session, a) == []


def test_set_added_leaves_exclusions_alone(session, world):
    a = world("PTC-1")
    one, two, three = (permits.save_permit(session, None, PermitInput(title=t, kind="permit")).id for t in "ABC")
    permits.decide(session, one, [a], ADDED)
    permits.decide(session, three, [a], EXCLUDED)
    permits.set_added(session, a, [two], loaded=[one])
    assert permits.added_to(session, a) == [two]
    assert permits.decisions(session, three) == {a: EXCLUDED}


# ── saving ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change, match", [
    ({"title": "  "}, "Title"), ({"date_from": "2024"}, "from: a full date"),
    ({"date_to": "2024-13-01"}, "to: a full date"),
    ({"date_from": "2024-02-01", "date_to": "2024-01-01"}, "ends before"),
    ({"include": [TaxonRow(None, None)]}, "neither"), ({"include": [TaxonRow(None, 0)]}, "at least 1")])
def test_bad_input_is_refused(session, change, match):
    with pytest.raises(ValueError, match=match):
        permits.save_permit(session, None, dataclasses.replace(PermitInput(title="P", kind="permit"), **change))


def test_saving_again_replaces_conditions_and_keeps_decisions(session, names, world):
    a = world("PTC-1")
    p = _holder(session)
    permit = permits.save_permit(session, None, PermitInput(
        title="P", kind="permit", people=[p, p], include=[TaxonRow(names["Otiora"], 3)], excepted=[names["Carabusa"]]))
    permits.decide(session, permit.id, [a], ADDED)
    permits.save_permit(session, permit.id, PermitInput(title="Q", kind="permit", mode="manual", type=" export "))
    session.expire_all()
    assert (permit.title, permit.type, permit.people, permit.taxa) == ("Q", "export", [], [])
    assert _groups(_view(session, permit))[ADDED] == [a]
    assert permits.known_types(session) == ["export"]


def test_merging_and_deleting_what_a_permit_names(session, names):
    ann, bob = (persons.get_or_create_person(session, full_name=n) for n in ("Ann Holder", "Bob Two"))
    permit = permits.save_permit(session, None, PermitInput(
        title="My permit", kind="permit", people=[ann.id, bob.id], include=[TaxonRow(names["Carabusa menetriesi"], 2)]))
    with pytest.raises(ValueError, match="My permit"):
        taxa.delete_taxon(session, names["Carabusa menetriesi"])
    with pytest.raises(ValueError, match="permits and projects"):
        persons.delete_person(session, bob.id)
    persons.merge_persons(session, ann.id, bob.id)
    taxa.merge_taxa(session, names["Carabusa auronitens"], names["Carabusa menetriesi"])
    c = permits.conditions(session.get(Permit, permit.id))
    assert c.people == {ann.id} and c.taxa == [names["Carabusa auronitens"]]


def test_documents_and_deleting_a_permit(media_env, tmp_path):
    session, store = media_env
    one, two = (permits.save_permit(session, None, PermitInput(title=t, kind="permit")) for t in "AB")
    doc = permits.add_document(session, one.id, b"%PDF scan", "permit.pdf")
    assert permits.add_document(session, one.id, b"%PDF scan", "copy.pdf").id == doc.id
    permits.add_document(session, two.id, b"%PDF scan", "permit.pdf")
    path = doc.media.relative_path
    assert (store / path).read_bytes() == b"%PDF scan" and doc.media.category == "Document"
    assert permits.remove_document(session, doc.id) is None            # the other still has it
    assert permits.delete_permit(session, two.id) == [path]
    assert session.get(Permit, two.id) is None
    factory = sessionmaker(bind=session.connection())
    again = permits.add_document(session, one.id, b"%PDF scan", "again.pdf")   # same bytes: new row
    media.delete_unused_files(factory, [path])
    assert (store / path).exists()
    assert permits.remove_document(session, again.id) == path
    media.delete_unused_files(factory, [path, None])
    assert not (store / path).exists()
    session.rollback()


def test_deleting_a_permit_leaves_the_specimens(session, world):
    a = world("PTC-1")
    permit = permits.save_permit(session, None, PermitInput(title="P", kind="permit", people=[_holder(session)]))
    permits.decide(session, permit.id, [a], ADDED)
    permits.delete_permit(session, permit.id)
    assert session.get(CollectionObject, a) is not None
    assert not session.query(PermitSpecimen).count() and not session.query(PermitPerson).count()


@pytest.mark.parametrize("bad", [
    dict(title=" "), dict(mode="x"), dict(date_from="2024"), dict(area_wkt=AREA),
    dict(date_from="2024-02-01", date_to="2024-01-01")])
def test_db_refuses_bad_rows(session, bad):
    row = {"title": "P", "mode": "auto", "created_at": NOW, "updated_at": NOW, **bad}
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(Permit(**row))
        session.flush()


def test_a_form_leaves_decisions_made_elsewhere_alone(session, world):
    a = world("PTC-1")
    one, two = (permits.save_permit(session, None, PermitInput(title=t, kind="permit")).id for t in "AB")
    permits.decide(session, two, [a], ADDED)          # while the form was open
    permits.set_added(session, a, [one], loaded=[])
    assert set(permits.added_to(session, a)) == {one, two}


def test_a_project_has_no_office_and_no_limits(session):
    with pytest.raises(ValueError, match="Choose one"):
        permits.save_permit(session, None, PermitInput(title="P", kind=None))
    for extra in ({"reference_number": "X"}, {"issued_by": "Y"}, {"include": [TaxonRow(None, 3)]}):
        with pytest.raises(ValueError, match="cannot have"):
            permits.save_permit(session, None, PermitInput(title="P", kind="project", **extra))
    permit = permits.save_permit(session, None, PermitInput(
        title="P", kind="permit", issued_by="Y", include=[TaxonRow(None, 3)]))
    with pytest.raises(ValueError, match="issued by “Y”, 1 limit"):
        permits.set_kind(session, permit.id, "project")
    permits.set_kind(session, permit.id, "project", drop_permit_only=True)
    assert (permit.kind, permit.issued_by, permit.taxa) == ("project", None, [])
    for bad in ("issued_by = 'Y'", "kind = NULL", "kind = 'loan'"):        # the database too
        with pytest.raises(IntegrityError), session.begin_nested():
            session.execute(text(f"UPDATE permit SET {bad}"))


def test_status():
    def status(kind="permit", **dates):
        return Conditions(id=1, title="P", kind=kind, mode="auto", **dates).status
    assert status() is None
    assert status(date_from="2020-01-01") == status(date_to="2999-01-01") == "active"
    assert status(date_to="2020-01-01") == "expired"
    assert status(date_from="2999-01-01") == "not yet valid"
    assert status("project", date_to="2020-01-01") is None


def test_entries_from_before_0079_keep_everything_and_get_no_guess(tmp_path):
    import sqlite3
    from alembic.command import upgrade
    from alembic.config import Config
    path = tmp_path / "old.db"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
    upgrade(cfg, "0078")
    insert = "INSERT INTO permit (title, type, issued_by, mode, created_at, updated_at) " \
             "VALUES ('Old', 'project', 'Office', 'auto', 'x', 'x')"
    with sqlite3.connect(path) as db:
        db.execute(insert)
    upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT title, type, issued_by, kind FROM permit").fetchall() \
            == [("Old", "project", "Office", None)]
        db.execute("UPDATE permit SET title = 'Still editable'")
        with pytest.raises(sqlite3.IntegrityError, match="must be permit or project"):
            db.execute(insert)
        assert db.execute("SELECT strict FROM pragma_table_list('permit')").fetchone() == (1,)


def _by_explore(session, data, name):
    """Its own filters stay stored beside the one from Explore."""
    chip = next(explore.chip_dict(f) for f in explore.search_facets(session, name) if f.kind == "taxon")
    data.explore_filter = {"groups": [{"op": "and", "facets": [chip]}], "id_scope": ["current"]}
    return permits.save_permit(session, None, data)


def test_a_filter_of_explore_replaces_people_area_and_taxa(session, names, world):
    taxon_id, a = names["Carabidaea"], world("PTC-1", "Carabusa auronitens")
    world("PTC-2", "Otiora armadillo")
    early, unclear = world("PTC-4", "Carabusa auronitens", day="2019-06-15"), world("PTC-5", "Carabusa auronitens", day="2024")
    data = permits.PermitInput(title="P", kind="permit", date_from="2024-06-01", date_to="2024-06-30",
                               people=[_holder(session)], include=[permits.TaxonRow(None, 1)])
    p = _by_explore(session, data, "Carabidaea")
    v = permits.view_of(session, p.id)
    assert _groups(v) == {COVERED: [a], CHECK: [unclear], ADDED: [], EXCLUDED: []}           # the time frame holds beside it
    project = permits.view(replace(v.conditions, kind="project"), {}, permits.load_facts(session), permits.TaxonTree(session))
    assert set(_groups(project)[COVERED]) == {a, early, unclear}                             # it shows none then
    assert v.conditions.status == permits.EXPIRED and v.limits[0].maximum == 1          # facts of the permit
    b = world("PTC-3", "Carabusa menetriesi")                                                   # entered later: found, too
    v = permits.view_of(session, p.id)
    assert {e.facts.co_id for e in v.group(permits.COVERED)} == {a, b} and v.limits[0].over == 1
    permits.decide(session, p.id, [a], permits.EXCLUDED)                                # the user's word wins
    assert permits.record_ids(session, p.id)[0] == [b]
    # one still being entered cannot be asked for; chosen by hand nothing speaks against it
    match = permits.Checker(session)
    assert match.check([permits.Facts(taxon_id=taxon_id)]) == []
    assert not any(m.reasons for m in match.check([permits.Facts(taxon_id=taxon_id)], chosen=[p.id]))
    # its date can: outside the time frame it fills no limit, as after saving
    permits.decide(session, p.id, [b], permits.EXCLUDED)
    inside, outside = (permits.Checker(session).check([permits.Facts(taxon_id=taxon_id, event_date=day)], chosen=[p.id])[0]
                       for day in ("2024-06-15", "2025-06-01"))
    assert inside.full and not outside.full and "Outside the time frame" in outside.reasons


def test_many_added_at_once_change_no_decision(session, names, world):
    ids = [world(f"PTC-{n}", name) for n, name in enumerate(("Carabusa auronitens", "Carabusa auronitens", "Otiora armadillo"))]
    p = permits.save_permit(session, None, PermitInput(title="P", kind="project", include=[TaxonRow(names["Carabidaea"])]))
    permits.decide(session, p.id, ids[:1], EXCLUDED)
    assert permits.new_of(session, p.id, ids * 2) == (ids[2:], ids[:1])
    p.mode = "manual"                           # nothing is found by filters, and still it is excluded
    assert permits.new_of(session, p.id, ids) == (ids[1:], ids[:1])


def test_a_filter_of_explore_that_names_what_is_gone_finds_nothing_and_says_so(session, names, world):
    p = _by_explore(session, permits.PermitInput(title="P", kind="project"), "Looseidae")
    a = world("PTC-1", "Carabusa auronitens")
    # not by the app: refused, as the next new taxon could get its id
    with pytest.raises(ValueError, match="in the filter of P "):
        taxa.delete_taxon(session, names["Looseidae"])
    assert taxa.taxon_usage(session, names["Looseidae"]) == ["1 permit or project"]
    session.delete(session.get(Taxon, names["Looseidae"]))
    session.flush()
    v = permits.view_of(session, p.id)
    assert v.conditions.explore.broken and not v.entries
    with pytest.raises(ValueError, match="no longer exists"):
        permits.record_ids(session, p.id)
    permits.decide(session, p.id, [a], ADDED)           # nothing can be judged: that is no "not covered"
    (e,) = permits.view_of(session, p.id).entries
    assert (e.group, e.reasons, e.added) == (CHECK, ("The filter names something that no longer exists",), True)


def test_a_fixed_list_is_no_filter(session):
    data = permits.PermitInput(title="P", kind="project", explore_filter={
        "groups": [{"op": "and", "facets": [explore.catalog_number_chip(["1", "2"])]}], "id_scope": ["current"]})
    with pytest.raises(ValueError, match="fixed list"):
        permits.save_permit(session, None, data)
    # nothing to look for is not "everything"
    data.explore_filter = {"groups": [{"op": "and", "facets": []}], "id_scope": ["current"]}
    with pytest.raises(ValueError, match="empty"):
        permits.save_permit(session, None, data)


def test_a_broken_filter_does_not_stop_other_changes(session, names):
    p = _by_explore(session, PermitInput(title="P", kind="project"), "Looseidae")
    session.delete(session.get(Taxon, names["Looseidae"]))
    session.flush()
    permits.save_permit(session, p.id, PermitInput(title="Q", kind="project", explore_filter=json.loads(p.explore_filter)))
    assert permits.view_of(session, p.id).conditions.explore.broken


def test_the_filter_follows_a_merge_and_a_new_name(session, names, world):
    a = world("PTC-1", "Looseidae", people="J. Holder")
    p = _by_explore(session, PermitInput(title="P", kind="project"), "Looseidae")
    chip = next(explore.chip_dict(f) for f in explore.search_facets(session, "J. Holder") if f.kind == "collector")
    data = PermitInput(title="By person", kind="project", explore_filter={
        "groups": [{"op": "and", "facets": [chip]}], "id_scope": ["current"]})
    by_person = permits.save_permit(session, None, data)
    taxa.merge_taxa(session, keep_id=names["Syrphidaea"], absorb_id=names["Looseidae"])
    who = persons.get_or_create_person(session, full_name="J. Holder")
    persons.update_person(session, who.id, full_name="Jane Holder")
    for one in (p, by_person):
        v = permits.view_of(session, one.id)
        assert not v.conditions.explore.broken and [e.facts.co_id for e in v.entries] == [a]
    other = persons.get_or_create_person(session, full_name="Jane B. Holder")
    persons.merge_persons(session, keep_id=other.id, absorb_id=who.id)
    assert [e.facts.co_id for e in permits.view_of(session, by_person.id).entries] == [a]
