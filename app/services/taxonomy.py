"""Taxonomy service: checklist tree + summary stats.

Tree structure mirrors a scientific paper checklist:
  FAMILY
    Subfamily
      Tribe
        Subtribe
          Genus
            Genus species Author, Year          [↗ TaxonPages]
              = Synonym species Author, Year

The tree is built by walking the dwc:parentNameUsageID parent-child links
stored in the taxon table (DwC parent-link model).  All accepted taxa are
loaded into memory; children are grouped by their parent taxon id.
Synonyms (accepted_name_usage_id IS NOT NULL) appear as leaf children of
their accepted name, prefixed with '='.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import CollectionObject, Taxon, TaxonDetermination
from app.services.taxa import (
    TAXON_RANKS, expand_taxon_scope, format_scientific_name, rank_key, rank_order, taxon_links,
)
from app.services.taxonworks import is_configured, taxonpages_url

# Ranks the user may manually re-order (the collection's taxonomic sequence):
# family and everything above it. Below family stays alphabetical (#40).
ORDERABLE_RANKS = frozenset({
    "kingdom", "phylum", "subphylum", "class", "subclass", "infraclass",
    "superorder", "order", "suborder", "infraorder", "series", "superfamily", "family",
})

_NO_ORDER = 10 ** 9   # sort key for an unset sort_order → after the arranged ones


def order_key(t: Taxon):
    """Sibling display key: manual sort_order first (the arranged taxonomic
    sequence), then alphabetical. Unset sort_order ⇒ pure alphabetical. The code goes before
    both, because `move_taxa` numbers the siblings of each code by themselves."""
    return (t.nomenclatural_code or "", t.sort_order if t.sort_order is not None else _NO_ORDER,
            t.scientific_name or "")


def top_key(t: Taxon, kingdom: Taxon | None):
    """Goes before `order_key` at the top of a list, where the groups of several kingdoms meet: each
    kingdom's stay together, because only they can change places with each other."""
    return (kingdom is None, (kingdom.scientific_name if kingdom else t.nomenclatural_code) or "")


def move_taxa(session: Session, taxon_ids: Iterable[int], direction: int) -> bool:
    """Move family-or-above taxa one step up (-1) / down (+1) among their siblings of these ranks,
    each with everything in it. Several move as they stand; one at the end stays. The first move
    writes down the siblings' current (alphabetical) order, so that later ones are stable.
    Returns whether anything moved; other ranks are ignored."""
    ids = set(taxon_ids)
    # The code too: without a parent, families of several codes would be siblings.
    places = set(session.query(Taxon.parent_name_usage_id, Taxon.nomenclatural_code).filter(Taxon.id.in_(ids)))
    moved = False
    for parent, code in places:
        under = session.query(Taxon).filter(
            Taxon.parent_name_usage_id == parent, Taxon.nomenclatural_code == code,
            Taxon.accepted_name_usage_id.is_(None),
            Taxon.taxon_rank != "kingdom").all()
        siblings = sorted((t for t in under if t.taxon_rank in ORDERABLE_RANKS), key=order_key)
        row = siblings[::-1] if direction > 0 else siblings[:]      # always towards the front
        before = list(row)
        for i in range(1, len(row)):
            if row[i].id in ids and row[i - 1].id not in ids:
                row[i - 1], row[i] = row[i], row[i - 1]
        if row != before:
            moved = True
            for i, t in enumerate(row[::-1] if direction > 0 else row):
                t.sort_order = i
            for t in under:             # a genus beside families: numbered by an older version
                if t.taxon_rank not in ORDERABLE_RANKS:
                    t.sort_order = None
    session.flush()
    return moved


def reset_order(session: Session, nomenclatural_code: str | None = None) -> None:
    """Back to alphabetical: forget what `move_taxa` arranged, for the code or for all."""
    q = session.query(Taxon).filter(Taxon.sort_order.isnot(None))
    if nomenclatural_code:
        q = q.filter(Taxon.nomenclatural_code == nomenclatural_code)
    for t in q:
        t.sort_order = None
    session.flush()


def is_arranged(session: Session, nomenclatural_code: str | None = None) -> bool:
    """Whether anything of the code, or at all, was moved out of the alphabetical order."""
    q = session.query(Taxon.id).filter(Taxon.sort_order.isnot(None))
    if nomenclatural_code:
        q = q.filter(Taxon.nomenclatural_code == nomenclatural_code)
    return q.first() is not None


# Down to which rank the checklist can be opened; the first is everything, synonyms included.
SHOW_DOWN_TO = ("species", "genus", "family", "order")


def open_down_to(nodes: list[dict], rank: str) -> list[str] | None:
    """The keys of the tree nodes to open so that every name down to ``rank`` is seen and as little
    as possible below it. None = all of them."""
    if rank == SHOW_DOWN_TO[0]:
        return None
    limit, keys = TAXON_RANKS.index(rank), []

    def reaches(node: dict) -> bool:
        """Is this node, or one below it, of the rank or higher? Opens it if one below is."""
        below = [reaches(n) for n in node.get("children", ())]
        if any(below):
            keys.append(node["id"])
            return True
        return not node.get("synonym") and rank_key(None, node["rank"])[1] <= limit
    for n in nodes:
        reaches(n)
    return keys


@dataclass
class TaxonomyStats:
    total_accepted: int
    total_species: int
    total_specimens: int


def get_stats(session: Session) -> TaxonomyStats:
    accepted_base = session.query(func.count(Taxon.id)).filter(
        Taxon.accepted_name_usage_id.is_(None),
        Taxon.parent_name_usage_id.is_not(None),
    )
    return TaxonomyStats(
        total_accepted=accepted_base.scalar() or 0,
        total_species=accepted_base.filter(Taxon.taxon_rank == "species").scalar() or 0,
        total_specimens=session.query(func.count(CollectionObject.id)).scalar() or 0,
    )


# ---------------------------------------------------------------------------
# Checklist filter options
# ---------------------------------------------------------------------------

def checklist_options(session: Session, nomenclatural_code: str | None = None) -> dict[str, str]:
    """Return {key: label} for the taxonomy filter select widget: the names of the code, or all.

    Keys use format 'taxon:{id}' for all entries; the UI splits on ':' and
    routes to build_taxonomy_tree(filter_id=id).
    Labels: '{scientificName + authorship}  — {Rank}'.
    """
    query = session.query(Taxon).filter(Taxon.accepted_name_usage_id.is_(None),
                                        Taxon.taxon_rank != "kingdom")       # the tree shows none
    if nomenclatural_code:
        query = query.filter(Taxon.nomenclatural_code == nomenclatural_code)
    taxa = query.order_by(*rank_order(), Taxon.scientific_name).all()
    opts: dict[str, str] = {}
    for t in taxa:
        rank_label = (t.taxon_rank or "unknown").title()
        opts[f"taxon:{t.id}"] = f"{format_scientific_name(t)}  — {rank_label}"
    return opts


# ---------------------------------------------------------------------------
# Tree builder
# ---------------------------------------------------------------------------

def build_taxonomy_tree(
    session: Session,
    filter_rank: str | None = None,
    filter_value: str | None = None,
    filter_id: int | None = None,
    nomenclatural_code: str | None = None,
) -> list[dict]:
    """Build the full checklist tree as a list of NiceGUI tree-node dicts.

    filter_id: show only the subtree rooted at this taxon id.
    filter_rank + filter_value: show only subtrees for taxa of that rank and name.
    nomenclatural_code: if set, restrict to taxa with that code.
    No filter: show the full tree from all root taxa (parentNameUsageID IS NULL).
    """
    q = session.query(Taxon).filter(Taxon.accepted_name_usage_id.is_(None))
    if nomenclatural_code:
        # No `OR code IS NULL` disjunct: the column is NOT NULL (migration 0054). It used to
        # be there, and it is what surfaced code-less plants under the ICZN tab (#96) —
        # displaying rows with missing data can only ever hide the fact that it is missing.
        q = q.filter(Taxon.nomenclatural_code == nomenclatural_code)
    all_accepted = q.all()
    taxa_by_id: dict[int, Taxon] = {t.id: t for t in all_accepted}

    # Kingdom-rank taxa are navigation scaffolding only; exclude them from the
    # checklist display and promote their children as top-level display roots.
    kingdom_ids: set[int] = {t.id for t in all_accepted if t.taxon_rank == "kingdom"}
    display_taxa = [t for t in all_accepted if t.taxon_rank != "kingdom"]

    children_map: dict[int | None, list[Taxon]] = defaultdict(list)
    for t in display_taxa:
        # Remap children of kingdoms to the display root (None).
        parent = t.parent_name_usage_id
        children_map[None if parent in kingdom_ids else parent].append(t)

    # Specimen counts (current determinations only).
    spec_counts: dict[int, int] = {}
    for taxon_id, cnt in (
        session.query(TaxonDetermination.taxon_id, func.count(CollectionObject.id))
        .join(CollectionObject, CollectionObject.id == TaxonDetermination.collection_object_id)
        .filter(TaxonDetermination.is_current == 1)
        .group_by(TaxonDetermination.taxon_id)
        .all()
    ):
        spec_counts[taxon_id] = cnt

    # Synonyms by accepted_name_usage_id.
    syn_map: dict[int, list[Taxon]] = defaultdict(list)
    for syn in session.query(Taxon).filter(Taxon.accepted_name_usage_id.isnot(None)):
        syn_map[syn.accepted_name_usage_id].append(syn)

    # Determine root taxa to display.
    if filter_id is not None:
        root_taxon = taxa_by_id.get(filter_id)
        roots = [root_taxon] if root_taxon and root_taxon.taxon_rank != "kingdom" else []
    elif filter_rank and filter_value:
        roots = [
            t for t in display_taxa
            if t.taxon_rank == filter_rank and t.scientific_name == filter_value
        ]
    else:
        roots = children_map.get(None, [])

    # Who has a neighbour to change places with, for "Reorder".
    siblings = Counter((t.parent_name_usage_id, t.nomenclatural_code) for t in display_taxa if t.taxon_rank in ORDERABLE_RANKS)
    movable = {place for place, n in siblings.items() if n > 1}

    return [
        _build_node(t, children_map, spec_counts, syn_map, movable)
        for t in sorted(roots, key=lambda t: (*top_key(
            t, taxa_by_id[t.parent_name_usage_id] if t.parent_name_usage_id in kingdom_ids else None), *order_key(t)))
    ]


def specimens_facet(session: Session, node_id: str) -> dict | None:
    """Explore's filter for the specimens a node of the tree counts; None = the name is gone.
    Explore finds a taxon with all its synonyms, and the valid names of the synonyms below it. The
    tree counts a specimen only under its valid name, and in a synonym's own row only what is
    identified under that very name. Where the two differ, the specimens are named one by one:
    a fixed list, and it says so, because it does not follow later changes."""
    kind, _, taxon_id = node_id.rpartition("-")
    taxon = session.get(Taxon, int(taxon_id))
    if taxon is None:
        return None
    label = format_scientific_name(taxon)
    counted = {taxon.id}
    links = taxon_links(session)
    used: dict[int, list[int]] = defaultdict(list)
    for name, co_id in session.query(TaxonDetermination.taxon_id, TaxonDetermination.collection_object_id).filter(
            TaxonDetermination.is_current == 1, TaxonDetermination.collection_object_id.isnot(None)):
        used[name].append(co_id)
    if kind != "syn":
        children, accepted_of, syn_map = links
        stack = [taxon.id]
        while stack:
            here = stack.pop()
            counted |= {here, *syn_map.get(here, ())}
            stack.extend(c for c in children.get(here, ()) if not accepted_of.get(c))
        if not any(used.get(i) for i in expand_taxon_scope(taxon.id, *links) - counted):
            return {"kind": "taxon", "key": taxon.id, "label": label,
                    "tag": (taxon.taxon_rank or "taxon").capitalize()}
    ids = {co_id for i in counted for co_id in used.get(i, ())}
    return {"kind": "co_ids", "key": tuple(sorted(ids)), "label": label, "tag": "Fixed list"}


def _build_node(
    taxon: Taxon,
    children_map: dict,
    spec_counts: dict,
    syn_map: dict,
    movable: set,
    depth: int = 0,
) -> dict:
    """Recursively build a tree node dict for `taxon`."""
    child_taxa = sorted(children_map.get(taxon.id, []), key=order_key)
    child_nodes = [
        _build_node(c, children_map, spec_counts, syn_map, movable, depth + 1) for c in child_taxa
    ]

    syns = sorted(syn_map.get(taxon.id, []), key=format_scientific_name)
    syn_spec_counts = {s.id: spec_counts.get(s.id, 0) for s in syns}
    syn_nodes = [
        {
            "id":    f"syn-{s.id}",
            "label": format_scientific_name(s),
            "name":  s.scientific_name or f"taxon #{s.id}",
            "auth":  s.scientific_name_authorship or "",
            "rank":  "synonym",
            "synonym": True,
            "depth": depth + 1,
            "box": None,
            "spec_count": syn_spec_counts[s.id],
            "lock": "Confidential: withheld from export, with its valid name" if s.confidential else "",
        }
        for s in syns
    ]

    # Aggregate counts bottom-up. A specimen determined under a synonym is the same
    # OTU as this accepted name (#151) — its count rolls up here too, alongside the
    # synonym's own row (above) so the name as literally recorded stays visible.
    own_spec = spec_counts.get(taxon.id, 0) + sum(syn_spec_counts.values())
    total_spec = own_spec + sum(n.get("spec_count", 0) for n in child_nodes)
    total_spp = (
        (1 if taxon.taxon_rank == "species" else 0)
        + sum(n.get("spp_count", 0) for n in child_nodes)
    )

    node: dict = {
        "id":         f"taxon-{taxon.id}",
        "label":      format_scientific_name(taxon),
        "name":       taxon.scientific_name or f"taxon #{taxon.id}",
        "auth":       taxon.scientific_name_authorship or "",
        "rank":       taxon.taxon_rank or "unknown",
        "depth":      depth,
        # Its box for "Reorder": None = has none, False = a grey one.
        "box":        ((taxon.parent_name_usage_id, taxon.nomenclatural_code) in movable
                       if taxon.taxon_rank in ORDERABLE_RANKS else None),
        "spec_count": total_spec,
        "spp_count":  total_spp,
    }
    if taxon.confidential:
        node["lock"] = "Confidential, with everything below it and its synonyms: withheld from export"
    if taxon.taxonworks_otu_id and is_configured():
        node["tw_url"] = taxonpages_url(taxon.taxonworks_otu_id)

    all_children = child_nodes + syn_nodes
    if all_children:
        node["children"] = all_children

    return node
