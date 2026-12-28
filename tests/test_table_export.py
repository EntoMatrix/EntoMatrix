"""The table export: what is in the file, who is left out, and the templates."""
import csv
from dataclasses import replace
from datetime import datetime
from io import BytesIO, StringIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from app.models import (
    Annotation, AnnotationTerm, BiologicalRelationship, CollectionObject, ExternalIdentifier, Taxon,
    TaxonDetermination,
)
from app.services import biological, export_templates, file_names, record_values, persons, table_export as te
from app.services.table_export import Column
from tests.test_permits import names, world  # noqa: F401


@pytest.fixture(autouse=True)
def consent(monkeypatch):
    """The setting on collectors nobody asked; "name_removed" as in a new installation."""
    config = SimpleNamespace(tw_export_nonconsent="name_removed", export_confidential_collector="left_out")
    monkeypatch.setattr(te, "get_config", lambda: config)
    return config


@pytest.fixture
def specimens(session, names, world):  # noqa: F811
    for who in ("Ann Holder", "Bob Two"):
        persons.get_or_create_person(session, full_name=who).consent_approved = 1
    persons.get_or_create_person(session, full_name="Con Fidential").confidential = 1
    persons.get_or_create_person(session, full_name="Not Asked")
    return {"plain": world("TE-1", "Carabusa auronitens", 3, people="Ann Holder | Bob Two", locality="=1+1"),
            "synonym": world("TE-2", "Curculioa oldname", 2, people="Ann Holder"),
            "person": world("TE-3", "Carabusa auronitens", 5, people="Con Fidential"),
            "unasked": world("TE-4", "Carabusa auronitens", 5, people="Ann Holder | Not Asked"),
            "taxon": world("TE-5", "Carabusa menetriesi", 5, people="Ann Holder")}


OFF = export_templates.Media()

# Confidential records exported, with the collectors' names; confidential taxa exported.
RECORDS, TAXA = te.Privacy(records=True, collectors=te.NAMED), te.Privacy(taxa=True)


def _table(session, ids, fields, privacy=None):
    selection = te.select(session, list(ids), privacy=privacy)
    data = te.build(session, selection, [Column(f) for f in fields], "field", "csv")
    return selection, list(csv.DictReader(StringIO(data.decode("utf-8-sig"))))


def test_every_field_can_be_exported(session, specimens):
    session.get(CollectionObject, specimens["plain"]).collecting_event.event_date = "2024-06-15/2024-06-20"
    _, rows = _table(session, specimens.values(), te.FIELDS)
    first, second = rows[0], rows[1]
    assert first["catalogNumber"] == "TE-1" and first["recordedBy"] == "Ann Holder | Bob Two"
    assert (first["year"], first["month"], first["day"]) == ("2024", "6", "")
    assert (first["genericName"], first["specificEpithet"], first["taxonomicStatus"]) == \
        ("Carabusa", "auronitens", "accepted")
    assert first["higherClassification"].endswith("Carabidaea | Carabusa")
    assert (second["scientificName"], second["taxonomicStatus"], second["genus"], second["genericName"]) == \
        ("Curculioa oldname", "synonym", "Otiora", "Curculioa")


def test_every_field_is_known_to_the_values(session, specimens):
    """A name in GROUPS that nothing fills would be a silently empty column."""
    selection = te.select(session, list(specimens.values()))
    co = session.get(CollectionObject, specimens["plain"])
    co.determinations[0].taxon                                                 # it has one
    filled = te._Values(session, selection).of(co, False)
    assert set(te.FIELDS) - filled.keys() <= {"tags", "occurrenceID"}      # the latter: field occurrences only


def test_who_is_left_out(session, specimens, consent):
    session.query(Taxon).filter_by(scientific_name="Carabusa menetriesi").one().confidential = 1
    session.flush()
    ids, fields = specimens.values(), ["catalogNumber", "recordedBy"]
    selection, rows = _table(session, ids, fields)
    assert [r["catalogNumber"] for r in rows] == ["TE-1", "TE-2", "TE-4"]
    assert rows[-1]["recordedBy"] == "" and "confidential" not in rows[0]
    assert (selection.left_out, selection.nameless, selection.confidential) == (2, 1, 0)

    _, rows = _table(session, ids, fields, TAXA)               # each switch its own part
    assert [(r["catalogNumber"], r["confidential"]) for r in rows][-1] == ("TE-5", "taxon")
    assert "TE-3" not in {r["catalogNumber"] for r in rows}
    _, rows = _table(session, ids, fields, RECORDS)
    assert {r["catalogNumber"]: r["confidential"] for r in rows}["TE-3"] == "collector"

    # Confidential on both grounds: only with both off.
    session.get(CollectionObject, specimens["taxon"]).confidential = 1
    session.flush()
    for one in (TAXA, RECORDS):
        assert "TE-5" not in {r["catalogNumber"] for r in _table(session, ids, fields, one)[1]}
    _, rows = _table(session, ids, fields, te.EVERYTHING)
    assert rows[-1]["confidential"] == "collection object, taxon"

    consent.tw_export_nonconsent = "consented_only"
    selection, rows = _table(session, ids, fields)
    assert "TE-4" not in {r["catalogNumber"] for r in rows} and selection.no_consent == 1


def test_an_earlier_name_that_is_confidential_is_not_told(session, specimens):
    hidden = session.query(Taxon).filter_by(scientific_name="Carabusa menetriesi").one()
    hidden.confidential = 1
    session.add(TaxonDetermination(collection_object_id=specimens["plain"], taxon_id=hidden.id, is_current=0,
                                   date_identified="2020-01-01"))
    other = session.query(Taxon).filter_by(scientific_name="Otiora armadillo").one()
    session.add(TaxonDetermination(collection_object_id=specimens["plain"], taxon_id=other.id, is_current=0,
                                   identification_qualifier="cf.", date_identified="2021-01-01"))
    session.flush()
    session.expire_all()
    ids = [specimens["plain"]]
    told = _table(session, ids, ["previousIdentifications"])[1][0]["previousIdentifications"]
    assert told == f"cf. Otiora armadillo, 2021-01-01 | {record_values.UNNAMED}, 2020-01-01"
    assert "menetriesi" in _table(session, ids, ["previousIdentifications"],
                                  TAXA)[1][0]["previousIdentifications"]


def test_attributes_tags_and_links(session, specimens):
    length = AnnotationTerm(kind="data_attribute", name="length", allow_specimen=1)
    tag = AnnotationTerm(kind="tag", name="to photograph", allow_event=1)
    session.add_all([length, tag])
    session.flush()
    co = session.get(CollectionObject, specimens["plain"])
    session.add_all([Annotation(collection_object_id=co.id, term_id=length.id, term_kind="data_attribute", value="6.2"),
                     Annotation(collecting_event_id=co.collecting_event_id, term_id=tag.id, term_kind="tag"),
                     ExternalIdentifier(collection_object_id=co.id, value="https://example.org/1")])
    session.flush()
    column = next(c for c in te.attributes(session) if c.name == "length")
    data = te.build(session, te.select(session, [co.id]), [column, Column("tags"), Column("externalLinks")],
                    "alias", "csv")
    assert list(csv.reader(StringIO(data.decode("utf-8-sig")))) == [
        ["attribute: length", "tags", "externalLinks"], ["6.2", "to photograph", "https://example.org/1"]]


@pytest.mark.parametrize("text, parts", [
    ("2024-06-15", (2024, 6, 15)), ("2024-06", (2024, 6, None)), ("2024", (2024, None, None)),
    ("2024-06-15/2024-07-15", (2024, None, None)), ("2023-06-15/2024-06-15", (None, None, None)),
    ("2024-06-15/2024-06", (2024, 6, None)), ("June 2024", (None, None, None)), (None, (None, None, None))])
def test_date_parts(text, parts):
    assert te.date_parts(text) == parts


def test_headings(session, specimens):
    cols = [Column("catalogNumber", "Nr."), Column("locality")]
    assert te.head_rows(cols, "alias", mark=False) == [["Nr.", "locality"]]
    assert te.head_rows(cols, "field", mark=True) == [["catalogNumber", "locality", "confidential"]]
    assert te.head_rows(cols, "both", mark=False) == [["catalogNumber", "locality"], ["Nr.", ""]]
    assert te.problem([], "alias") and te.problem(cols, "alias") is None
    twice = [Column("locality", "Χώρα"), Column("country", "χώρα ")]
    assert "called" in te.problem(twice, "alias") and te.problem(twice, "field") is None
    assert te.problem([Column("locality", "Confidential")], "alias")
    assert te.problem([Column("locality", "Χώρα"), Column("country", "Είδος")], "alias") is None


def test_excel_keeps_text_as_text_and_numbers_as_numbers(session, specimens):
    selection = te.select(session, [specimens["plain"]])
    data = te.build(session, selection, [Column("locality", "Ort"), Column("individualCount")], "both", "xlsx")
    sheet = load_workbook(BytesIO(data)).active
    assert [[c.value for c in r] for r in sheet.iter_rows()] == [
        ["locality", "individualCount"], ["Ort", None], ["=1+1", 3]]
    assert sheet["A3"].data_type == "s" and sheet.freeze_panes == "A3" and sheet.title == "Table"


def test_the_names_of_files_only_with_an_export_of_media(session, specimens):
    selection = te.select(session, [specimens["plain"]])
    with pytest.raises(ValueError, match="only there with an export of media"):
        te.build(session, selection, [Column(te.MEDIA_FIELD)], "field", "csv")
    assert te.MEDIA_FIELD not in te.FIELDS                                      # so not in "Everything"


def test_file_names_windows_accepts():
    save = lambda title: record_values.file_name(title, datetime(2026, 1, 2), ".csv")       # noqa: E731
    assert save("a/b: c. ") == "a b c 2026-01-02.csv"
    assert save("Short list") == "Short list 2026-01-02.csv"
    assert save("nul") == "_nul 2026-01-02.csv"


def test_templates(session):
    term = AnnotationTerm(kind="data_attribute", name="elytra", allow_specimen=1)
    session.add(term)
    session.flush()
    attribute = next(c for c in te.attributes(session) if c.name == "elytra")
    columns = [Column("catalogNumber", "Nr."), attribute]
    one = export_templates.create(session, " Museum ", columns, "both", OFF)
    assert one.name == "Museum" and export_templates.load(session, one.id) == (columns, "both", [], OFF)
    two = export_templates.create(session, "Report", columns[:1], "field", OFF)
    for name in ("museum", "Short list", " "):
        with pytest.raises(ValueError):
            export_templates.create(session, name, columns, "alias", OFF)
    export_templates.rename(session, two.id, "REPORT")                         # its own name, other case
    export_templates.set_default(session, one.id)
    export_templates.set_default(session, two.id)
    assert export_templates.get_default(session).id == two.id
    export_templates.update(session, two.id, columns, "alias", OFF)
    assert export_templates.load(session, two.id)[1] == "alias"
    # The same id, another attribute: not taken for the one that was chosen.
    term.name = "colour"
    session.flush()
    assert export_templates.load(session, one.id) == (columns[:1], "both", ["attribute: elytra"], OFF)
    export_templates.delete(session, one.id)
    assert [t.name for t in export_templates.list_templates(session)] == ["REPORT"]


def test_a_template_holds_the_media_too(session):
    names = replace(file_names.USUAL, spaces="-")
    media = export_templates.Media(True, frozenset({"collection_object", "collecting_event"}), frozenset({"Sound"}), names)
    columns = [Column("catalogNumber"), Column(te.MEDIA_FIELD, "Bilder")]
    one = export_templates.create(session, "With pictures", columns, "alias", media)
    assert export_templates.load(session, one.id) == (columns, "alias", [], media)
    export_templates.update(session, one.id, columns, "alias", replace(media, names=None))
    assert export_templates.load(session, one.id)[3].names is None              # for TaxonWorks
    with pytest.raises(ValueError, match="at least one field"):
        export_templates.update(session, one.id, columns, "alias", replace(media, names=file_names.Names(())))
    # one saved before says nothing of the media
    one.payload = '{"header": "both", "columns": [{"field": "catalogNumber", "alias": "Nr."}]}'
    assert export_templates.load(session, one.id) == ([Column("catalogNumber", "Nr.")], "both", [], None)


def test_ready_made(session):
    assert all(te.problem(te.ready_made(session, name), h) is None for name in te.READY_MADE for h in te.HEADERS)
    assert len(set(te.FIELDS)) == len(te.FIELDS)


def test_what_is_named_besides_is_marked(session, specimens):
    """With a switch off, an earlier identification or a host can name what is confidential."""
    hidden = session.query(Taxon).filter_by(scientific_name="Carabusa menetriesi").one()
    hidden.confidential = 1
    session.add(TaxonDetermination(collection_object_id=specimens["plain"], taxon_id=hidden.id, is_current=0))
    relation = session.query(BiologicalRelationship).first()
    if relation is None:
        relation = BiologicalRelationship(name="feeds on")
        session.add(relation)
        session.flush()
    host = session.query(Taxon).filter_by(scientific_name="Otiora armadillo").one()
    a = biological.save_association_as_field_occurrence(
        session, collection_object_id=specimens["synonym"], biological_relationship_id=relation.id, taxon_id=host.id)
    session.flush()
    session.expire_all()
    a = session.get(CollectionObject, specimens["synonym"]).subject_associations[0]
    a.object_field_occurrence.confidential = 1
    session.flush()
    ids, fields = [specimens["plain"], specimens["synonym"]], ["associatedTaxa", "previousIdentifications"]

    selection, rows = _table(session, ids, fields)
    assert selection.confidential == 0 and record_values.UNNAMED_HOST in rows[1]["associatedTaxa"]
    _, rows = _table(session, ids, fields, TAXA)
    assert [r["confidential"] for r in rows] == ["taxon", ""] and "armadillo" not in rows[1]["associatedTaxa"]
    _, rows = _table(session, ids, fields, RECORDS)
    assert [r["confidential"] for r in rows] == ["", "associated field occurrence"]
    assert "armadillo" in rows[1]["associatedTaxa"] and rows[0]["previousIdentifications"] == record_values.UNNAMED


def test_an_earlier_identification_keeps_the_name_it_used(session, specimens):
    other = session.query(Taxon).filter_by(scientific_name="Otiora armadillo").one()
    session.add(TaxonDetermination(collection_object_id=specimens["plain"], taxon_id=other.id, is_current=0,
                                   verbatim_identification="Curculioa armadillo Rossi, 1792", date_identified="1990"))
    session.flush()
    session.expire_all()
    _, rows = _table(session, [specimens["plain"]], ["previousIdentifications"])
    assert rows[0]["previousIdentifications"] == "Curculioa armadillo Rossi, 1792, 1990"


@pytest.mark.parametrize("name, rank, parts", [
    ("Taraxacum sect. Ruderalia", "section", ("Taraxacum", None, None, None)),
    ("Taraxacum subg. Palustria", "subgenus", ("Taraxacum", None, None, "Palustria")),
    ("Otiora (Nihus)", "subgenus", ("Otiora", None, None, "Nihus")),
    ("Quercus robur var. pilosa", "variety", ("Quercus", "robur", "pilosa", None))])
def test_the_parts_of_a_name(name, rank, parts):
    got = te._classification(Taxon(id=1, scientific_name=name, taxon_rank=rank), {})
    assert tuple(got[k] for k in ("genericName", "specificEpithet", "infraspecificEpithet", "subgenus")) == parts


def test_an_attribute_no_longer_offered_is_still_exported(session, specimens):
    term = AnnotationTerm(kind="data_attribute", name="length", allow_specimen=1)
    session.add(term)
    session.flush()
    session.add(Annotation(collection_object_id=specimens["plain"], term_id=term.id, term_kind="data_attribute",
                           value="6"))
    term.allow_specimen = 0
    session.flush()
    assert "length" in {c.name for c in te.ready_made(session, "Everything")}


def test_the_overview_counts_every_object_at_its_first_step(session, specimens):
    before = te.privacy_steps(session)
    assert (before["collector"], before["taxon"], before["unasked"]) == (1, 0, 1)
    session.query(Taxon).filter_by(scientific_name="Carabusa menetriesi").one().confidential = 1
    session.get(CollectionObject, specimens["person"]).confidential = 1         # and its collector
    session.get(CollectionObject, specimens["synonym"]).collecting_event.confidential = 1
    session.flush()
    session.expire_all()
    steps = te.privacy_steps(session)
    assert sum(steps.values()) == sum(before.values()) == session.query(CollectionObject).count()
    assert [steps[k] for k in ("collection object", "collecting event", "collector", "taxon", "unasked")] == [1, 1, 0, 1, 1]
    assert steps["besides"] == 0
    selection = te.select(session, None)
    assert (selection.left_out, len(selection.records)) == (3, steps["unasked"] + steps["full"])
    hidden = session.query(Taxon).filter_by(scientific_name="Carabusa menetriesi").one()
    session.add(TaxonDetermination(collection_object_id=specimens["plain"], taxon_id=hidden.id, is_current=0))
    session.flush()
    session.expire_all()
    assert te.privacy_steps(session) == steps | {"besides": 1, "full": steps["full"] - 1}


def test_a_confidential_collector_without_the_name(session, specimens, consent):
    consent.export_confidential_collector = "name_removed"
    session.get(CollectionObject, specimens["person"]).collecting_event.event_remarks = "Con Fidential"
    session.flush()
    fields = ["catalogNumber", "recordedBy", "eventRemarks"]
    selection, rows = _table(session, specimens.values(), fields)
    row = next(r for r in rows if r["catalogNumber"] == "TE-3")
    assert (row["recordedBy"], row["eventRemarks"]) == ("", "Con Fidential")            # only recordedBy
    assert (selection.left_out, selection.nameless, selection.confidential) == (0, 2, 0)
    # Switched off by hand: with the name, and marked.
    _, rows = _table(session, specimens.values(), fields, RECORDS)
    row = next(r for r in rows if r["catalogNumber"] == "TE-3")
    assert (row["recordedBy"], row["confidential"]) == ("Con Fidential", "collector")
    # A confidential taxon still keeps it out, and is where the overview counts it.
    assert te.privacy_steps(session)["collector"] == 1
    session.query(Taxon).filter_by(scientific_name="Carabusa auronitens").one().confidential = 1
    session.flush()
    session.expire_all()
    steps = te.privacy_steps(session)
    assert steps["collector"] == 0 and steps["taxon"] == te.select(session, None).left_out


def test_the_records_of_a_permit(session, specimens):
    from app.models import Permit
    from app.services import permits
    permit = Permit(title="Alps", kind=permits.PROJECT, mode=permits.MANUAL, created_at="x", updated_at="x")
    session.add(permit)
    session.flush()
    permits.decide(session, permit.id, [specimens["plain"], specimens["person"]], permits.ADDED)
    session.flush()
    key = f"permit:{permit.id}"
    assert te.sources(session) == {key: "Project: Alps"}
    selection = te.select(session, source=key)
    assert ([r.id for r, _, _ in selection.records], selection.left_out) == ([specimens["plain"]], 1)
    with pytest.raises(ValueError, match="no longer exists"):
        te.select(session, source="loan:99")

    from app.models import CollectionObject
    from app.services.field_occurrence import create_field_occurrence
    plain = session.get(CollectionObject, specimens["plain"])
    seen = create_field_occurrence(session, collecting_event_id=plain.collecting_event_id,
                                   taxon_id=plain.determinations[0].taxon_id)
    permits.add_field_occurrences(session, permit.id, [seen.id])
    assert te.select(session, source=key).not_taken == 1 and te.not_included(0, 1) == ["1 field occurrence not included."]
    assert te.select(session, source=key, observation_ids=None).not_taken == 0 and te.not_included(0, 0) == []
    assert te.not_included(5, 0) == ["5 still to check, not included."]

    twin = Permit(title="Alps", kind=permits.PROJECT, mode=permits.MANUAL, date_from="2026-01-01",
                  created_at="x", updated_at="x")
    session.add(twin)
    session.flush()
    assert te.sources(session) == {key: "Project: Alps", f"permit:{twin.id}": "Project: Alps, 2026-01-01"}


def test_every_column_of_specimen_and_event_can_be_exported():
    """A field added to the database later must not be missing here unnoticed."""
    from sqlalchemy import inspect
    from app.models import CollectingEvent, CollectionObject
    for model in (CollectionObject, CollectingEvent):
        for column in inspect(model).columns:
            term = column.name.removeprefix("dwc:")
            assert term == column.name or term in te.FIELDS or term == "habitatEnriched", term


def test_each_export_has_its_own_privacy(session, specimens, consent):
    """Everything is possible, whatever the settings say."""
    consent.tw_export_nonconsent = "consented_only"
    session.query(Taxon).filter_by(scientific_name="Carabusa menetriesi").one().confidential = 1
    session.flush()
    ids, fields = specimens.values(), ["catalogNumber", "recordedBy"]
    selection, rows = _table(session, ids, fields, te.EVERYTHING)
    names = {r["catalogNumber"]: (r["recordedBy"], r["confidential"]) for r in rows}
    assert len(rows) == len(ids) and names["TE-3"] == ("Con Fidential", "collector")
    assert names["TE-4"][0] and names["TE-4"][1] == ""                                # named without having agreed
    assert (selection.left_out, selection.no_consent, selection.nameless, selection.named_unasked) == (0, 0, 0, 1)
    selection, rows = _table(session, ids, fields, te.Privacy(collectors=te.NAMED, unasked=te.LEFT_OUT))
    assert {r["catalogNumber"]: r["confidential"] for r in rows} == {"TE-1": "", "TE-2": "", "TE-3": "collector"}
    selection, rows = _table(session, ids, fields, te.Privacy(taxa=True, collectors=te.NAME_REMOVED))
    assert (selection.nameless, selection.confidential) == (2, 1)


def test_a_name_that_was_taken_out_may_still_be_in_a_text(session, specimens, consent):
    consent.export_confidential_collector = "name_removed"
    event = {name: session.get(CollectionObject, i).collecting_event for name, i in specimens.items()}
    event["person"].verbatim_label = "Tirol, 5.VI.2024, leg. C. FIDENTIAL"
    event["person"].event_remarks = "Confidentially told"                       # not the name
    event["unasked"].event_remarks = "with Asked, and Ann Holder"
    event["plain"].event_remarks = "Ann Holder"                                 # may be named
    session.flush()
    selection = te.select(session, list(specimens.values()))
    assert selection.nameless == 2 and dict(selection.still_named) == {"verbatimLabel": 1, "eventRemarks": 1}
    assert not te.select(session, list(specimens.values()), privacy=te.EVERYTHING).still_named


def test_the_file_for_taxonworks_says_it_too(session, specimens, monkeypatch):
    from app.services import dwc_export
    monkeypatch.setattr(dwc_export, "get_config", lambda: SimpleNamespace(
        tw_export_nonconsent="name_removed", export_confidential_collector="name_removed"))
    monkeypatch.setattr(dwc_export, "_validate_row", lambda row: [])
    co = session.get(CollectionObject, specimens["person"])
    co.collecting_event.event_remarks, co.collecting_event.verbatim_label = "Fidential, night", "leg. Fidential"
    session.flush()
    result = dwc_export.export_occurrences(session, [co], host="")
    assert result.still_named == (("eventRemarks", 1),)                         # the label is not in this file


@pytest.mark.parametrize("full_name, text, there", [
    ("Karl Müller jun.", "leg. K. Müller", True), ("Maria Lopez Garcia", "leg. LOPEZ", True), ("Maria Lopez Garcia", "Santa Maria", False),
    ("Müller, Karl", "leg. Müller", True), ("Müller, Karl", "Karl’s garden", False), ("K. A. Berg", "Bergen", False), ("Ku", "coll. Ku", True),
    ("Anna von der Au", "von der Alm", False), ("Juan de la Cruz", "Sierra de la Nieves", False), ("Juan de la Cruz", "leg. Cruz", True),
    ("Müller K.", "leg. Müller", True), ("Müller jun.", "leg. Müller", True), ("Müller jun.", "3. jun. 2020", False),
    ("C. Fidential", "2019_Fidential_garden.jpg", True), ("Karl Müller III", "K. Müller", True), ("Amartya Sen", "leg. A. Sen", True),
    ("Karl Le", "leg. Le", True), ("Müller senior", "senior synonym", False), ("Müller II", "Form II", False),
    ("Müller jun", "3. jun. 2020", False), ("Müller jun", "leg. Müller", True),
    ("Jihyun Jun", "leg. Jun", True), ("Amartya Sen jun", "leg. Sen", True), ("Karl Le jr.", "leg. Le", True), ("A. Sen jun.", "3. jun. 2020", False),
    ("Müller K.A.", "leg. Müller", True), ("Müller K.-H.", "leg. Müller", True), ("K.Müller", "leg. Müller", True), ("Dr. Amartya Sen", "leg. Sen", True),
    ("Dr. Karl Müller", "Karl’s garden", False), ("Müller & Schmidt", "leg. Müller", True), ("Müller und Schmidt", "leg. Schmidt", True),
    ("Karl Müller", "Müllerbach", False), ("Müller, Karl", "leg. Karl", False), ("Karl D'Amico", "leg. D'Amico", True), ("Bea O’Brien", "coll. O’Brien", True),
    ("Amartya Kumar Sen", "leg. Sen", True), ("Amartya SEN", "leg. Sen", True), ("Müller Dr.", "leg. Müller", True), ("Karl Müller Dr.", "Dr. Berg", False),
    ("Michael Herr", "leg. Herr", True), ("Karl Le Sen", "leg. Le", True), ("Karl Le Sen", "leg. Sen", True)])
def test_under_which_words_a_collector_is_looked_for(full_name, text, there):
    person = SimpleNamespace(full_name=full_name, confidential=1, consent_approved=0)
    assert bool(record_values.not_to_be_named(SimpleNamespace(collectors=[person])).search(text)) is there


def test_a_name_in_an_attribute_a_remark_or_a_caption(session, specimens, consent):
    from app.models import Annotation, AnnotationTerm, Media, MediaAttachment, StateProvince
    from app.services import media_export
    consent.export_confidential_collector = "name_removed"
    co = session.get(CollectionObject, specimens["person"])
    now = {"created_at": "2026", "updated_at": "2026"}
    term = AnnotationTerm(kind="data_attribute", name="Told by", allow_specimen=1, **now)
    picture = Media(sha256="7" * 64, relative_path="77/7.jpg", category="Image", **now)
    tag = AnnotationTerm(kind="tag", name="ex coll. Fidential", allow_specimen=1, **now)
    named = Media(sha256="8" * 64, relative_path="88/8.jpg", category="Image", creator="C. Fidential", **now)
    session.add_all([term, picture, tag, named])
    session.flush()
    session.add_all([Annotation(term_id=term.id, term_kind="data_attribute", value="C. Fidential", collection_object_id=co.id, **now),
                     Annotation(term_id=tag.id, term_kind="tag", collection_object_id=co.id, **now),
                     MediaAttachment(media_id=named.id, collection_object_id=co.id, **now),
                     MediaAttachment(media_id=picture.id, collection_object_id=co.id, caption="Fidential with net", **now)])
    co.determinations[0].identification_remarks = "seen by Fidential"
    session.flush()
    session.expire_all()
    selection = te.select(session, [co.id])
    assert set(selection.still_named) == {f"attribute:{term.id}", "identificationRemarks", "tags"}
    def named(*fields) -> int:
        names = file_names.Names(tuple(file_names.Piece("field", f) for f in fields or ("catalogNumber",)))
        return media_export.named_in_text(media_export.plan(media_export.gather(session, [co.id]), names, ["Image"]))
    assert named() == 2
    co.collecting_event.verbatim_locality = "Garten Fidential"                  # not in the list, only in some file names
    co.collecting_event.locality = co.collecting_event.municipality = None
    state = StateProvince(name="Nameless State", **now)                        # without one, the place would be the verbatim text
    session.add(state)
    session.flush()
    co.collecting_event.state_province_id = state.id
    session.query(MediaAttachment).filter_by(media_id=picture.id).one().caption = None
    session.flush()
    session.expire_all()
    assert (named(), named("locality")) == (1, 2)
    found = media_export.gather(session, [co.id])
    glued = file_names.Names((file_names.Piece("field", "locality"), file_names.Piece("text", "foto")))
    assert media_export.named_in_text(media_export.plan(found, glued, ["Image"])) == 2


def test_the_name_hidden_at_a_host_counts_in_the_row_of_the_object():
    from app.services import media_export as mx
    person = SimpleNamespace(full_name="Karl Müller", confidential=1, consent_approved=0)
    name = record_values.not_to_be_named(SimpleNamespace(collectors=[person]))
    row = mx.Item(path="a.jpg", kind="Image", size=1, of="association", record=("field_occurrence", 1), caption="Müller at the tree",
                  co_id=1, number="A-1", collection="", taxon="", name="", photographer="", licence="", source="", confidential="")
    host = replace(row, of="field_occurrence", hidden_name=name)
    plan = mx.Plan((("a.jpg", (row,)),), (), 0, ((row, host),))
    assert mx.named_in_text(plan) == 1 and mx.named_in_text(replace(plan, every=((row,),))) == 0


@pytest.mark.parametrize("on", ["field_occurrence", "biological_association", "other object"])
@pytest.mark.parametrize("privacy, confidential, files, photographer, said", [
    (te.Privacy(), 0, 1, "", (1, 0, 1)),                                        # not asked: without the name, and said
    (te.Privacy(unasked=te.LEFT_OUT), 0, 0, None, (0, 0, 0)),
    (te.Privacy(unasked=te.NAMED), 0, 1, "Karl Host", (0, 1, 0)),
    (te.Privacy(), "person", 0, None, (0, 0, 0)), (te.Privacy(), "event", 0, None, (0, 0, 0)),
    (te.Privacy(collectors=te.NAMED), "person", 1, "Karl Host", (0, 0, 0)),
    (te.Privacy(records=True, unasked=te.NAMED), "event", 1, "Karl Host", (0, 1, 0))])
def test_the_collector_of_what_an_association_shows(session, specimens, on, privacy, confidential, files, photographer, said):
    """`events.relink_event` leaves a shared host at the other event, and another object has an event of its own."""
    from app.models import BiologicalAssociation, BiologicalRelationship, Media, MediaAttachment
    from app.services import events, media_export
    now = {"created_at": "2026", "updated_at": "2026"}
    co = session.get(CollectionObject, specimens["plain"])
    relation = BiologicalRelationship(name="at the host", **now)
    session.add(relation)
    session.flush()
    who = persons.get_or_create_person(session, full_name="Karl Host")
    who.confidential = int(confidential == "person")
    there = events.create_collecting_event(session, event_date="2024", recorded_by_id=who.id)
    there.confidential = int(confidential == "event")
    if on == "other object":
        other = session.get(CollectionObject, specimens["synonym"])
        other.collecting_event_id = there.id
        link = BiologicalAssociation(subject_collection_object_id=co.id, object_collection_object_id=other.id,
                                     biological_relationship_id=relation.id, **now)
        session.add(link)
    else:
        link = biological.save_association_as_field_occurrence(
            session, collection_object_id=co.id, biological_relationship_id=relation.id, taxon_id=session.query(Taxon).first().id)
        link.object_field_occurrence.collecting_event_id = there.id
    picture = Media(sha256="6" * 64, relative_path="66/6.jpg", category="Image", creator="Karl Host", **now)
    session.add(picture)
    session.flush()
    at = {"field_occurrence_id": link.object_field_occurrence_id} if on == "field_occurrence" else {"biological_association_id": link.id}
    session.add(MediaAttachment(media_id=picture.id, caption="Host at the tree", **at, **now))
    session.flush()
    session.expire_all()
    found = media_export.gather(session, [co.id], privacy=privacy)
    assert [i.photographer for i in found.items] == [photographer] * files and len(found.left_files) == 1 - files
    plan = media_export.plan(found, file_names.USUAL, ["Image"], ["association"])
    assert (len(found.unnamed), len(found.named_unasked), media_export.named_in_text(plan)) == said
    assert all(bool(i.confidential) == bool(confidential) for i in found.items)
