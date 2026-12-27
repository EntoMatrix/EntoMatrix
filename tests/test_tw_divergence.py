"""Pure tests for the per-specimen divergence report (no DB)."""
from app.services.tw_annotation_compare import AnnotationCompareResult, AnnotationFinding
from app.services.tw_association_compare import (
    AssociationAnnotationFinding, AssociationCompareResult, AssociationRow)
from app.services.tw_compare import (
    CompareResult, DivergedRow, DuplicateGroup, LeakedRow, edit_url, split_field_diff)
from app.services.tw_divergence import STATES, build_divergence_report
from app.services.tw_media_compare import LocalOnlyMedia, MediaCompareResult, SpecimenMediaGap


def _cmp(**kw):
    base = dict(checked_count=0, eligible_count=0, ineligible_count=0, synced=(),
                not_on_tw=(), diverged=(), duplicates=(), leaked=())
    base.update(kw)
    return CompareResult(**base)


def _assoc(**kw):
    base = dict(checked_specimens=0, confirmed_count=0, confirmed_with_notes=(), to_add=(),
                only_on_tw=(), host_differs=(), cant_compare=(), annotation_findings=(),
                unverified_terms=(), not_on_tw_count=0, numberless_count=0,
                taxon_subject_count=0, ambiguous_catalog_numbers=())
    base.update(kw)
    return AssociationCompareResult(**base)


def _row(cn, rel="collected from", host="Picea abies", **kw):
    return AssociationRow(cn, 900, rel, host, "taxon", **kw)


def _ids(*cns):
    return {c: i for i, c in enumerate(cns, 1)}


_UNSET = object()


def _build(cmp, ids, annotations=_UNSET, associations=_UNSET, media=_UNSET, failed=None):
    # Every sub-check ran and found nothing unless a test says otherwise (a None result
    # is only legal for a kind in `failed`, final review #4).
    if annotations is _UNSET:
        annotations = AnnotationCompareResult(0, (), ())
    if associations is _UNSET:
        associations = _assoc()
    if media is _UNSET:
        media = MediaCompareResult(0, 0, 0, (), 0)
    return build_divergence_report(
        local_ids=ids, tw_ids={c: 1000 + i for c, i in ids.items()}, compare=cmp,
        annotations=annotations, associations=associations, media=media,
        failed=failed or {})


def test_split_field_diff():
    assert split_field_diff("sex: local='' vs TW='Adult'") == ("sex", "", "Adult")
    assert split_field_diff("odd") is None


def test_curculionoidea_example():
    cns = ["JJPC-00021", "JJPC-00042", "JJPC-00102", "JJPC-00103",
           "JJPC-00545", "JJPC-00546", "JJPC-00547"]
    cmp = _cmp(synced=tuple(c for c in cns if c != "JJPC-00102"),
               diverged=(DivergedRow("JJPC-00102", 5, ("sex: local='' vs TW='Adult'",)),))
    assoc = _assoc(to_add=tuple(_row(c) for c in
                                ("JJPC-00021", "JJPC-00042", "JJPC-00545", "JJPC-00546")))
    r = _build(cmp, _ids(*cns), associations=assoc)
    assert r.count("diverged") == 5
    assert r.count("synced") == 2
    assert r.catalog_numbers("synced") == ("JJPC-00103", "JJPC-00547")
    s = next(s for s in r.specimens if s.catalog_number == "JJPC-00102")
    assert s.problems[0].text == "sex — here: (empty) · TaxonWorks: Adult"


def test_states_partition_on_tw_population():
    cmp = _cmp(synced=("A", "B"), diverged=(DivergedRow("C", 3, ("x: local='a' vs TW='b'",)),),
               on_tw_not_compared=("D",),
               leaked=(LeakedRow("E", 5, ("confidential",)),),
               duplicates=(DuplicateGroup("F", (6, 7), ("X", "")),))
    r = _build(cmp, _ids("A", "B", "C", "D", "E", "F"))
    assert sum(r.count(s) for s in STATES) == 6 == len(r.specimens)
    seen = [c for s in STATES for c in r.catalog_numbers(s)]
    assert len(seen) == len(set(seen)) == 6


def test_failed_kind_blocks_synced():
    cmp = _cmp(synced=("A", "B"), diverged=(DivergedRow("C", 3, ("x: local='a' vs TW='b'",)),))
    r = _build(cmp, _ids("A", "B", "C"), failed={"association": "TaxonWorks did not answer"})
    assert r.count("synced") == 0
    assert r.catalog_numbers("not_fully_checked") == ("A", "B")
    assert r.catalog_numbers("diverged") == ("C",)
    assert r.failed == (("Associations", "TaxonWorks did not answer"),)


def test_out_of_scope_findings_dropped():
    cmp = _cmp(synced=("A",))
    ann = AnnotationCompareResult(1, (AnnotationFinding(
        "Z", 9, "specimen", "tag", "missing_on_tw", "t"),), ())
    gap = SpecimenMediaGap("Z", 99, 9, "http://x", (LocalOnlyMedia(1, "a.jpg", "habitus", "p"),))
    media = MediaCompareResult(1, 1, 0, (gap,), 0)
    r = _build(cmp, _ids("A"), annotations=ann, media=media)
    assert [s.catalog_number for s in r.specimens] == ["A"]
    assert r.count("synced") == 1 and r.media_gaps == {}


def test_leaked_with_association_counts_once_listed_twice():
    cmp = _cmp(leaked=(LeakedRow("A", 5, ("confidential",), privacy=True),))
    r = _build(cmp, _ids("A"), associations=_assoc(to_add=(_row("A"),)))
    assert r.specimens[0].state == "leaked"
    assert [s.catalog_number for s in r.under("leaked")] == ["A"]
    assert [s.catalog_number for s in r.under("association")] == ["A"]
    assert r.count("leaked") == 1 and r.count("diverged") == 0


def test_duplicate_is_diverged_with_one_link_per_record():
    cmp = _cmp(synced=("A",), duplicates=(DuplicateGroup("A", (6, 7), ("X", "")),))
    r = _build(cmp, _ids("A"))
    s = r.specimens[0]
    assert s.state == "diverged" and s.tw_object_id is None
    dups = [p for p in s.problems if p.kind == "duplicate"]
    assert [p.tw_url for p in dups] == [edit_url(6), edit_url(7)]
    assert [p.text for p in dups] == ["TaxonWorks record 6 (X)",
                                      "TaxonWorks record 7 (no namespace)"]


def test_not_compared_and_cant_compare_are_not_fully_checked():
    cmp = _cmp(synced=("B",), on_tw_not_compared=("A",))
    assoc = _assoc(cant_compare=(_row("B", reason="relationship not linked"),))
    r = _build(cmp, _ids("A", "B"), associations=assoc)
    assert r.catalog_numbers("not_fully_checked") == ("A", "B")
    assert r.specimens[0].problems[0].text == \
        "fields not compared — TaxonWorks returned no field values"
    assert r.specimens[1].problems[0].text == \
        "association not compared: collected from → Picea abies — relationship not linked"


def test_confirmed_note_stays_synced():
    cmp = _cmp(synced=("A",))
    assoc = _assoc(confirmed_with_notes=(_row("A", notes=("identified with qualifier 'cf.'",)),))
    r = _build(cmp, _ids("A"), associations=assoc)
    assert r.specimens[0].state == "synced"
    assert [p.kind for p in r.specimens[0].problems] == ["confirmed_note"]


def test_leaked_privacy_first():
    cmp = _cmp(leaked=(LeakedRow("A", 1, ("uncertain",), privacy=False),
                       LeakedRow("B", 2, ("confidential",), privacy=True)))
    r = _build(cmp, _ids("A", "B"))
    assert [s.catalog_number for s in r.under("leaked")] == ["B", "A"]


def test_annotation_media_and_host_texts():
    cmp = _cmp(synced=("A",))
    ann = AnnotationCompareResult(1, (AnnotationFinding(
        "A", 9, "event", "data_attribute", "value_differs", "Habitat", "x", "y"),), ())
    assoc = _assoc(host_differs=(_row("A", host="P", tw_host="Q", reason="r"),),
                   annotation_findings=(AssociationAnnotationFinding("A", 9, "c → P",
                       AnnotationFinding("A", 8, "association", "tag", "only_on_tw", "T")),))
    gap = SpecimenMediaGap("A", 1, 9, "http://x", (
        LocalOnlyMedia(1, "a.jpg", "h", "p"), LocalOnlyMedia(2, None, "h", "p", True)))
    r = _build(cmp, _ids("A"), annotations=ann, associations=assoc,
               media=MediaCompareResult(1, 1, 0, (gap,), 0))
    texts = {p.text for p in r.specimens[0].problems}
    assert "event data attribute Habitat: value differs — here: x · TaxonWorks: y" in texts
    assert "association c → P tag T: only on TaxonWorks" in texts
    assert "host differs: collected from → here P, TaxonWorks Q (r)" in texts
    assert "1 file(s) not on TaxonWorks: a.jpg" in texts
    assert "recorded but missing on disk: file 2" in texts
    assert r.media_gaps["A"] is gap


def test_notes_carry_not_compared_facts():
    ann = AnnotationCompareResult(0, (), ("t1", "t2"))
    assoc = _assoc(unverified_terms=("t2", "t3"), not_on_tw_count=2)
    media = MediaCompareResult(0, 0, 0, (), 3)
    r = _build(_cmp(), {}, annotations=ann, associations=assoc, media=media)
    joined = "\n".join(r.notes)
    assert "t1, t2, t3" in joined
    assert "3 file(s) on TaxonWorks" in joined
    assert "2 association(s) on collection objects not on TaxonWorks yet" in joined


def test_notes_state_ambiguous_catalog_numbers():
    ann = AnnotationCompareResult(0, (), (), ("A", "OUT"))
    assoc = _assoc(ambiguous_catalog_numbers=("A", "B"))
    media = MediaCompareResult(0, 0, 0, (), 0, ("OUT",))
    r = _build(_cmp(synced=("A", "B")), _ids("A", "B"),
               annotations=ann, associations=assoc, media=media)
    assert r.notes == ("Not compared — catalog number held by more than one TaxonWorks "
                       "record (tags, data attributes, associations and media): A, B",)


def test_association_rows_carry_their_tags_and_notes():
    # Final review #2: a to-add / only-on-TW / host-differs row's tags, data attributes
    # and notes are listed with it, never dropped.
    cmp = _cmp(synced=("A",))
    assoc = _assoc(
        to_add=(_row("A", annotations=("tag Reared",), notes=("subgenus only",)),),
        only_on_tw=(_row("A", host="Q", annotations=("data attribute Count: 3",)),),
        host_differs=(_row("A", host="P", tw_host="R", notes=("n2",)),))
    r = _build(cmp, _ids("A"), associations=assoc)
    texts = [p.text for p in r.specimens[0].problems if p.kind == "association"]
    assert texts == [
        "missing on TaxonWorks: collected from → Picea abies",
        "  with tag Reared",
        "  note: subgenus only",
        "only on TaxonWorks: collected from → Q",
        "  with data attribute Count: 3",
        "host differs: collected from → here P, TaxonWorks R",
        "  note: n2",
    ]


def test_collection_wide_notes_say_so():
    # Final review #3: these counts are not restricted by the taxon scope.
    assoc = _assoc(not_on_tw_count=2, numberless_count=1, taxon_subject_count=4)
    media = MediaCompareResult(0, 0, 0, (), 3)
    r = _build(_cmp(), {}, associations=assoc, media=media,
               annotations=AnnotationCompareResult(0, (), ()))
    assert len(r.notes) == 4
    assert all(n.endswith("(whole collection).") for n in r.notes)


def test_missing_result_without_failure_is_refused():
    # Final review #4: a None result for a kind that did not fail would read as Synced.
    import pytest
    ann = AnnotationCompareResult(0, (), ())
    assoc = _assoc()
    media = MediaCompareResult(0, 0, 0, (), 0)
    full = dict(annotations=ann, associations=assoc, media=media)
    for kind in ("annotation", "association", "media"):
        kw = dict(full, **{f"{kind}s" if kind != "media" else "media": None})
        with pytest.raises(ValueError, match=kind):
            build_divergence_report(local_ids=_ids("A"), tw_ids={}, compare=_cmp(synced=("A",)),
                                    failed={}, **kw)
        r = build_divergence_report(local_ids=_ids("A"), tw_ids={},
                                    compare=_cmp(synced=("A",)), failed={kind: "down"}, **kw)
        assert r.count("not_fully_checked") == 1


def test_catalog_number_missing_from_local_ids_is_kept():
    # Final review #6: a specimen the compare saw but the first session did not is
    # rendered as "no longer in the local database" — never dropped, never a crash.
    r = _build(_cmp(synced=("A", "B")), _ids("A"))
    b = next(s for s in r.specimens if s.catalog_number == "B")
    assert b.collection_object_id is None
    assert [s.catalog_number for s in r.specimens] == ["A", "B"]


def test_leaked_reason_line_names_its_cause():
    cmp = _cmp(leaked=(LeakedRow("A", 1, ("uncertain",), privacy=False),
                       LeakedRow("B", 2, ("confidential",), privacy=True)))
    r = _build(cmp, _ids("A", "B"))
    by = {s.catalog_number: s.problems[0].text for s in r.specimens}
    assert by["A"].startswith("no longer eligible")
    assert by["B"].startswith("confidential")
