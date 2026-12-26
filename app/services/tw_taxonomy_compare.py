"""Compare the taxonomy with TaxonWorks: new synonymies and new classifications (#185).

Asks for the names in use and compares, never "what changed since …": a new synonymy is
written with `update_columns` there and leaves `updated_at` alone
(taxon_name_relationship.rb:502-507 @ 897f385), so such a question misses exactly these.

`compare()` is pure; `fetch()` reads from TaxonWorks; `save_result()` stores what was found;
`open_findings()` is what the dashboard shows; the `apply_…` functions change the taxonomy, one
finding at a time and only when the user asks.

Routes (measured 2026-12-26): `/taxon_names` takes many `name[]` / `taxon_name_id[]` at once;
`name_exact` compares with `cached` and `cached_original_combination`, `epithet_only` with the
name's own element (lib/queries/taxon_name/filter.rb:787-803 @ 897f385), which finds
"Polydrusus formosus" although TaxonWorks writes "Polydrusus (Eudipnus) formosus".
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

import app.services.taxa as taxa
import app.services.taxonworks as tw
from app.models import Taxon, TaxonomyCompare, TaxonomyFinding

_BATCH = 80                 # ids or names in one request (the URL stays under ~4 kB)
_MAX_DEPTH = 25             # ranks above a name; more would be a loop
_BELOW_GENUS_GROUP = taxa.TAXON_RANKS[taxa.TAXON_RANKS.index("species"):]


@dataclass(frozen=True)
class LocalName:
    id: int
    name: str
    element: str
    rank: str
    code: str
    authorship: str | None
    parent_id: int | None
    accepted_id: int | None
    otu_id: int | None


@dataclass
class Fetched:
    """What TaxonWorks answered. ``match``: local id → its row; ``rows``: every row by id."""
    match: dict[int, dict] = field(default_factory=dict)
    rows: dict[int, dict] = field(default_factory=dict)
    ambiguous: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class Found:
    taxon_id: int
    kind: str               # synonymy | classification | unknown
    signature: str
    payload: dict


# ── which names ───────────────────────────────────────────────────────────────

def names_to_compare(session: Session) -> dict[int, LocalName]:
    """The names in use (current identifications, associations), the valid names of the
    synonyms among them, and the ranks above. The kingdoms have no parent and are left out."""
    todo = {i for (i,) in session.execute(text("""
        SELECT taxon_id FROM taxon_determination WHERE is_current = 1
        UNION SELECT subject_taxon_id FROM biological_association
        UNION SELECT object_taxon_id FROM biological_association"""))} - {None}
    out: dict[int, LocalName] = {}
    while todo:
        t = session.get(Taxon, todo.pop())
        if t is None or t.id in out:
            continue
        out[t.id] = LocalName(t.id, t.scientific_name, t.name_element or t.scientific_name.split()[-1],
                              t.taxon_rank, t.nomenclatural_code, t.scientific_name_authorship,
                              t.parent_name_usage_id, t.accepted_name_usage_id, t.taxonworks_otu_id)
        todo |= {t.parent_name_usage_id, t.accepted_name_usage_id} - {None}
    return {i: n for i, n in out.items() if n.parent_id is not None}


# ── reading TaxonWorks ────────────────────────────────────────────────────────

def _chunks(items: Iterable, size: int = _BATCH):
    items = sorted(set(items))
    return (items[i:i + size] for i in range(0, len(items), size))


def _spelling(name: str | None, rank: str) -> str:
    """A name for comparing: without the subgenus for a species, but a subgenus is itself."""
    name = " ".join((name or "").split())
    if rank in _BELOW_GENUS_GROUP:
        return " ".join(w for w in taxa.binomial_key(name).casefold().split() if not w.endswith("."))
    # A botanical subgenus: ours is "Genus subg. X", TaxonWorks writes "Genus (X)"
    # (lib/utilities/nomenclature.rb full_name @ 897f385).
    return re.sub(r" subg\. (\S+)", r" (\1)", name.casefold())


def _same_spelling(name: str, element: str | None, rank: str, theirs: str | None,
                   their_element: str | None) -> bool:
    """TaxonWorks adapts the ending to the genus in `cached` but not in `name`
    (protonym/format.rb genderized_name @ 897f385): "Aba testacea", element "testaceus". Ours is
    made of the element, so behind the same genus the same element is the same name."""
    a, b = _spelling(name, rank), _spelling(theirs, rank)
    return a == b or bool(rank in _BELOW_GENUS_GROUP and b and element and element == their_element
                          and a.split()[:-1] == b.split()[:-1])


def _author(authorship: str | None) -> str:
    return re.sub(r"[()\s]", "", authorship or "").casefold()


def _other_author(ours: str | None, theirs: str | None) -> bool:
    """Clearly another name of the same spelling: neither the year nor any surname agrees.
    Notiophilus Duméril, 1805 is a ground beetle, Notiophilus Schönherr, 1835 a weevil."""
    if not ours or not theirs:
        return False

    def parts(authorship: str) -> set[str]:
        plain = "".join(c for c in unicodedata.normalize("NFKD", authorship) if not unicodedata.combining(c))
        plain = re.sub("([aou])e", r"\1", plain.casefold())      # Schoenherr is Schönherr
        return set(re.findall(r"\d{4}|[^\W\d_]{3,}", plain))
    a, b = parts(ours), parts(theirs)           # "L." says too little to tell
    return bool(a and b) and not any(           # "Mill." is Miller, "Schönh." Schönherr
        x.startswith(y) or y.startswith(x) for x in a for y in b)


def _is_name(local: LocalName, row: dict) -> bool:
    """Is this the row of our name: same code, rank and spelling, now or originally? The
    subgenus is no part of the question, it is the part catalogues differ in."""
    return (not _other_author(local.authorship, row.get("cached_author_year"))
            and (row.get("nomenclatural_code") or "").casefold() == local.code.casefold()
            and (row.get("rank") or "").casefold() == local.rank
            and any(_same_spelling(local.name, local.element, local.rank, theirs, row.get("name"))
                    for theirs in (row.get("cached"), row.get("cached_original_combination"))))


def _choose(local: LocalName, rows: Iterable[dict]) -> dict | list:
    """The one row of our name, or all that could be it."""
    hits = [r for r in {r["id"]: r for r in rows if _is_name(local, r)}.values()]
    for better in (lambda r: _spelling(r.get("cached"), local.rank) == _spelling(local.name, local.rank),
                   lambda r: _author(r.get("cached_author_year")) == _author(local.authorship)):
        if len(hits) > 1:
            hits = [r for r in hits if better(r)] or hits
    return hits[0] if len(hits) == 1 else hits


async def fetch(names: dict[int, LocalName], *, otu_ids_trusted: bool) -> Fetched:
    """Find every name on TaxonWorks, with its valid name and the ranks above. Read-only.
    Raises ``TaxonWorksUnreachable``: half an answer is no result."""
    tw.require_configured()
    out = Fetched()
    async with httpx.AsyncClient(timeout=30) as client:
        async def ask(path: str, params: dict, check=lambda row: None) -> list[dict]:
            return await tw.fetch_all_pages(client, path, params, what=f"TaxonWorks {path}",
                                            check_row=check)

        async def rows_of(ids: Iterable[int]) -> None:
            for part in _chunks(set(ids) - out.rows.keys()):
                def check(row, wanted=set(part)):
                    if row.get("id") not in wanted:
                        raise tw.TaxonWorksUnreachable(
                            "TaxonWorks returned names that were not asked for.")
                for row in await ask("/taxon_names", {"taxon_name_id[]": part}, check):
                    out.rows[row["id"]] = row

        # 1. By the stored OTU id, if it is from this server: finds a name that was moved.
        if otu_ids_trusted:
            by_otu = {n.otu_id: n for n in names.values() if n.otu_id}
            name_of: dict[int, int] = {}
            for part in _chunks(by_otu):
                for otu in await ask("/otus", {"otu_id[]": part}):
                    if otu["id"] in by_otu and otu.get("taxon_name_id"):
                        name_of[otu["id"]] = otu["taxon_name_id"]
            await rows_of(name_of.values())
            for otu_id, row_id in name_of.items():
                n, row = by_otu[otu_id], out.rows.get(row_id)
                # Only with the same element and author: an id entered by hand may be wrong.
                if row and (row.get("rank") or "").casefold() == n.rank and (
                        _is_name(n, row) or (row.get("name") == n.element
                                             and _author(row.get("cached_author_year")) == _author(n.authorship))):
                    out.match[n.id] = row
        # 2. By the spelling, 3. by the element alone (a subgenus on one side only).
        for params, key in (({"name_exact": "true"}, lambda n: n.name),
                            ({"name_exact": "true", "epithet_only": "true"}, lambda n: n.element)):
            left = [n for n in names.values() if n.id not in out.match and n.id not in out.ambiguous]
            for part in _chunks(key(n) for n in left):
                rows = await ask("/taxon_names", {"name[]": part, **params})
                # One object per row, also when a later search returns it again: the
                # relationship is written on it.
                rows = [out.rows.setdefault(r["id"], r) for r in rows]
                for n in left:
                    if key(n) not in part:
                        continue
                    hit = _choose(n, rows)
                    if isinstance(hit, dict):
                        out.match[n.id] = hit
                    elif hit:
                        out.ambiguous.add(n.id)
        await rows_of(r["cached_valid_taxon_name_id"] for r in out.match.values()
                      if r.get("cached_valid_taxon_name_id"))
        # The ranks above, one level at a time: neighbours share nearly all of them.
        for _ in range(_MAX_DEPTH):
            above = {r["parent_id"] for r in out.rows.values() if r.get("parent_id")} - out.rows.keys()
            if not above:
                break
            before = len(out.rows)
            await rows_of(above)
            if len(out.rows) == before:         # a parent this token cannot see
                break
        await _add_relationships(ask, out)
    return out


async def _add_relationships(ask, out: Fetched) -> None:
    """Why a name is invalid, in TaxonWorks' words, and the sources it gives for that."""
    invalid = {r["id"] for r in out.match.values() if not r.get("cached_is_valid", True)}
    relations: dict[int, dict] = {}
    for part in _chunks(invalid):
        for rel in await ask("/taxon_name_relationships", {"subject_taxon_name_id[]": part}):
            subject = rel.get("subject_taxon_name_id")
            if subject not in invalid or "::Invalidating" not in (rel.get("type") or ""):
                continue
            known = relations.get(subject)
            valid_id = out.rows.get(subject, out.match.get(subject, {})).get("cached_valid_taxon_name_id")
            if known is None or rel.get("object_taxon_name_id") == valid_id:
                relations[subject] = rel
    sources: dict[int, list[str]] = {}
    ids = {rel["id"] for rel in relations.values()}
    for part in _chunks(ids):
        for c in await ask("/citations", {"citation_object_type": "TaxonNameRelationship",
                                          "citation_object_id[]": part, "extend[]": "source"}):
            if c.get("citation_object_id") in ids and c.get("citation_object_type") == "TaxonNameRelationship":
                cited = (c.get("source") or {}).get("cached") or c.get("citation_source_body")
                if cited:
                    sources.setdefault(c["citation_object_id"], []).append(cited)
    for row_id, rel in relations.items():
        out.rows[row_id]["_relation"] = rel.get("subject_status_tag") or "invalid name for"
        out.rows[row_id]["_sources"] = sources.get(rel["id"], [])


# ── comparing ─────────────────────────────────────────────────────────────────

def _brief(row: dict) -> dict:
    return {"tw_id": row["id"], "name": row.get("cached") or row.get("name"), "element": row.get("name"),
            "authorship": row.get("cached_author_year"), "rank": (row.get("rank") or "").lower(),
            "code": (row.get("nomenclatural_code") or "").upper()}


def _moved(local: LocalName, row: dict) -> bool:
    """Does TaxonWorks place this species in another genus (or subspecies in another species)?
    The last word is not compared: its ending follows the genus."""
    return (local.rank in _BELOW_GENUS_GROUP
            and _spelling(local.name, local.rank).split()[:-1]
            != _spelling(row.get("cached"), local.rank).split()[:-1])


def _ancestor(row: dict, rank: str, rows: dict[int, dict]) -> dict | None:
    seen: set[int] = set()
    parent = rows.get(row.get("parent_id"))
    while parent and parent["id"] not in seen:
        if (parent.get("rank") or "").lower() == rank:
            return parent
        seen.add(parent["id"])
        parent = rows.get(parent.get("parent_id"))
    return None


def compare(names: dict[int, LocalName], got: Fetched) -> list[Found]:
    out: list[Found] = []

    def valid_row(row: dict) -> dict | None:
        if row.get("cached_is_valid", True):
            return row
        valid = got.rows.get(row.get("cached_valid_taxon_name_id"))
        return valid if valid and valid["id"] != row["id"] else None

    def synonymy(n: LocalName, row: dict, valid: dict) -> Found:
        relation = row.get("_relation")
        if row is valid:
            relation = ("original combination of"
                        if _spelling(row.get("cached_original_combination"), n.rank) == _spelling(n.name, n.rank)
                        else "earlier combination of")
        return Found(n.id, "synonymy", f"valid:{valid['id']}:{valid.get('cached')}", {
            "valid": _brief(valid), "relation": relation or "invalid name for",
            "sources": row.get("_sources", []) if row is not valid else [],
            "same_name": row is valid})

    for n in names.values():
        row = got.match.get(n.id)
        if row is None:
            out.append(Found(n.id, "unknown", "ambiguous" if n.id in got.ambiguous else "missing", {}))
            continue
        valid = valid_row(row)
        if valid is None:
            out.append(Found(n.id, "unknown", "no_valid_name", {}))
            continue
        moved = _moved(n, row)
        if n.accepted_id is None:
            if valid is not row or moved:
                out.append(synonymy(n, row, valid))
                continue
        else:
            if valid is row and not moved:
                out.append(Found(n.id, "synonymy", "valid", {"valid": None}))
                continue
            ours = names.get(n.accepted_id)
            theirs = got.match.get(n.accepted_id)
            same = (theirs is not None and (valid_row(theirs) or theirs)["id"] == valid["id"]) or (
                ours is not None and _is_name(ours, valid))
            if not same:
                out.append(synonymy(n, row, valid))
            continue                        # where a synonym is placed is its history
        parent = names.get(n.parent_id)
        above = _ancestor(row, parent.rank, got.rows) if parent else None
        # A rank only one side has (a tribe, a subgenus) is no other opinion.
        if above and above.get("name") != parent.element:
            out.append(Found(n.id, "classification", f"{parent.rank}:{above.get('cached')}",
                             {"parent": _brief(above)}))
    return out


# ── storing ───────────────────────────────────────────────────────────────────

def save_result(session: Session, found: list[Found], *, host: str, name_count: int,
                now: datetime | None = None) -> None:
    """Replace what was stored. A decision to keep one's own stays while TaxonWorks says the same."""
    now = now or datetime.now()
    kept = {(f.taxon_id, f.kind, f.signature) for f in session.query(TaxonomyFinding).filter_by(kept=1)}
    session.query(TaxonomyFinding).delete()
    stamp = now.isoformat(timespec="seconds")
    alive = {i for (i,) in session.query(Taxon.id)}         # deleted while it was compared
    for f in found:
        if f.taxon_id in alive:
            session.add(TaxonomyFinding(
                taxon_id=f.taxon_id, kind=f.kind, signature=f.signature,
                payload=json.dumps(f.payload, ensure_ascii=False),
                kept=int((f.taxon_id, f.kind, f.signature) in kept), created_at=stamp, updated_at=stamp))
    last = session.get(TaxonomyCompare, 1) or TaxonomyCompare(id=1)
    last.compared_at, last.host, last.name_count = stamp, host, name_count
    session.add(last)
    session.flush()


def last_compared(session: Session) -> TaxonomyCompare | None:
    return session.get(TaxonomyCompare, 1)


@dataclass(frozen=True)
class OpenFinding:
    id: int
    taxon_id: int
    kind: str
    payload: dict
    signature: str
    kept: bool


def _payload(f: TaxonomyFinding) -> dict:
    payload = json.loads(f.payload)
    for brief in (payload.get("valid"), payload.get("parent")):
        if brief:       # not in what the first version stored; both names share one code
            brief.setdefault("code", f.taxon.nomenclatural_code)
            brief.setdefault("element", None)
    return payload


def _spelled_as(t: Taxon, brief: dict) -> bool:
    return t.taxon_rank == brief["rank"] and _same_spelling(
        t.scientific_name, t.name_element, t.taxon_rank, brief["name"], brief["element"])


def _still_open(session: Session, f: TaxonomyFinding, payload: dict) -> bool:
    """False once the taxonomy says the same, also when it was changed by hand."""
    t = f.taxon
    if f.kind == "synonymy":
        if payload["valid"] is None:
            return t.accepted_name_usage_id is not None
        if t.accepted_name_usage_id is None and _is_brief(t, payload["valid"]):
            return False            # moved by hand: it has that name itself now
        ours = session.get(Taxon, t.accepted_name_usage_id) if t.accepted_name_usage_id else None
        return ours is None or not _spelled_as(ours, payload["valid"])
    if f.kind == "classification":
        parent = session.get(Taxon, t.parent_name_usage_id) if t.parent_name_usage_id else None
        return t.accepted_name_usage_id is None and (
            parent is None or (parent.taxon_rank == payload["parent"]["rank"]
                               and not _spelled_as(parent, payload["parent"])))
    return True


def open_findings(session: Session, *, kept: bool = False) -> list[OpenFinding]:
    out = []
    for f in session.query(TaxonomyFinding).join(Taxon).filter(
            TaxonomyFinding.kept == int(kept)).order_by(Taxon.scientific_name):
        payload = _payload(f)
        if _still_open(session, f, payload):
            out.append(OpenFinding(f.id, f.taxon_id, f.kind, payload, f.signature, bool(f.kept)))
    return out


def _as_reviewed(session: Session, seen: OpenFinding) -> TaxonomyFinding:
    """The stored finding the user looked at. A new comparison gives out the ids again and may
    say something else, so it is asked for by what was shown."""
    last = last_compared(session)
    f = session.query(TaxonomyFinding).filter_by(
        taxon_id=seen.taxon_id, kind=seen.kind, signature=seen.signature).one_or_none()
    if f is None:
        raise ValueError("This entry is out of date. The taxonomy was compared again meanwhile.")
    if last is None or last.host != tw.configured_host():
        raise ValueError("This was compared with another TaxonWorks server. Compare again.")
    return f


def keep_mine(session: Session, seen: OpenFinding) -> None:
    _as_reviewed(session, seen).kept = 1
    session.flush()


# ── reacting ──────────────────────────────────────────────────────────────────

def _is_brief(t: Taxon, brief: dict) -> bool:
    """Is our row this name of TaxonWorks? Not a homonym, and not one of another code."""
    return (_spelled_as(t, brief) and t.nomenclatural_code == brief["code"]
            and not _other_author(t.scientific_name_authorship, brief["authorship"]))


def valid_names_below(session: Session, taxon_id: int) -> list[Taxon]:
    """They have to move first: a synonym cannot hold valid names (`taxa.synonymize`)."""
    return session.query(Taxon).filter(
        Taxon.parent_name_usage_id == taxon_id,
        Taxon.accepted_name_usage_id.is_(None)).order_by(Taxon.scientific_name).all()


def local_name_for(session: Session, brief: dict) -> Taxon | None:
    """Our row for a name of TaxonWorks, or None. Several rows are refused, not guessed."""
    rows = [t for t in session.query(Taxon).filter(
        Taxon.taxon_rank == brief["rank"], Taxon.name_element.in_(
            [brief["name"].split()[-1].strip("()"), brief["element"]]))
        if _is_brief(t, brief)]
    rows = [t for t in rows if t.scientific_name == brief["name"]] or rows
    if len(rows) > 1:
        raise ValueError(f"Your taxonomy has {brief['name']} {len(rows)} times. Merge the names first.")
    return rows[0] if rows else None


async def fetch_target(brief: dict) -> dict:
    """The name with the ranks above it, as the importer of single names takes it."""
    try:
        data = await tw.fetch_full_classification(brief["tw_id"])
        otu_id = await tw.fetch_otu_id_for_taxon_name(brief["tw_id"]) if data else None
    except httpx.HTTPError as exc:
        raise tw.explain_tw_error(exc) from exc
    # The comparison may be weeks old. Only what the window showed is added.
    if data is None or not data.get("cached_is_valid", True) or (
            (data.get("cached") or data.get("name")) != brief["name"]):
        raise ValueError(f"TaxonWorks has changed {brief['name']} since the comparison. Compare again.")
    data["_otu_id"] = otu_id
    return data


def _add_name(session: Session, brief: dict, target: dict | None, *, otu_ids_trusted: bool,
              own_otu_id: int | None = None) -> Taxon:
    """Add the name TaxonWorks gave, and make sure it is that name we get back.
    ``own_otu_id``: taken from our own row of the same name, so it is right in any case."""
    if target is None:
        raise ValueError(f"{brief['name']} has to be fetched from TaxonWorks first.")
    if not otu_ids_trusted:         # ours are from another server: the same number, another name
        target = {k: v for k, v in target.items() if not k.endswith("_otu_id")}
        target["_otu_id"] = own_otu_id
    t = taxa.get_or_create_from_tw_data(session, target, otu_id=target.get("_otu_id"))
    if not _is_brief(t, brief):
        author = f" {t.scientific_name_authorship}" if t.scientific_name_authorship else ""
        raise ValueError(f"Your taxonomy has {t.scientific_name}{author} in the place of "
                         f"{brief['name']} {brief['authorship'] or ''}. Add that name by hand first.")
    return t


def apply_synonymy(session: Session, seen: OpenFinding, target: dict | None, *,
                   otu_ids_trusted: bool) -> Taxon:
    """Make the name a synonym of the one TaxonWorks calls valid, or valid again. ``target``
    is `fetch_target`'s answer, needed when `local_name_for` finds nothing.

    The names on identifications do not change (docs/taxonomy.md)."""
    f = _as_reviewed(session, seen)
    payload, t = _payload(f), f.taxon
    if payload["valid"] is None:
        taxa.make_accepted(session, t.id)
    else:
        valid = local_name_for(session, payload["valid"])
        if valid is None:
            own = None
            if target and target.get("_otu_id") and target["_otu_id"] == t.taxonworks_otu_id and (
                    otu_ids_trusted or payload.get("same_name")):
                # The same name moved: the id goes with it. Left behind, a later import would
                # find the old name by it. The same name with the same id is no coincidence, so
                # this holds without knowing which server our ids are from.
                own, t.taxonworks_otu_id = t.taxonworks_otu_id, None
                session.flush()
            valid = _add_name(session, payload["valid"], target, otu_ids_trusted=otu_ids_trusted,
                              own_otu_id=own)
        if valid.id == t.id:
            raise ValueError("TaxonWorks' valid name and yours are the same entry here. Compare again.")
        if valid.accepted_name_usage_id is not None:
            taxa.make_accepted(session, valid.id)       # the two have changed places
        taxa.synonymize(session, name_id=t.id, accepted_id=valid.id)
    session.delete(f)
    session.flush()
    return t


def apply_classification(session: Session, seen: OpenFinding, target: dict | None, *,
                         otu_ids_trusted: bool) -> Taxon:
    f = _as_reviewed(session, seen)
    payload, t = _payload(f), f.taxon
    parent = local_name_for(session, payload["parent"])
    if parent is None:
        parent = _add_name(session, payload["parent"], target, otu_ids_trusted=otu_ids_trusted)
    if parent.accepted_name_usage_id is not None and t.accepted_name_usage_id is None:
        accepted = session.get(Taxon, parent.accepted_name_usage_id)
        raise ValueError(f"{parent.scientific_name} is a synonym of {accepted.scientific_name} in your "
                         f"taxonomy, and a synonym cannot hold valid names. Make {parent.scientific_name} "
                         "valid first, with the pencil beside it in Taxonomy.")
    taxa.reparent(session, taxon_id=t.id, new_parent_id=parent.id)
    session.delete(f)
    session.flush()
    return t
