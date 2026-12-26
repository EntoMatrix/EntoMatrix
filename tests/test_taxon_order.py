"""Manual taxon ordering for the checklist (family-and-above), display-only (#40)."""
from app.models import Taxon
from app.models.base import _utcnow
import app.services.taxonomy as tax


def _t(session, name, rank, parent=None):
    t = Taxon(scientific_name=name, taxon_rank=rank, nomenclatural_code="ICZN",
              parent_name_usage_id=(parent.id if parent else None),
              created_at=_utcnow(), updated_at=_utcnow())
    session.add(t); session.flush()
    return t


def _fams(session):
    sf = _t(session, "Curculionoidea", "superfamily")
    a = _t(session, "Anthribidae", "family", sf)
    b = _t(session, "Brentidae", "family", sf)
    c = _t(session, "Curculionidae", "family", sf)
    return sf, a, b, c


def test_default_order_is_alphabetical(session):
    sf, a, b, c = _fams(session)
    sibs = sorted([a, b, c], key=tax.order_key)
    assert [s.scientific_name for s in sibs] == ["Anthribidae", "Brentidae", "Curculionidae"]


def test_move_family_reorders_and_materialises(session):
    sf, a, b, c = _fams(session)
    tax.move_taxa(session, [c.id], -1)        # Curculionidae up → swaps with Brentidae
    session.flush()
    order = [t.scientific_name for t in sorted([a, b, c], key=tax.order_key)]
    assert order == ["Anthribidae", "Curculionidae", "Brentidae"]
    # all siblings now carry an explicit sort_order (materialised)
    assert all(t.sort_order is not None for t in (a, b, c))


def test_move_is_stable_at_ends(session):
    sf, a, b, c = _fams(session)
    tax.move_taxa(session, [a.id], -1)        # already first → no-op
    session.flush()
    order = [t.scientific_name for t in sorted([a, b, c], key=tax.order_key)]
    assert order == ["Anthribidae", "Brentidae", "Curculionidae"]


def test_below_family_is_not_orderable(session):
    sf, a, b, c = _fams(session)
    g1 = _t(session, "Apion", "genus", c)
    g2 = _t(session, "Baris", "genus", c)
    tax.move_taxa(session, [g2.id], -1)       # genus → ignored
    session.flush()
    assert g1.sort_order is None and g2.sort_order is None


def test_tree_respects_manual_order(session):
    sf, a, b, c = _fams(session)
    tax.move_taxa(session, [c.id], -1)
    session.flush()
    tree = tax.build_taxonomy_tree(session)
    # find the superfamily node, read its family children order
    def _find(nodes, name):
        for n in nodes:
            if n["name"] == name:
                return n
            hit = _find(n.get("children", []), name)
            if hit:
                return hit
        return None
    sf_node = _find(tree, "Curculionoidea")
    fams = [c2["name"] for c2 in sf_node["children"]]
    assert fams == ["Anthribidae", "Curculionidae", "Brentidae"]


def _names(*taxa):
    return [t.scientific_name for t in sorted(taxa, key=tax.order_key)]


def test_several_move_together_and_stop_at_the_end(session):
    sf, a, b, c = _fams(session)
    assert tax.move_taxa(session, [b.id, c.id], -1)
    assert _names(a, b, c) == ["Brentidae", "Curculionidae", "Anthribidae"]
    assert not tax.move_taxa(session, [b.id, c.id], -1)         # already first: keep their order
    assert tax.move_taxa(session, [b.id, c.id], 1)
    assert _names(a, b, c) == ["Anthribidae", "Brentidae", "Curculionidae"]


def _rows(nodes):
    for n in nodes:
        yield n
        yield from _rows(n.get("children", []))


def test_boxes_and_back_to_alphabetical(session):
    sf, a, b, c = _fams(session)
    _t(session, "Apion", "genus", b)
    plant = Taxon(scientific_name="Fagaceae", taxon_rank="family", nomenclatural_code="ICN",
                  created_at=_utcnow(), updated_at=_utcnow())
    session.add(plant)
    assert not tax.is_arranged(session)
    tax.move_taxa(session, [c.id], -1)
    rows = list(_rows(tax.build_taxonomy_tree(session, nomenclatural_code="ICZN")))
    assert [(r["name"], r["depth"], r["box"]) for r in rows] == [
        ("Curculionoidea", 0, False), ("Anthribidae", 1, True), ("Curculionidae", 1, True),
        ("Brentidae", 1, True), ("Apion", 2, None)]
    tax.reset_order(session, "ICN")
    assert tax.is_arranged(session, "ICZN") and not tax.is_arranged(session, "ICN")
    tax.reset_order(session, "ICZN")
    assert _names(a, b, c) == ["Anthribidae", "Brentidae", "Curculionidae"] and not tax.is_arranged(session)


def test_open_down_to_a_rank(session):
    sf, a, b, c = _fams(session)
    tribe = _t(session, "Apionini", "tribe", b)
    species = _t(session, "Apion x", "species", _t(session, "Apion", "genus", tribe))
    old = _t(session, "Apion y", "species", species)
    old.accepted_name_usage_id = species.id
    session.flush()
    nodes = tax.build_taxonomy_tree(session)

    def opened(rank):
        keys = tax.open_down_to(nodes, rank)
        return None if keys is None else {r["name"] for r in _rows(nodes) if r["id"] in keys}
    assert opened("order") == set()
    assert opened("family") == {"Curculionoidea"}
    assert opened("genus") == {"Curculionoidea", "Brentidae", "Apionini"}
    assert opened("species") is None                    # everything, synonyms included


def test_every_list_of_names_starts_with_the_highest_rank(session):
    from app.services import explore, taxa
    from app.ui.taxon_search import _highest_rank_first
    from types import SimpleNamespace as Row
    fam = _t(session, "Curculionidae", "family")
    gen = _t(session, "Curculio", "genus", fam)
    _t(session, "Curculio alni", "species", gen)
    sub = _t(session, "Curculioninae", "subfamily", fam)
    old = _t(session, "Curculiolus", "genus", fam)
    old.accepted_name_usage_id = gen.id
    session.flush()

    def names(query):
        found = [r.scientific_name for r in taxa.search_taxa_for_display(session, query)]
        assert [f.label for f in explore.search_facets(session, query) if f.kind == "taxon"] == \
            [n for n in found]
        return found
    by_rank = ["Curculionidae", "Curculioninae", "Curculio", "Curculiolus", "Curculio alni"]
    assert names("curcul") == by_rank
    assert names("Curculio ")[:2] == ["Curculio", "Curculionidae"]          # the very name: Enter takes it
    options = list(tax.checklist_options(session, "ICZN"))
    assert options.index(f"taxon:{fam.id}") < options.index(f"taxon:{sub.id}") < options.index(f"taxon:{gen.id}")
    rows = [Row(name="Curculio alni", rank="Species", bad=False), Row(name="Curculionidae", rank="family", bad=True),
            Row(name="Curculio", rank="genus", bad=False), Row(name="Curculiox", rank="odd", bad=False)]
    assert [r.name for r in _highest_rank_first(rows, "curc", lambda r: r.bad)] == \
        ["Curculio", "Curculio alni", "Curculiox", "Curculionidae"]


def test_the_groups_of_two_kingdoms_never_mix(session):
    fungi, plants = _t(session, "Aafungi", "kingdom"), _t(session, "Zzplantae", "kingdom")
    names = [("Basid", fungi), ("Ascom", fungi), ("Trach", plants), ("Bryo", plants)]
    made = {n: _t(session, n, "phylum", k) for n, k in names}

    def shown():
        session.flush()
        return [n["name"] for n in tax.build_taxonomy_tree(session) if n["name"] in made]
    assert shown() == ["Ascom", "Basid", "Bryo", "Trach"]
    tax.move_taxa(session, [made["Trach"].id], -1)
    assert shown() == ["Ascom", "Basid", "Trach", "Bryo"]
    tax.move_taxa(session, [made["Basid"].id], -1)
    assert shown() == ["Basid", "Ascom", "Trach", "Bryo"]


def test_families_without_a_parent_and_a_genus_beside_families(session):
    x, y = _t(session, "Xidae", "family"), _t(session, "Yidae", "family")
    assert all(n["box"] for n in tax.build_taxonomy_tree(session) if n["name"] in ("Xidae", "Yidae"))
    plant = _t(session, "Xzaceae", "family")                    # between them, but of another code
    plant.nomenclatural_code = "ICN"
    session.flush()
    assert tax.move_taxa(session, [y.id], -1) and _names(x, y) == ["Yidae", "Xidae"]
    assert plant.sort_order is None
    kingdom = _t(session, "Animalia x", "kingdom")
    assert f"taxon:{kingdom.id}" not in tax.checklist_options(session)
    sf, a, b, c = _fams(session)
    genus = _t(session, "Incertus", "genus", sf)
    genus.sort_order = 1
    tax.move_taxa(session, [c.id], -1)
    assert genus.sort_order is None and _names(a, b, c, genus)[-1] == "Incertus"


def test_explore_keeps_the_kingdoms_apart_too(session):
    from app.models import CollectionObject, TaxonDetermination
    from app.services import explore
    from tests.helpers import ensure_repo
    repo = ensure_repo(session, "Doe")
    taxa = []
    for kingdom, names in (("Aafungi", ("Aamyces", "Zzmyces")), ("Zzplantae", ("Aaphyta", "Zzphyta"))):
        k = _t(session, kingdom, "kingdom")
        taxa += [_t(session, n, "phylum", k) for n in names]
    for pair in (taxa[:2], taxa[2:]):
        tax.move_taxa(session, [pair[1].id], -1)
    for i, t in enumerate(taxa):
        co = CollectionObject(catalog_number=f"K-{i}", repository_id=repo, individual_count=1,
                              created_at=_utcnow(), updated_at=_utcnow())
        session.add(co)
        session.flush()
        session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=t.id, is_current=1,
                                       created_at=_utcnow(), updated_at=_utcnow()))
    session.flush()
    assert [sp.label for g in explore.checklist(session) for sp in g.species] == \
        ["Zzmyces", "Aamyces", "Zzphyta", "Aaphyta"]


def test_codes_under_one_parent_do_not_push_each_other(session):
    parent = _t(session, "Mixta", "kingdom")
    a, b, c = (_t(session, n, "phylum", parent) for n in ("Aaphyta", "Bbozoa", "Ccphyta"))
    a.nomenclatural_code = c.nomenclatural_code = "ICN"
    session.flush()
    names = lambda: [r["name"] for r in tax.build_taxonomy_tree(session) if r["name"] in ("Aaphyta", "Bbozoa", "Ccphyta")]  # noqa: E731
    assert names() == ["Aaphyta", "Ccphyta", "Bbozoa"]
    assert tax.move_taxa(session, [c.id], -1) and names() == ["Ccphyta", "Aaphyta", "Bbozoa"]
    assert b.sort_order is None


def test_the_count_and_what_it_opens_agree(session):
    from app.models import CollectionObject, TaxonDetermination
    from app.services import explore
    from tests.helpers import ensure_repo
    repo = ensure_repo(session, "Doe")
    family = _t(session, "Curculionidae", "family")
    here, there = _t(session, "Curculio", "genus", family), _t(session, "Otiorhynchus", "genus", family)
    own, valid = _t(session, "Curculio nucum", "species", here), _t(session, "Otiorhynchus armadillo", "species", there)
    old = _t(session, "Curculio armadillo", "species", here)
    old.accepted_name_usage_id = valid.id
    for i, t in enumerate((own, old, old, valid)):
        co = CollectionObject(catalog_number=f"C-{i}", repository_id=repo, individual_count=1,
                              created_at=_utcnow(), updated_at=_utcnow())
        session.add(co)
        session.flush()
        session.add(TaxonDetermination(collection_object_id=co.id, taxon_id=t.id, is_current=1,
                                       created_at=_utcnow(), updated_at=_utcnow()))
    session.flush()

    def rows(nodes):
        for n in nodes:
            yield n
            yield from rows(n.get("children", ()))
    seen = {}
    for n in rows(tax.build_taxonomy_tree(session)):
        if n["spec_count"]:
            facet = tax.specimens_facet(session, n["id"])
            assert len(explore.query_specimens(session, [{"op": "and", "facets": [facet]}])) == n["spec_count"], n["name"]
            seen[n["name"]] = (n["spec_count"], facet["tag"])
    assert seen["Curculio"] == (1, "Genus, valid names only") and seen["Curculionidae"] == (4, "Family")
    # A live filter: it follows changes, and can be saved as a favorite.
    from app.services import saved_searches
    genus = [{"op": "and", "facets": [tax.specimens_facet(session, f"taxon-{here.id}")]}]
    kept = saved_searches.resolve(session, saved_searches.create(session, "Mine", genus))
    assert kept["stale"] == 0 and saved_searches.apply_groups(kept["groups"]) == genus
    rest = [{"op": "not", "facets": genus[0]["facets"]}]
    assert (len(explore.query_specimens(session, genus)), len(explore.query_specimens(session, rest))) == (1, 3)
    # "Verbatim" too looks for the synonym's very name, not for its valid one.
    for d in session.query(TaxonDetermination):
        d.verbatim_identification = session.get(Taxon, d.taxon_id).scientific_name
    session.flush()
    name = [{"op": "and", "facets": [tax.specimens_facet(session, f"syn-{old.id}")]}]
    assert len(explore.query_specimens(session, name, id_scope=("verbatim",))) == 2
    # Valid again: the saved filter still means that name; the genus counts it and says so no more.
    old.accepted_name_usage_id = None
    session.flush()
    assert len(explore.query_specimens(session, name)) == 2 and len(explore.query_specimens(session, genus)) == 3
    again = saved_searches.resolve_by_id(session, saved_searches.list_searches(session)[0].id)
    assert again["groups"][0]["facets"][0]["tag"] == "Genus"
    old.accepted_name_usage_id = valid.id
    session.flush()
    session.query(TaxonDetermination).filter_by(taxon_id=old.id).first().taxon_id = own.id
    session.flush()
    assert len(explore.query_specimens(session, genus)) == 2
    many = tuple(range(1, 300_001))                 # beyond SQLite's limit of variables
    assert len(explore.query_specimens(session, [{"kind": "co_ids", "key": many}])) == 4
