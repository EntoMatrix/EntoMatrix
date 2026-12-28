"""Permits & projects (#180): which specimens belong to one, and how full its limits are.

A permit finds its specimens by its conditions (``mode = 'auto'``: time frame, people, area,
taxa) or holds only what the user added (``'manual'``). Automatic matches are computed, never
stored; stored are the user's decisions, *added* and *excluded*, and those win.

``judge`` is the one place that decides. It works on plain ``Facts``, so a specimen still
being typed in Digitize is judged like a stored one. Whatever cannot be decided is "to check"
with the reason: it is never silently counted and never silently left out.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date

from sqlalchemy.orm import Session

from app.models import (CollectingEvent, CollectingEventCollector, CollectionObject,
                        Permit, PermitDocument, PermitFieldOccurrence, PermitPerson, PermitSpecimen,
                        PermitTaxon, Person, Taxon, TaxonDetermination)
from app.models.base import _utcnow
from app.services import batch_ops
from app.services import documents
from app.services import explore
from app.services import persons
from app.services import saved_searches
from app.services import taxa as taxa_svc
from app.services.dates import day_span
from app.services.permit_area import area_for

AUTO, MANUAL = "auto", "manual"
# What an entry is. None: made before the two were told apart; the user is asked.
PERMIT, PROJECT = "permit", "project"
ACTIVE, NOT_YET, EXPIRED = "active", "not yet valid", "expired"
COVERED, CHECK, NOT_COVERED, ADDED, EXCLUDED = "covered", "check", "not_covered", "added", "excluded"

# A point outside the area without an uncertainty: how far out is it still worth a look? Not
# a guess about the point, only about which ones are shown. Everything further away without
# an uncertainty is taken as outside, or every such specimen of the world would be "to check".
NO_UNCERTAINTY_REACH_M = 10_000


NO_MATCH = "Does not match the filters"
# Reasons for "to check" that only say something is not there (yet).
NO_DATE, NO_COLLECTOR = "No collecting date", "No collector"
NO_COORDINATES, NO_IDENTIFICATION = "No coordinates", "No identification"
_NOT_ENTERED = (NO_DATE, NO_COLLECTOR, NO_COORDINATES, NO_IDENTIFICATION)

# ── the specimen's side ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class Facts:
    """What the conditions look at."""
    co_id: int | None = None
    count: int = 1
    taxon_id: int | None = None
    qualifier: str | None = None
    lat: float | None = None
    lon: float | None = None
    uncertainty_m: float | None = None
    event_date: str | None = None
    people: frozenset[int] = frozenset()       # person ids; -1 = somebody not in the database


def load_facts(session: Session, co_ids=None) -> list[Facts]:
    """Facts of all specimens, or of ``co_ids``, by catalog number."""
    people: dict[int, set[int]] = defaultdict(set)
    for ev, pid in session.query(CollectingEvent.id, CollectingEvent.recorded_by_id):
        if pid is not None:
            people[ev].add(pid)
    for ev, pid in session.query(CollectingEventCollector.collecting_event_id,
                                 CollectingEventCollector.person_id):
        people[ev].add(pid)
    q = (session.query(
            CollectionObject.id, CollectionObject.individual_count, CollectionObject.collecting_event_id,
            TaxonDetermination.taxon_id, TaxonDetermination.identification_qualifier,
            CollectingEvent.decimal_latitude, CollectingEvent.decimal_longitude,
            CollectingEvent.coordinate_uncertainty_in_meters, CollectingEvent.event_date)
         .outerjoin(TaxonDetermination,
                    (TaxonDetermination.collection_object_id == CollectionObject.id)
                    & (TaxonDetermination.is_current == 1))
         .outerjoin(CollectingEvent, CollectingEvent.id == CollectionObject.collecting_event_id)
         .order_by(CollectionObject.catalog_number, CollectionObject.id))
    if co_ids is not None:
        q = q.filter(CollectionObject.id.in_(list(co_ids)))
    return [Facts(co_id=cid, count=n, taxon_id=tid, qualifier=qual or None, lat=lat, lon=lon,
                  uncertainty_m=unc, event_date=day, people=frozenset(people.get(ev, ())))
            for cid, n, ev, tid, qual, lat, lon, unc, day in q]


# ── is a name in a taxon? ────────────────────────────────────────────────────

IN, OUT, UNSURE = "in", "out", "unsure"


class TaxonTree:
    """The local names, for the one question "does this name belong to that taxon?"."""

    def __init__(self, session: Session):
        self.name, self.rank, self.code, self.parent, self.accepted_of = {}, {}, {}, {}, {}
        self._children, self._synonyms = defaultdict(list), defaultdict(list)
        for tid, name, rank, code, parent, accepted in session.query(
                Taxon.id, Taxon.scientific_name, Taxon.taxon_rank, Taxon.nomenclatural_code,
                Taxon.parent_name_usage_id, Taxon.accepted_name_usage_id):
            self.name[tid], self.rank[tid], self.code[tid] = name, (rank or "").lower(), code
            if parent is not None:
                self.parent[tid] = parent
                self._children[parent].append(tid)
            if accepted is not None:
                self.accepted_of[tid] = accepted
                self._synonyms[accepted].append(tid)
        self._scopes: dict[int, set[int]] = {}

    def _scope(self, root: int) -> set[int]:
        if root not in self._scopes:
            self._scopes[root] = taxa_svc.expand_taxon_scope(
                root, self._children, self.accepted_of, self._synonyms)
        return self._scopes[root]

    def _lineage(self, taxon_id: int) -> dict[str, int]:
        """{rank: accepted id} of the accepted name and everything above it."""
        out: dict[str, int] = {}
        cur, seen = self.accepted_of.get(taxon_id, taxon_id), set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            out.setdefault(self.rank.get(cur, ""), self.accepted_of.get(cur, cur))
            cur = self.parent.get(cur)
        return out

    def place(self, taxon_id: int, root: int) -> tuple[str, str]:
        """(IN | OUT | UNSURE, why unsure). OUT needs proof: another name at the same rank, or
        another nomenclatural code. "Not found below it" is no proof, since a lineage may
        have gaps (a family without an order)."""
        if taxon_id in self._scope(root):
            return IN, ""
        if self.code.get(taxon_id) != self.code.get(root):
            return OUT, ""
        mine, theirs = self._lineage(taxon_id), self._lineage(root)
        shared = [r for r in mine if r in theirs]
        if any(mine[r] != theirs[r] for r in shared):
            return OUT, ""
        name, target = self.name.get(taxon_id), self.name.get(root)
        if self.accepted_of.get(taxon_id, taxon_id) in theirs.values():
            return UNSURE, f"Identified only as {name}, too coarse to say whether it is {target}"
        rank = self.rank.get(root) or "that rank"
        return UNSURE, f"The classification of {name} names no {rank}, so it may or may not be {target}"


# ── the permit's side ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TaxonRow:
    taxon_id: int | None
    maximum: int | None = None


@dataclass(frozen=True)
class ExploreFilter:
    """A filter that was set in Explore, asked anew each time: ``co_ids`` is what it finds now."""
    words: str
    broken: bool                        # it names something that no longer exists: finds nothing
    co_ids: frozenset[int]


@dataclass(frozen=True)
class Conditions:
    """A permit as ``judge`` needs it."""
    id: int
    title: str
    kind: str | None
    mode: str
    type: str | None = None
    reference_number: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    people: frozenset[int] = frozenset()
    area_wkt: str | None = None
    include: tuple[TaxonRow, ...] = ()
    excepted: tuple[int, ...] = ()
    explore: ExploreFilter | None = None       # instead of people, area and taxa; of a project also of the time frame

    @property
    def taxa(self) -> list[int]:
        return [r.taxon_id for r in self.include if r.taxon_id is not None]

    @property
    def any_condition(self) -> bool:
        return bool(self.explore or self.date_from or self.date_to or self.people or self.area_wkt
                    or self.taxa or self.excepted)

    @property
    def has_ended(self) -> bool:
        return bool(self.date_to and self.date_to < date.today().isoformat())

    @property
    def status(self) -> str | None:
        """Whether a permit is valid today; None for a project, or without a time frame."""
        if self.kind == PROJECT or not (self.date_from or self.date_to):
            return None
        if self.has_ended:
            return EXPIRED
        return NOT_YET if (self.date_from or "") > date.today().isoformat() else ACTIVE


# REVIEW 0.2.1: Intended: the time frame of a permit always holds, also beside a filter from Explore; an
# unclear date is "to check"; a project has no time frame then. Can a record be counted or dropped without a
# reason being shown?
def _judge_explore_date(c: Conditions, f: Facts) -> tuple[str, str]:
    """The time frame of a permit holds beside a filter from Explore, too; the form of a project does not show one then."""
    return (IN, "") if c.kind == PROJECT else _judge_date(c, f)


# REVIEW 0.2.1: A filter that names something deleted must find nothing and say so, never everything. Do all
# readers check `broken`?
def explore_filter(session: Session, permit: Permit) -> ExploreFilter | None:
    if permit.explore_filter is None:
        return None
    stored = json.loads(permit.explore_filter)
    words, broken = explore_words(session, stored)
    return ExploreFilter(words, broken, frozenset(() if broken else explore.specimen_ids(
        session, stored["groups"], id_scope=stored["id_scope"])))


NOT_BY_A_LIST = "nothing could be found by it. “Add from Explore” adds such a list"


def explore_words(session: Session, stored: dict) -> tuple[str, bool]:
    """What it says, and whether it names something that no longer exists."""
    groups, stale = saved_searches.resolve_groups(session, stored["groups"])
    return saved_searches.in_words(groups, stored["id_scope"]), bool(stale)


def conditions(permit: Permit) -> Conditions:
    """Without its filter from Explore, which only `ready` asks: that takes a query."""
    return Conditions(
        id=permit.id, title=permit.title, kind=permit.kind, mode=permit.mode,
        type=permit.type, reference_number=permit.reference_number,
        date_from=permit.date_from, date_to=permit.date_to, area_wkt=permit.area_wkt,
        people=frozenset(p.person_id for p in permit.people),
        include=tuple(TaxonRow(t.taxon_id, t.maximum) for t in permit.taxa if t.kind == "include"),
        excepted=tuple(t.taxon_id for t in permit.taxa if t.kind == "except"))


def ready(session: Session, permit: Permit) -> Conditions:
    return replace(conditions(permit), explore=explore_filter(session, permit))


def _judge_date(c: Conditions, f: Facts, tree=None) -> tuple[str, str]:
    if not (c.date_from or c.date_to):
        return IN, ""
    if not f.event_date:
        return UNSURE, NO_DATE
    span = day_span(f.event_date)
    if span is None:
        return UNSURE, f"The date {f.event_date} cannot be read"
    first, last = c.date_from or "0000", c.date_to or "9999"
    if span[1] < first or span[0] > last:
        return OUT, ""
    if span[0] >= first and span[1] <= last:
        return IN, ""
    what = "Date range" if "/" in f.event_date else "Incomplete date"
    return UNSURE, f"{what} {f.event_date} is only partly within the time frame"


def _judge_people(c: Conditions, f: Facts, tree=None) -> tuple[str, str]:
    if not c.people:
        return IN, ""
    if not f.people:
        return UNSURE, NO_COLLECTOR
    return (IN if f.people & c.people else OUT), ""


def _metres(m: float) -> str:
    return f"{m / 1000:.3g} km" if m >= 1000 else f"{m:.0f} m"


def _judge_area(c: Conditions, f: Facts, tree=None) -> tuple[str, str]:
    if not c.area_wkt:
        return IN, ""
    if f.lat is None or f.lon is None:
        return UNSURE, NO_COORDINATES
    unknown = f.uncertainty_m is None
    reach = NO_UNCERTAINTY_REACH_M if unknown else f.uncertainty_m
    inside, border = area_for(c.area_wkt).border_distance(f.lat, f.lon, reach)
    if unknown:
        if inside:
            return UNSURE, "No uncertainty given for the coordinates (the point is inside the area)"
        if border <= reach:
            return UNSURE, ("No uncertainty given for the coordinates "
                            f"(the point is {_metres(border)} outside the area)")
        return OUT, ""
    if border < f.uncertainty_m:
        return UNSURE, f"Uncertainty circle ({_metres(f.uncertainty_m)}) crosses the border of the area"
    return (IN if inside else OUT), ""


def _doubt(f: Facts) -> str:
    """cf. / aff. / nr. / ?: the name itself is in doubt. sp., agg. … are not."""
    if taxa_svc.qualifier_is_prefix(f.qualifier):
        return f"The identification is uncertain ({f.qualifier})"
    return ""


def _judge_taxa(c: Conditions, f: Facts, tree: TaxonTree) -> tuple[str, str]:
    if not (c.taxa or c.excepted):
        return IN, ""
    if f.taxon_id is None:
        return UNSURE, NO_IDENTIFICATION
    result, why = IN, ""
    if c.taxa:
        places = [tree.place(f.taxon_id, root) for root in c.taxa]
        if not any(p[0] == IN for p in places):
            unsure = [p for p in places if p[0] == UNSURE]
            if not unsure:
                return (UNSURE, _doubt(f)) if _doubt(f) and _near(c.taxa, f, tree) else (OUT, "")
            result, why = unsure[0]
    for root in c.excepted:
        place, reason = tree.place(f.taxon_id, root)
        if place == IN:
            return (UNSURE, f"{_doubt(f)}, and {tree.name.get(root)} is excepted") \
                if _doubt(f) else (OUT, "")
        if place == UNSURE and result == IN:
            result, why = UNSURE, f"{reason}, which is excepted"
    if result == IN and _doubt(f):
        return UNSURE, _doubt(f)
    return result, why


def _near(roots: list[int], f: Facts, tree: TaxonTree) -> bool:
    """"cf. X" outside the taxa of the permit: worth a look only within the same genus, since
    the doubt is rarely about more."""
    genus = tree._lineage(f.taxon_id).get("genus")
    return genus is not None and any(tree._lineage(r).get("genus") == genus for r in roots)


def judge(c: Conditions, f: Facts, tree: TaxonTree) -> tuple[str, list[str]]:
    """(IN | OUT | UNSURE, the reasons for UNSURE) by the conditions alone.

    One condition clearly not met means OUT, however unclear the others are."""
    if c.explore:                       # finds or does not find, as in Explore
        state, why = _judge_explore_date(c, f) if f.co_id in c.explore.co_ids else (OUT, "")
        return state, [why] if state == UNSURE else []
    reasons = []
    for one in (_judge_date, _judge_people, _judge_taxa, _judge_area):      # the area costs most
        state, why = one(c, f, tree)
        if state == OUT:
            return OUT, []
        if state == UNSURE:
            reasons.append(why)
    return (UNSURE, reasons) if reasons else (IN, [])


def misfits(c: Conditions, f: Facts, tree: TaxonTree) -> list[str]:
    """For a specimen added by hand: what speaks against it. Only area and taxa; time frame and
    people of such a permit are information (when one may export, who may)."""
    if c.explore:                       # one still being entered cannot be asked for yet
        return [] if f.co_id is None or f.co_id in c.explore.co_ids else [NO_MATCH]
    out = []
    for judge_one, text in ((lambda: _judge_area(c, f), "Outside the area"),
                            (lambda: _judge_taxa(c, f, tree), "Not one of the taxa")):
        state, why = judge_one()
        if state != IN:
            out.append(text if state == OUT else why)
    return out


BROKEN = "The filter names something that no longer exists"


def misses(c: Conditions, f: Facts, tree: TaxonTree) -> list[str]:
    """Which filters clearly do not fit."""
    if c.explore:
        out = [] if f.co_id in c.explore.co_ids else [NO_MATCH]
        return out + (["Outside the time frame"] if _judge_explore_date(c, f)[0] == OUT else [])
    return [text for one, text in ((_judge_date, "Outside the time frame"), (_judge_people, "Not one of the collectors"),
                                   (_judge_area, "Outside the area"), (_judge_taxa, "Not one of the taxa"))
            if one(c, f, tree)[0] == OUT]


# ── a permit with its specimens ──────────────────────────────────────────────

@dataclass(frozen=True)
class Entry:
    facts: Facts
    group: str                          # covered | check | not_covered | excluded; by hand only: added
    reasons: tuple[str, ...] = ()
    added: bool = False                 # by the user; it stays whatever the filters say


@dataclass(frozen=True)
class LimitState:
    label: str                          # taxon name, or "All specimens"
    maximum: int
    sure: int                           # individuals that count
    unsure: int                         # individuals that may count

    @property
    def over(self) -> int:
        return max(0, self.sure - self.maximum)

    @property
    def may_be_over(self) -> bool:
        return not self.over and self.sure + self.unsure > self.maximum


@dataclass
class PermitView:
    conditions: Conditions
    entries: list[Entry] = field(default_factory=list)
    limits: list[LimitState] = field(default_factory=list)
    field_occurrences: list[int] = field(default_factory=list)     # added by hand, the newest first

    def group(self, name: str) -> list[Entry]:
        return [e for e in self.entries if e.group == name]

    def individuals(self, *groups: str) -> int:
        return sum(e.facts.count for e in self.entries if e.group in groups)


def _limits(c: Conditions, entries: list[Entry], tree: TaxonTree) -> list[LimitState]:
    out = []
    for row in c.include:
        if row.maximum is None:
            continue
        sure = unsure = 0
        for e in entries:
            if e.group in (EXCLUDED, NOT_COVERED):
                continue
            place = IN
            if row.taxon_id is not None:
                if e.facts.taxon_id is None:
                    place = UNSURE
                else:
                    place = tree.place(e.facts.taxon_id, row.taxon_id)[0]
                    if place == IN and _doubt(e.facts):
                        place = UNSURE
            if place == IN and e.group in (COVERED, ADDED):
                sure += e.facts.count
            elif place != OUT:
                unsure += e.facts.count
        label = tree.name.get(row.taxon_id, "?") if row.taxon_id is not None else "All collection objects"
        out.append(LimitState(label, row.maximum, sure, unsure))
    return out


def view(c: Conditions, decisions: dict[int, str], facts: list[Facts],
         tree: TaxonTree) -> PermitView:
    """Sort ``facts`` into the permit's groups; specimens that do not belong are left out."""
    entries = []
    for f in facts:
        decision = decisions.get(f.co_id)
        if c.mode == MANUAL:
            if decision == ADDED:
                entries.append(Entry(f, ADDED, tuple(misfits(c, f, tree)), True))
            continue
        state, reasons = judge(c, f, tree) if c.any_condition else (OUT, [])
        if decision == EXCLUDED:
            entries.append(Entry(f, EXCLUDED, tuple(reasons)))
        elif decision == ADDED and not c.any_condition:
            entries.append(Entry(f, ADDED, (), True))
        elif decision == ADDED and c.explore and c.explore.broken:         # nothing can be judged
            entries.append(Entry(f, CHECK, (BROKEN,), True))
        elif decision == ADDED:         # settles a doubt, but does not make a clear no covered
            entries.append(Entry(f, NOT_COVERED, tuple(misses(c, f, tree)), True) if state == OUT
                           else Entry(f, COVERED, tuple(reasons), True))
        elif state != OUT:
            entries.append(Entry(f, COVERED if state == IN else CHECK, tuple(reasons)))
    return PermitView(c, entries, _limits(c, entries, tree))


def decisions(session: Session, permit_id: int) -> dict[int, str]:
    return dict(session.query(PermitSpecimen.collection_object_id, PermitSpecimen.decision)
                .filter(PermitSpecimen.permit_id == permit_id).all())


def views(session: Session) -> list[PermitView]:
    """Every permit with its specimens, for the list."""
    permits = list_permits(session)
    if not permits:
        return []
    facts, tree = load_facts(session), TaxonTree(session)
    out = [view(ready(session, p), decisions(session, p.id), facts, tree) for p in permits]
    for v in out:
        v.field_occurrences = field_occurrence_ids(session, v.conditions.id)
    return out


def field_occurrence_ids(session: Session, permit_id: int) -> list[int]:
    r = PermitFieldOccurrence
    return [i for (i,) in session.query(r.field_occurrence_id).filter_by(permit_id=permit_id).order_by(r.id.desc())]


def view_of(session: Session, permit_id: int) -> PermitView:
    permit = session.get(Permit, permit_id)
    if permit is None:
        raise ValueError("This permit no longer exists.")
    return view(ready(session, permit), decisions(session, permit_id), load_facts(session), TaxonTree(session))


# REVIEW 0.2.1: Export, Batch tools and Explore take their records from here. Do they and the page of the
# permit always agree on which records belong to it, and is the number still to check always told?
def record_ids(session: Session, permit_id: int) -> tuple[list[int], list[int], list[int]]:
    """(collection objects, field occurrences) that belong to it, and the objects still to check: how many
    is to be told."""
    v = view_of(session, permit_id)
    if v.conditions.mode == AUTO and v.conditions.explore and v.conditions.explore.broken:
        raise ValueError(f"The filter of “{v.conditions.title}” names something that no longer exists. Set it again there.")
    return ([e.facts.co_id for e in v.entries if e.group in (COVERED, NOT_COVERED, ADDED)],
            field_occurrence_ids(session, permit_id), [e.facts.co_id for e in v.group(CHECK)])


def option_names(session: Session) -> dict[int, str]:
    """For a choice field: those that would read the same get their number, their dates, then their id."""
    kinds = {PERMIT: "Permit", PROJECT: "Project", None: "Permit or project"}
    found = list_permits(session)
    names = {p.id: f"{kinds[p.kind]}: {p.title}" for p in found}
    for more in (lambda p: p.reference_number,
                 lambda p: " to ".join(filter(None, (p.date_from, p.date_to))), lambda p: f"#{p.id}"):
        seen = list(names.values())
        names = {p.id: ", ".join(filter(None, (
            names[p.id], more(p) if seen.count(names[p.id]) > 1 else None))) for p in found}
    return names


def add_field_occurrences(session: Session, permit_id: int, ids) -> int:
    """Returns how many are new. Only by hand: conditions look for collection objects, and limits
    count what was taken."""
    if session.get(Permit, permit_id) is None:
        raise ValueError("This permit no longer exists.")
    there = set(field_occurrence_ids(session, permit_id))
    now, new = _utcnow(), [i for i in dict.fromkeys(ids) if i not in there]
    session.add_all(PermitFieldOccurrence(permit_id=permit_id, field_occurrence_id=i, created_at=now, updated_at=now)
                    for i in new)
    session.flush()
    return len(new)


def remove_field_occurrence(session: Session, permit_id: int, fo_id: int) -> None:
    session.query(PermitFieldOccurrence).filter_by(permit_id=permit_id, field_occurrence_id=fo_id).delete()


@dataclass(frozen=True)
class Match:
    """One permit's answer for the specimens being entered (Digitize, Mounting)."""
    title: str
    kind: str | None
    chosen: bool                        # by the user, in the form
    covered: int                        # rows
    reasons: tuple[str, ...]            # to check, or (chosen) what speaks against it
    full: tuple[str, ...]               # "Carabidae 21 of 20", with these specimens
    room: tuple[str, ...] = ()          # the same for limits not reached yet


class Checker:
    """Judges specimens still being entered. Reads the database once, then only computes, so
    a form can ask on every change; make a new one after a save."""

    def __init__(self, session: Session):
        self.permits = [ready(session, p) for p in list_permits(session)]
        self.tree = TaxonTree(session) if self.permits else None
        facts = load_facts(session) if self.permits else []
        self._limits = {c.id: view(c, decisions(session, c.id), facts, self.tree).limits
                        for c in self.permits}

    def knows(self, taxon_id: int | None) -> bool:
        """False for a name that was added after this checker was made."""
        return taxon_id is None or not self.permits or taxon_id in self.tree.name

    def check(self, rows: list[Facts], chosen=()) -> list[Match]:
        """What is merely not entered yet is left out: the form itself says it is missing."""
        out = []
        for c in self.permits:
            by_user = c.id in chosen
            if not by_user and (c.mode == MANUAL or not c.any_condition or c.explore):
                continue
            counted, notes = [], []
            for n, f in enumerate(rows, start=1):
                if by_user:
                    state, why = IN, misfits(c, f, self.tree)
                    if c.mode == AUTO:                            # there, time frame and people are conditions
                        for one, text in ((_judge_explore_date, "Outside the time frame"),) if c.explore else (
                                (_judge_date, "Outside the time frame"), (_judge_people, "Not one of the collectors")):
                            verdict, doubt = one(c, f)
                            if verdict != IN:
                                why.append(text if verdict == OUT else doubt)
                        # A filter from Explore cannot be asked for an object not saved yet, the time frame can.
                        verdict = _judge_explore_date(c, f) if c.explore and f.co_id is None else judge(c, f, self.tree)
                        if c.any_condition and verdict[0] == OUT and not (c.explore and c.explore.broken):
                            state = OUT                           # added all the same, but no limit counts it
                    why = [w for w in why if w not in _NOT_ENTERED]
                else:
                    state, why = judge(c, f, self.tree)
                    if any(w in _NOT_ENTERED for w in why):
                        continue
                notes += [f"Row {n}: {w}" if len(rows) > 1 else w for w in why]
                if state == IN:
                    counted.append(Entry(f, ADDED))
            # Only the limits these specimens add to: an old excess is not their fault.
            full, room = [], []
            for old, new in zip(self._limits[c.id], _limits(c, counted, self.tree)):
                if new.sure:
                    total = old.sure + new.sure
                    (full if total >= new.maximum else room).append(
                        f"{new.label} {total} of {new.maximum}")
            if counted or notes:
                out.append(Match(c.title, c.kind, by_user, len(counted), tuple(notes),
                                 tuple(full), tuple(room)))
        return out


def people_ids(session: Session, text: str | None) -> frozenset[int]:
    """The persons of a recordedBy text; -1 for a name that is not in the database (yet)."""
    names = persons.split_people(session, text)
    known = dict(session.query(Person.full_name, Person.id).filter(Person.full_name.in_(names)))
    return frozenset(known.get(n, -1) for n in names)


def permits_of(session: Session, co_id: int) -> list[tuple[Conditions, Entry]]:
    """The permits a stored specimen belongs to or may belong to, for its page in Records."""
    permits = list_permits(session)
    if not permits:
        return []
    facts, tree = load_facts(session, [co_id]), TaxonTree(session)
    out = []
    for p in permits:
        v = view(ready(session, p), decisions(session, p.id), facts, tree)
        out += [(v.conditions, e) for e in v.entries if e.group != EXCLUDED]
    return out


# ── writing ──────────────────────────────────────────────────────────────────

@dataclass
class PermitInput:
    """What the form holds."""
    title: str
    kind: str                           # PERMIT | PROJECT
    mode: str = AUTO
    type: str | None = None
    reference_number: str | None = None
    issued_by: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    area_wkt: str | None = None
    area_name: str | None = None
    area_source: str | None = None
    remarks: str | None = None
    people: list[int] = field(default_factory=list)
    include: list[TaxonRow] = field(default_factory=list)
    excepted: list[int] = field(default_factory=list)
    explore_filter: dict | None = None  # {"groups", "id_scope"} as Explore hands it over; the others are kept beside it


_KIND_ORDER = {None: 0, PERMIT: 1, PROJECT: 2}
_STATUS_ORDER = {ACTIVE: 0, None: 0, NOT_YET: 1, EXPIRED: 2}


def list_permits(session: Session) -> list[Permit]:
    """Those without a kind first (the user is asked), then permits, then projects; within
    these the valid ones first, newest first."""
    rows = session.query(Permit).order_by(Permit.date_to.is_(None).desc(), Permit.date_to.desc(),
                                          Permit.id.desc()).all()
    return sorted(rows, key=lambda p: (_KIND_ORDER[p.kind], _STATUS_ORDER[conditions(p).status]))


def permit_only(type_: str | None, reference_number: str | None, issued_by: str | None,
                maxima) -> list[str]:
    """What of this a project cannot have, in words. A type that says "project" is no loss."""
    type_ = "" if (type_ or "").strip().casefold() == PROJECT else type_
    out = [f"{name} “{value.strip()}”" for name, value in (
        ("kind", type_), ("reference no.", reference_number), ("issued by", issued_by))
        if (value or "").strip()]
    limits = [m for m in maxima if m is not None]
    return out + ([f"{len(limits)} limit{'s' * (len(limits) != 1)}"] if limits else [])


def set_kind(session: Session, permit_id: int, kind: str, *, drop_permit_only: bool = False) -> None:
    """Say what an entry is. Making it a project is refused while it holds what only a permit
    has, unless the caller has the user's word that this may go."""
    permit = session.get(Permit, permit_id)
    if permit is None:
        raise ValueError("This entry no longer exists.")
    if kind not in (PERMIT, PROJECT):
        raise ValueError(f"unknown kind {kind!r}")
    if kind == PROJECT:
        lost = permit_only(permit.type, permit.reference_number, permit.issued_by,
                           [t.maximum for t in permit.taxa])
        if lost and not drop_permit_only:
            raise ValueError("A project cannot have: " + ", ".join(lost))
        permit.type = permit.reference_number = permit.issued_by = None
        for row in list(permit.taxa):
            if row.taxon_id is None:
                permit.taxa.remove(row)
            else:
                row.maximum = None
    permit.kind, permit.updated_at = kind, _utcnow()
    session.flush()


def known_types(session: Session) -> list[str]:
    """Kinds of permit used before, as suggestions."""
    return sorted({t for (t,) in session.query(Permit.type) if t}, key=str.casefold)


def _day(value: str | None, what: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat() if len(value) == 10 else _bad_day(what)
    except ValueError:
        _bad_day(what)


def _bad_day(what: str):
    raise ValueError(f"{what}: a full date is needed, e.g. 2026-04-01.")


def save_permit(session: Session, permit_id: int | None, data: PermitInput) -> Permit:
    """Create or change a permit. The user's decisions and its documents stay as they are."""
    title = (data.title or "").strip()
    if not title:
        raise ValueError("Title is missing.")
    if data.kind not in (PERMIT, PROJECT):
        raise ValueError("Permit or project? Choose one.")
    if data.kind == PROJECT and (lost := permit_only(
            data.type, data.reference_number, data.issued_by, [r.maximum for r in data.include])):
        raise ValueError("A project cannot have: " + ", ".join(lost))
    if data.mode not in (AUTO, MANUAL):
        raise ValueError(f"unknown mode {data.mode!r}")
    first, last = _day(data.date_from, "from"), _day(data.date_to, "to")
    if first and last and first > last:
        raise ValueError("The time frame ends before it begins.")
    for row in data.include:
        if row.taxon_id is None and row.maximum is None:
            raise ValueError("A row under Taxa and limits has neither a taxon nor a number.")
        if row.maximum is not None and row.maximum < 1:
            raise ValueError("A limit must be at least 1.")
    now = _utcnow()
    permit = session.get(Permit, permit_id) if permit_id is not None else Permit(created_at=now)
    if permit is None:
        raise ValueError("This permit no longer exists.")

    def _text(value: str | None) -> str | None:
        return (value or "").strip() or None

    permit.title, permit.kind, permit.mode = title, data.kind, data.mode
    permit.type = _text(data.type) if data.kind == PERMIT else None
    permit.reference_number = _text(data.reference_number)
    permit.issued_by, permit.remarks = _text(data.issued_by), _text(data.remarks)
    permit.date_from, permit.date_to = first, last
    permit.area_wkt, permit.area_name = data.area_wkt or None, data.area_name or None
    permit.area_source = data.area_source or None
    # One that is stored already is not looked at again: it may be broken, and only the title be changed.
    if data.explore_filter is None:
        permit.explore_filter = None
    elif permit.explore_filter is None or json.loads(permit.explore_filter) != data.explore_filter:
        if not any(g["facets"] for g in data.explore_filter["groups"]) and data.explore_filter["id_scope"] != ["past"]:
            raise ValueError("The filter from Explore is empty: it would find the whole collection.")
        saved_searches.refuse_what_is_not_found_again(
            session, data.explore_filter["groups"], NOT_BY_A_LIST)
        permit.explore_filter = json.dumps(data.explore_filter)
    permit.updated_at = now
    session.add(permit)
    permit.people.clear()
    permit.taxa.clear()
    session.flush()
    stamps = {"created_at": now, "updated_at": now}
    permit.people.extend(PermitPerson(person_id=p, **stamps) for p in dict.fromkeys(data.people))
    permit.taxa.extend(PermitTaxon(kind="include", taxon_id=r.taxon_id, maximum=r.maximum, **stamps)
                       for r in data.include)
    permit.taxa.extend(PermitTaxon(kind="except", taxon_id=t, **stamps)
                       for t in dict.fromkeys(data.excepted))
    session.flush()
    return permit


def decide(session: Session, permit_id: int, co_ids, decision: str | None) -> None:
    """Record the user's word on specimens: ``ADDED``, ``EXCLUDED``, or None to take it back."""
    if session.get(Permit, permit_id) is None:
        raise ValueError("This permit no longer exists.")
    now = _utcnow()
    for co_id in dict.fromkeys(co_ids):
        row = session.query(PermitSpecimen).filter_by(
            permit_id=permit_id, collection_object_id=co_id).first()
        if decision is None:
            if row is not None:
                session.delete(row)
        elif row is None:
            session.add(PermitSpecimen(permit_id=permit_id, collection_object_id=co_id,
                                       decision=decision, created_at=now, updated_at=now))
        else:
            row.decision, row.updated_at = decision, now
    session.flush()


# REVIEW 0.2.1: What the user excluded must stay excluded when many records are added at once. Is there any
# way of adding that goes around this?
def new_of(session: Session, permit_id: int, co_ids) -> tuple[list[int], list[int]]:
    """(to be added, excluded by the user) of many added at once, not looked at one by one: what belongs to it already
    stays as it is, and so does what the user excluded."""
    belongs = {e.facts.co_id for e in view_of(session, permit_id).entries if e.group in (COVERED, NOT_COVERED, ADDED)}
    # From the decisions: when nothing is found by filters, the entries do not say it.
    out = {i for i, d in decisions(session, permit_id).items() if d == EXCLUDED}
    co_ids = list(dict.fromkeys(co_ids))
    new = [i for i in co_ids if i not in belongs and i not in out]
    return new, [i for i in co_ids if i in out]


def added_to(session: Session, co_id: int) -> list[int]:
    """The permits the user put this specimen to."""
    return [i for (i,) in session.query(PermitSpecimen.permit_id).filter_by(
        collection_object_id=co_id, decision=ADDED).order_by(PermitSpecimen.permit_id)]


def set_added(session: Session, co_id: int, permit_ids, *, loaded) -> None:
    """Store what the user changed in a form that was opened with the permits ``loaded``.
    Decisions made elsewhere while it was open stay as they are."""
    now, loaded, before = set(permit_ids), set(loaded), set(added_to(session, co_id))
    for permit_id in (loaded - now) & before:
        decide(session, permit_id, [co_id], None)
    for permit_id in now - loaded - before:
        decide(session, permit_id, [co_id], ADDED)


def find_catalog_numbers(session: Session, text: str, *,
                         repository_id: int | None = None) -> tuple[list[int], list[str]]:
    """Specimens for typed or pasted catalog numbers: (ids, what is wrong with the rest).
    A number is unique only within its collection, so one found twice is not guessed;
    ``repository_id`` looks only in that collection. "EXC-12" is taken as shown, too."""
    from app.services import record_find
    known = record_find.numbers(session, repository_id=repository_id)
    whole = (text or "").strip()                # "2024,12" may be one number
    pieces = [whole] if whole in known else [
        p.strip() if p.strip() in known else " ".join(p.split())        # any kind of space, unless stored so
        for p in re.split(r"[,;|\t\r\n]+", whole)]
    found, problems = [], []
    for piece in filter(None, pieces):
        # Whole first: "EXC 2024 12" is one number, and its "12" may be somebody else's.
        for number in [piece] if piece in known or " " not in piece else \
                batch_ops.split_catalog_numbers(session, piece, repository_id):
            ids = known.get(number, ())
            if len(ids) == 1:
                found.append(ids[0])
            else:
                problems.append(f"{number} can mean {len(ids)} collection objects; add it in Records" if ids else
                                f"{number} not found")
    return list(dict.fromkeys(found)), list(dict.fromkeys(problems))


def add_document(session: Session, permit_id: int, data: bytes, filename: str) -> PermitDocument:
    """Store a scan in the media store and put it to the permit (once)."""
    return documents.add(session, PermitDocument, "permit_id", permit_id, data, filename)


def remove_document(session: Session, document_id: int) -> str | None:
    """Take a document off its permit. Returns the file to delete after the commit, or None."""
    return documents.remove(session, PermitDocument, document_id)


def delete_permit(session: Session, permit_id: int) -> list[str]:
    """Delete a permit with its decisions; no specimen is touched. Returns the files to delete
    after the commit, as ``remove_document`` does."""
    permit = session.get(Permit, permit_id)
    if permit is None:
        return []
    files = [remove_document(session, d.id) for d in list(permit.documents)]
    session.expire(permit)
    session.delete(permit)
    session.flush()
    return [f for f in files if f]
