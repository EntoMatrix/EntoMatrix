"""New synonymies and classifications in TaxonWorks (#185)."""
import asyncio

import pytest

import app.services.taxa as taxa
import app.services.taxonworks as tw
import app.services.tw_taxonomy_compare as C
from app.models import Taxon, TaxonomyFinding

NOW = "2026-01-01T00:00:00"


def _row(id, name, rank, parent, author=None, *, valid=None, original=None, code="iczn", **more):
    return {"id": id, "cached": name, "name": name.split()[-1].strip("()"), "rank": rank, "parent_id": parent,
            "cached_author_year": author, "cached_is_valid": valid is None,
            "cached_valid_taxon_name_id": valid or id, "cached_original_combination": original,
            "nomenclatural_code": code, **more}


TW = {r["id"]: r for r in (
    _row(1, "Curculionidae", "family", None),
    _row(2, "Entiminae", "subfamily", 1),
    _row(3, "Otiorhynchini", "tribe", 2),
    _row(4, "Otiorhynchus", "genus", 3, "Germar, 1822"),
    _row(5, "Otiorhynchus (Arammichnus)", "subgenus", 4, "Gozis, 1882"),
    _row(6, "Otiorhynchus (Arammichnus) hystrix", "species", 5, "Gyllenhal, 1834"),
    _row(7, "Otiorhynchus (Arammichnus) mandibularis", "species", 5, "Redtenbacher, 1842", valid=6,
         _relation="subjective synonym of", _sources=["Korotyaev 2007"]),
    _row(8, "Orchestes", "genus", 1, "Illiger, 1798"),
    _row(9, "Orchestes testaceus", "species", 8, "(Müller, 1776)", original="Curculio testaceus"),
    _row(11, "Otiorhynchus (Otiorhynchus)", "subgenus", 4, "Germar, 1822"),
    _row(10, "Notiophilus", "genus", 1, "Schönherr, 1835"),
)}


class World:
    """Our names, by short writing: world("species", "Genus", "epithet", author)."""
    def __init__(self, session):
        self.s = session
        self.ids = {}
        root = session.query(Taxon).filter_by(scientific_name="Animalia").first()
        if root is None:
            taxa.seed_root_taxa(session)
            root = session.query(Taxon).filter_by(scientific_name="Animalia").one()
        self.ids[None] = root.id

    def add(self, rank, parent, element, author=None, accepted=None, otu=None):
        t = taxa.create_taxon_direct(
            self.s, name_element=element, taxon_rank=rank, scientific_name_authorship=author,
            parent_name_usage_id=self.ids[parent], nomenclatural_code="ICZN",
            accepted_name_usage_id=self.ids[accepted] if accepted else None, taxonworks_otu_id=otu)
        self.ids[t.scientific_name] = t.id
        return t

    def names(self):
        return {t.id: C.LocalName(t.id, t.scientific_name, t.name_element, t.taxon_rank, t.nomenclatural_code,
                                  t.scientific_name_authorship, t.parent_name_usage_id,
                                  t.accepted_name_usage_id, t.taxonworks_otu_id)
                for t in self.s.query(Taxon).filter(Taxon.id.in_(self.ids.values()))
                if t.parent_name_usage_id}

    def found(self):
        names = self.names()
        match = {}
        for n in names.values():
            hit = C._choose(n, TW.values())
            if isinstance(hit, dict):
                match[n.id] = hit
        name_of = {n.id: n.name for n in names.values()}
        return {name_of[f.taxon_id]: f for f in C.compare(names, C.Fetched(match, dict(TW)))}


@pytest.fixture
def world(session):
    w = World(session)
    w.add("family", None, "Curculionidae")
    w.add("genus", "Curculionidae", "Otiorhynchus", "Germar, 1822")
    w.add("subgenus", "Otiorhynchus", "Arammichnus", "Gozis, 1882")
    return w


def test_a_rank_or_subgenus_only_taxonworks_has_is_no_difference(world):
    world.add("species", "Otiorhynchus", "hystrix", "Gyllenhal, 1834")
    assert world.found() == {}


def test_a_new_synonymy_with_relationship_and_source(world):
    world.add("species", "Otiorhynchus (Arammichnus)", "mandibularis", "Redtenbacher, 1842")
    found = world.found()["Otiorhynchus (Arammichnus) mandibularis"]
    assert found.kind == "synonymy"
    assert found.payload["valid"]["name"] == "Otiorhynchus (Arammichnus) hystrix"
    assert (found.payload["relation"], found.payload["sources"]) == ("subjective synonym of", ["Korotyaev 2007"])


def test_a_synonymy_we_already_have_is_no_difference(world):
    world.add("species", "Otiorhynchus", "hystrix", "Gyllenhal, 1834")
    world.add("species", "Otiorhynchus", "mandibularis", accepted="Otiorhynchus hystrix")
    assert world.found() == {}


def test_our_synonym_that_is_valid_there(world):
    world.add("species", "Otiorhynchus", "mandibularis")
    world.add("species", "Otiorhynchus", "hystrix", accepted="Otiorhynchus mandibularis")
    found = world.found()
    assert found["Otiorhynchus hystrix"].signature == "valid"
    assert found["Otiorhynchus mandibularis"].payload["valid"]["tw_id"] == 6


def test_a_species_in_another_genus_is_a_synonymy_not_a_classification(world):
    world.add("genus", "Curculionidae", "Curculio", "Linnaeus, 1758")
    world.add("species", "Curculio", "testaceus", "Müller, 1776")
    found = world.found()["Curculio testaceus"]
    assert (found.kind, found.payload["relation"]) == ("synonymy", "original combination of")
    assert found.payload["valid"]["name"] == "Orchestes testaceus"


def test_another_parent_of_the_same_rank_is_a_new_classification(world):
    world.add("subgenus", "Otiorhynchus", "Otiorhynchus")
    world.add("species", "Otiorhynchus (Otiorhynchus)", "hystrix", "Gyllenhal, 1834")
    found = world.found()
    assert found["Otiorhynchus (Otiorhynchus) hystrix"].kind == "classification"
    assert found["Otiorhynchus (Otiorhynchus) hystrix"].payload["parent"]["name"] == "Otiorhynchus (Arammichnus)"
    assert "Otiorhynchus (Otiorhynchus)" not in found


def test_subgenera_of_one_genus_are_different_names(world):
    world.add("subgenus", "Otiorhynchus", "Nihus")
    assert world.found()["Otiorhynchus (Nihus)"].signature == "missing"


def test_a_homonym_by_another_author_is_not_our_name(world):
    world.add("genus", "Curculionidae", "Notiophilus", "Duméril, 1805")
    assert world.found()["Notiophilus"].kind == "unknown"


@pytest.mark.parametrize("ours, theirs, other", [
    ("Müller, 1776", "(O.F. Müller, 1776)", False), ("Duméril, 1805", "Dumeril, 1806", False),
    ("Fabricius, 1792", "Schönherr, 1835", True), (None, "Schönherr, 1835", False), ("L.", "L.", False), ("L.", "Linnaeus", False),
    ("Mill.", "Miller", False), ("Schönh., 1826", "Schoenherr, 1834", False), ("Mill.", "Linnaeus", True)])
def test_other_author(ours, theirs, other):
    assert C._other_author(ours, theirs) is other


def _saved(world):
    C.save_result(world.s, list(world.found().values()), host=tw.configured_host(), name_count=3)
    return {f.taxon_id: f for f in C.open_findings(world.s)}


def test_following_a_synonymy_swaps_the_two_names(world):
    a = world.add("species", "Otiorhynchus", "mandibularis")
    b = world.add("species", "Otiorhynchus", "hystrix", accepted="Otiorhynchus mandibularis")
    found = _saved(world)
    C.apply_synonymy(world.s, found[a.id], None, otu_ids_trusted=True)
    assert (a.accepted_name_usage_id, b.accepted_name_usage_id) == (b.id, None)
    assert C.open_findings(world.s) == []           # the other one is settled with it


def test_a_missing_valid_name_is_never_invented(world):
    world.add("species", "Otiorhynchus", "mandibularis")
    (f,) = _saved(world).values()
    with pytest.raises(ValueError, match="fetched from TaxonWorks first"):
        C.apply_synonymy(world.s, f, None, otu_ids_trusted=True)


@pytest.mark.parametrize("trusted", [True, False])
def test_the_moved_name_takes_the_otu_id_along(world, trusted):
    world.add("genus", "Curculionidae", "Curculio", "Linnaeus, 1758")
    old = world.add("species", "Curculio", "testaceus", "Müller, 1776", otu=77)
    f = _saved(world)[old.id]
    C.apply_synonymy(world.s, f, {
        "id": 9, "name": "testaceus", "rank": "species", "cached_author_year": "(Müller, 1776)",
        "nomenclatural_code": "iczn", "family": "Curculionidae", "genus": "Orchestes", "_otu_id": 77}, otu_ids_trusted=trusted)
    new = world.s.get(Taxon, old.accepted_name_usage_id)
    assert (new.scientific_name, new.taxonworks_otu_id, old.taxonworks_otu_id) == ("Orchestes testaceus", 77, None)
    assert old.scientific_name == "Curculio testaceus"


def test_following_a_classification_changes_the_parent(world):
    world.add("subgenus", "Otiorhynchus", "Otiorhynchus")
    t = world.add("species", "Otiorhynchus (Otiorhynchus)", "hystrix", "Gyllenhal, 1834")
    C.apply_classification(world.s, _saved(world)[t.id], None, otu_ids_trusted=True)
    assert t.scientific_name == "Otiorhynchus (Arammichnus) hystrix"


def test_keep_mine_holds_until_taxonworks_says_something_else(world):
    t = world.add("species", "Otiorhynchus", "mandibularis")
    C.keep_mine(world.s, _saved(world)[t.id])
    assert t.id not in _saved(world)
    assert [f.taxon_id for f in C.open_findings(world.s, kept=True)] == [t.id]
    f = world.found()["Otiorhynchus mandibularis"]
    C.save_result(world.s, [C.Found(t.id, "synonymy", "valid:99:Other", f.payload)], host=tw.configured_host(), name_count=3)
    assert [f.taxon_id for f in C.open_findings(world.s)] == [t.id]


def _target(**more):
    return {"id": 6, "name": "hystrix", "rank": "species", "cached_author_year": "Gyllenhal, 1834",
            "nomenclatural_code": "iczn", "family": "Curculionidae", "genus": "Otiorhynchus",
            "subgenus": "Arammichnus", "_otu_id": 512, **more}


@pytest.mark.parametrize("trusted", [True, False])
def test_an_otu_id_of_another_server_links_nothing(world, trusted):
    """512 is a weevil there and something else here: never its synonym."""
    t = world.add("species", "Otiorhynchus", "mandibularis")
    other = world.add("species", "Otiorhynchus", "armadillo", otu=512)
    f = _saved(world)[t.id]
    if trusted:
        with pytest.raises(ValueError, match="Your taxonomy has Otiorhynchus armadillo"):
            C.apply_synonymy(world.s, f, _target(), otu_ids_trusted=True)
        return
    C.apply_synonymy(world.s, f, _target(), otu_ids_trusted=False)
    new = world.s.get(Taxon, t.accepted_name_usage_id)
    assert (new.scientific_name, new.taxonworks_otu_id, other.taxonworks_otu_id) == (
        "Otiorhynchus (Arammichnus) hystrix", None, 512)


def test_an_ending_adapted_to_the_genus_is_the_same_name(world):
    """TaxonWorks: element "testaceus", shown as "Aba testacea"."""
    row = _row(20, "Aba testacea", "species", 1, "(Müller, 1776)", original="Curculio testaceus") | {
        "name": "testaceus"}
    world.add("genus", "Curculionidae", "Curculio", "Linnaeus, 1758")
    old = world.add("species", "Curculio", "testaceus", "Müller, 1776")
    names = world.names()
    found = C.compare(names, C.Fetched({old.id: row}, {**TW, 20: row}))
    C.save_result(world.s, [f for f in found if f.kind == "synonymy"], host=tw.configured_host(), name_count=1)
    (seen,) = C.open_findings(world.s)
    C.apply_synonymy(world.s, seen, {
        "id": 20, "name": "testaceus", "rank": "species", "cached_author_year": "(Müller, 1776)",
        "nomenclatural_code": "iczn", "family": "Curculionidae", "genus": "Aba"}, otu_ids_trusted=True)
    new = world.s.get(Taxon, old.accepted_name_usage_id)
    assert new.scientific_name == "Aba testaceus"
    world.ids["Aba testaceus"] = new.id
    names = world.names()
    assert C._choose(names[new.id], [row]) == row           # found again, and nothing left to say
    assert not [f for f in C.compare(names, C.Fetched({old.id: row, new.id: row}, {**TW, 20: row}))
                if f.taxon_id in (old.id, new.id) and f.kind == "synonymy"]


def test_a_botanical_subgenus_and_its_brackets():
    assert C._same_spelling("Taraxacum subg. Palustria", "Palustria", "subgenus",
                            "Taraxacum (Palustria)", "Palustria")
    assert not C._same_spelling("Taraxacum subg. Palustria", "Palustria", "subgenus",
                                "Taraxacum (Ruderalia)", "Ruderalia")
    assert C._same_spelling("Quercus robur subsp. robur", "robur", "subspecies", "Quercus robur robur", "robur")


def test_an_entry_stored_by_the_first_version_can_be_reviewed(world):
    import json
    world.add("species", "Otiorhynchus", "hystrix")
    t = world.add("species", "Otiorhynchus", "mandibularis")
    _saved(world)
    f = world.s.query(TaxonomyFinding).filter_by(taxon_id=t.id).one()
    payload = json.loads(f.payload)
    del payload["valid"]["code"], payload["valid"]["element"]
    f.payload = json.dumps(payload)
    world.s.flush()
    (seen,) = C.open_findings(world.s)
    assert C.local_name_for(world.s, seen.payload["valid"]).scientific_name == "Otiorhynchus hystrix"


def test_a_local_homonym_is_not_the_name(world):
    t = world.add("genus", "Curculionidae", "Notiophilus", "Duméril, 1805")
    assert C.local_name_for(world.s, C._brief(TW[10])) is None
    assert C.local_name_for(world.s, {**C._brief(TW[10]), "authorship": "Duméril, 1805"}) is t
    assert C.local_name_for(world.s, {**C._brief(TW[10]), "authorship": None, "code": "ICN"}) is None


def test_a_review_left_open_never_hits_another_name(world):
    a = world.add("species", "Otiorhynchus", "mandibularis")
    b = world.add("species", "Otiorhynchus", "hystrix")
    seen = _saved(world)[a.id]
    C.save_result(world.s, [C.Found(b.id, "synonymy", "valid", {"valid": None})],
                  host=tw.configured_host(), name_count=3)
    for call in (lambda: C.keep_mine(world.s, seen),
                 lambda: C.apply_synonymy(world.s, seen, None, otu_ids_trusted=True)):
        with pytest.raises(ValueError, match="out of date"):
            call()


def test_what_another_server_said_is_not_followed(world):
    a = world.add("species", "Otiorhynchus", "mandibularis")
    seen = _saved(world)[a.id]
    C.last_compared(world.s).host = "elsewhere.org"
    with pytest.raises(ValueError, match="another TaxonWorks server"):
        C.keep_mine(world.s, seen)


@pytest.mark.parametrize("now", [None, {"cached": "Otiorhynchus (Arammichnus) hystrix", "cached_is_valid": False},
                                 {"cached": "Other hystrix", "cached_is_valid": True}])
def test_a_name_changed_since_the_comparison_is_refused(monkeypatch, now):
    async def full(_id):
        return now

    async def otu(_id):
        return 1
    monkeypatch.setattr(tw, "fetch_full_classification", full)
    monkeypatch.setattr(tw, "fetch_otu_id_for_taxon_name", otu)
    with pytest.raises(ValueError, match="Compare again"):
        asyncio.run(C.fetch_target(C._brief(TW[6])))


def test_no_token_in_the_message_when_the_otu_lookup_fails(monkeypatch):
    import httpx

    async def full(_id):
        return {"cached": TW[6]["cached"], "cached_is_valid": True}

    async def otu(_id):
        request = httpx.Request("GET", "https://x.org/otus?project_token=SECRET")
        raise httpx.HTTPStatusError("for url 'https://x.org/otus?project_token=SECRET'", request=request,
                                    response=httpx.Response(502, request=request))
    monkeypatch.setattr(tw, "fetch_full_classification", full)
    monkeypatch.setattr(tw, "fetch_otu_id_for_taxon_name", otu)
    with pytest.raises(tw.TaxonWorksUnreachable) as exc:
        asyncio.run(C.fetch_target(C._brief(TW[6])))
    assert "SECRET" not in str(exc.value)


def test_a_change_by_hand_settles_the_finding(world):
    a = world.add("species", "Otiorhynchus", "mandibularis")
    b = world.add("species", "Otiorhynchus", "hystrix")
    assert a.id in _saved(world)
    taxa.synonymize(world.s, name_id=a.id, accepted_id=b.id)
    assert C.open_findings(world.s) == []


def test_moving_the_name_by_hand_settles_it_too(world):
    world.add("genus", "Curculionidae", "Orchestes", "Illiger, 1798")
    world.add("genus", "Curculionidae", "Curculio", "Linnaeus, 1758")
    t = world.add("species", "Curculio", "testaceus", "Müller, 1776")
    assert t.id in _saved(world)
    taxa.reparent(world.s, taxon_id=t.id, new_parent_id=world.ids["Orchestes"])
    assert t.id not in {f.taxon_id for f in C.open_findings(world.s)}


def test_a_valid_name_is_never_put_below_a_synonym(world):
    world.add("subgenus", "Otiorhynchus", "Otiorhynchus")
    t = world.add("species", "Otiorhynchus (Otiorhynchus)", "hystrix", "Gyllenhal, 1834")
    f = _saved(world)[t.id]
    taxa.synonymize(world.s, name_id=world.ids["Otiorhynchus (Arammichnus)"],
                    accepted_id=world.ids["Otiorhynchus (Otiorhynchus)"])
    with pytest.raises(ValueError, match="is a synonym of"):
        C.apply_classification(world.s, f, None, otu_ids_trusted=True)
    assert t.scientific_name == "Otiorhynchus (Otiorhynchus) hystrix"


def test_merging_names_with_a_finding_each(world):
    a = world.add("species", "Otiorhynchus", "mandibularis")
    b = world.add("species", "Otiorhynchus (Arammichnus)", "mandibularis")
    assert set(_saved(world)) >= {a.id, b.id}
    taxa.merge_taxa(world.s, a.id, b.id)
    assert [f.taxon_id for f in world.s.query(TaxonomyFinding).filter_by(kind="synonymy")] == [a.id]


@pytest.mark.parametrize("by_element", [True, False])
def test_fetch_asks_in_batches_and_finds_names_without_the_subgenus(world, monkeypatch, by_element):
    world.add("species", "Otiorhynchus" if by_element else "Otiorhynchus (Arammichnus)", "mandibularis",
              "Redtenbacher, 1842")
    # Not there: its search by the element returns the other mandibularis once more.
    world.add("genus", "Curculionidae", "Curculio")
    world.add("species", "Curculio", "mandibularis")
    asked = []

    async def pages(client, path, params, *, what, check_row, per_page=500):
        asked.append((path, params))
        rows = []
        if path == "/taxon_names" and "taxon_name_id[]" in params:
            rows = [dict(TW[i]) for i in params["taxon_name_id[]"]]
        elif path == "/taxon_names":
            key = "name" if params.get("epithet_only") else "cached"
            rows = [dict(r) for r in TW.values() if r[key] in params["name[]"]]
        elif path == "/taxon_name_relationships":
            rows = [{"id": 5, "subject_taxon_name_id": 7, "object_taxon_name_id": 6,
                     "type": "TaxonNameRelationship::Iczn::Invalidating::Synonym::Subjective",
                     "subject_status_tag": "subjective synonym of"}]
        elif path == "/citations":
            rows = [{"id": 1, "citation_object_id": 5, "citation_object_type": "TaxonNameRelationship",
                     "source": {"cached": "Korotyaev"}}]
        for r in rows:
            check_row(r)
        return rows
    monkeypatch.setattr(tw, "fetch_all_pages", pages)
    monkeypatch.setattr(tw, "require_configured", lambda: None)
    got = asyncio.run(C.fetch(world.names(), otu_ids_trusted=False))
    (f,) = [f for f in C.compare(world.names(), got) if f.kind == "synonymy"]
    assert f.payload["valid"]["name"] == "Otiorhynchus (Arammichnus) hystrix"
    assert (f.payload["relation"], f.payload["sources"]) == ("subjective synonym of", ["Korotyaev"])
    assert len(asked) < 12
