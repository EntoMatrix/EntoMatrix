from __future__ import annotations

import math
from dataclasses import dataclass

from sqlalchemy import exists, func, inspect as sa_inspect, or_, select
from sqlalchemy.orm import Session

from app.models import CollectingEvent, CollectingEventCollector
from app.models.person import Person
from app.models.habitat import Habitat
from app.models.geography import Country, StateProvince, County, Island
from app.models.base import _utcnow
from app.services.label_text import format_locality_label
from app.services.same_name import by_name

_FLOAT_ATTRS = frozenset({
    "decimal_latitude",
    "decimal_longitude",
    "coordinate_uncertainty_in_meters",
    "coordinate_precision",
    "minimum_elevation_in_meters",
    "maximum_elevation_in_meters",
})

_ELEV_MIN, _ELEV_MAX = "minimum_elevation_in_meters", "maximum_elevation_in_meters"


def _mirror_single_elevation(get, put) -> None:
    """One elevation given → it is an exact elevation, not an open range: copy it into the
    empty bound so min == max (decided 2026-10-20). Applied on every event write."""
    lo, hi = get(_ELEV_MIN), get(_ELEV_MAX)
    if lo is None and hi is not None:
        put(_ELEV_MIN, hi)
    elif hi is None and lo is not None:
        put(_ELEV_MAX, lo)


# Free-text event field names that are actually FK-backed geography vocabularies.
# The form / importer pass them as names; resolve name → *_id (get_or_create) in one
# place so every write path is covered. administrative_region has no DwC term.
_GEO_TEXT_TO_FK = {
    "country":               "country_id",
    "state_province":        "state_province_id",
    "administrative_region": "administrative_region_id",
    "county":                "county_id",
    "island":                "island_id",
}


def _resolve_geo_fields(session: Session, fields: dict) -> dict:
    """Convert any geography NAME keys in `fields` to their FK *_id (creating the
    vocab row when needed; blank → None). Mutates and returns `fields`.

    Also consumes the non-column keys `country_iso` / `state_province_iso`, which identify
    *which* vocab row a name means (Limburg BE-VLI vs NL-LI) — neither is an event column.
    """
    from app.services.vocabularies import (
        country_vocab, state_province_vocab, administrative_region_vocab,
        county_vocab, island_vocab,
    )
    vocabs = {
        "country": country_vocab, "state_province": state_province_vocab,
        "administrative_region": administrative_region_vocab,
        "county": county_vocab, "island": island_vocab,
    }
    # ISO codes for the two code-bearing vocabs. A row's identity is (name, code), so an
    # exact match is reused and anything else creates a new row — never a mutation of an
    # existing row, never a refused save. "Limburg" (BE-VLI) and "Limburg" (NL-LI) coexist;
    # a hand-typed uncoded "Limburg" is a third row the user can merge later. Migration 0056.
    # The form always says which row was picked, "" = the one without a code; an import says nothing.
    state_picked = "state_province_iso" in fields
    state_iso = (fields.pop("state_province_iso", "") or "").strip().upper()
    # The country's code identifies its vocab row. There is no event column to fall back on:
    # dwc:countryCode was dropped in 0057 because a stored copy drifted from country.iso_code
    # (`Germany` could carry `FR`). The DwC export derives it from the row.
    country_iso = (fields.pop("country_iso", "") or "").strip().upper()
    _check_state_inside_country(country_iso, state_iso)

    codes = {"state_province": state_iso, "country": country_iso}

    # A countryCode with no country name must not be dropped: a DwC file may carry
    # countryCode on a row whose `country` column is blank. `... if val else None`
    # below would skip such a row and silently discard the code, so materialise the
    # country by deriving its name from the code first. ISO 3166-1 alpha-2 is an
    # unambiguous standard, so this is a lookup, not a guess (CLAUDE.md "no hardcoded
    # country codes"). **Country only** — ISO 3166-2 subdivision names are never
    # derived (the 40 shared names are the whole reason the strict identity exists),
    # and `country.name` is NOT NULL so a code-only row is not representable anyway.
    if country_iso and not (fields.get("country") or "").strip():
        derived = _country_name_from_iso(country_iso)
        if not derived:
            raise ValueError(f"countryCode {country_iso!r} is no country of ISO 3166-1, and no country is given: "
                             "give the country, or leave the code out.")
        fields["country"] = derived

    for name_key, id_key in _GEO_TEXT_TO_FK.items():
        if name_key in fields:
            val = (fields.pop(name_key) or "").strip()
            code = codes.get(name_key) or None
            if name_key == "state_province" and val and not code:
                row = _uncoded_state(session, vocabs[name_key], val, country_iso, state_picked)
            else:
                row = vocabs[name_key].get_or_create(session, val, code=code) if val else None
            if name_key == "country" and row:
                country_iso = country_iso or row.iso_code or ""     # a country given by its name alone
            fields[id_key] = row.id if row else None
    return fields


def _uncoded_state(session: Session, vocab, name: str, country_iso: str, picked: bool):
    """The row of a state given without a code, never the one of that name in another country (Florida:
    US-FL, and in Puerto Rico without a code). ``picked``: the row without a code was chosen as such."""
    if country_iso and not picked:
        here = [r for r in by_name(session.query(vocab.model), vocab.model.name, name)
                if (r.iso_code or "").split("-", 1)[0] == country_iso]
        if len(here) == 1:
            return here[0]
    row = vocab.get_or_create(session, name)
    if country_iso and row.iso_code and row.iso_code.split("-", 1)[0] != country_iso:
        row = vocab.create(session, name=name, code=None)
    return row


def _country_name_from_iso(iso_code: str) -> str | None:
    """The ISO 3166-1 English short name for an alpha-2 code, or None if unknown.

    Uses pycountry (the sanctioned source; never a hand-rolled dict). The name matches
    the geocoder's `name:en` for the common cases (`DE` → "Germany", `GB` → "United
    Kingdom"), so a derived row folds cleanly with a geocoded one of the same country.
    """
    import pycountry
    rec = pycountry.countries.get(alpha_2=iso_code.strip().upper())
    return rec.name if rec else None


def _check_state_inside_country(country_iso: str, state_iso: str) -> None:
    """An ISO 3166-2 code begins with the ISO 3166-1 code of its country, by definition.

    So `DE-BY` in country `GR` is not a matter of taste — it is a contradiction the codes
    themselves expose, and it means the event names a state outside its country. Refuse the
    save rather than store an impossible locality (CLAUDE.md §2). Only checked when *both*
    codes are known; an uncoded row asserts nothing and is left alone.
    """
    if not (country_iso and state_iso):
        return
    prefix = state_iso.split("-", 1)[0]
    if prefix != country_iso:
        raise ValueError(
            f"stateProvince {state_iso} lies in country {prefix}, not in {country_iso}. "
            "A state cannot be outside its country — fix the country or the state.")


@dataclass(frozen=True)
class EventOption:
    id: int
    summary: str


def format_event_summary(event: CollectingEvent) -> str:
    """One-line label for the picker dropdown."""
    summary = format_locality_label(event, html=False)
    return summary or f"Event #{event.id}"


def collected_by(person_condition):
    """SQL: one of the event's collectors, first or further, meets ``person_condition``
    (a condition on ``Person``). The one spelling of "collected by"."""
    return or_(
        exists().where(Person.id == CollectingEvent.recorded_by_id, person_condition)
        .correlate(CollectingEvent),
        exists().where(CollectingEventCollector.collecting_event_id == CollectingEvent.id,
                       Person.id == CollectingEventCollector.person_id, person_condition)
        .correlate(CollectingEvent))


def search_collecting_events(
    session: Session, query: str, limit: int = 1000
) -> list[EventOption]:
    """Search across all text-bearing locality/date/collector fields.
    Empty query returns most-recently-updated `limit` events (#145) — an edited event
    resurfaces, not just a freshly created one; ties broken by id."""
    q = session.query(CollectingEvent)
    if query.strip():
        pat = f"%{query.strip()}%"
        q = (
            q.outerjoin(Habitat, Habitat.id == CollectingEvent.habitat_id)
            .outerjoin(Country, Country.id == CollectingEvent.country_id)
            .outerjoin(StateProvince, StateProvince.id == CollectingEvent.state_province_id)
            .outerjoin(County, County.id == CollectingEvent.county_id)
            .outerjoin(Island, Island.id == CollectingEvent.island_id)
            .filter(
                CollectingEvent.municipality.ilike(pat)
                | CollectingEvent.locality.ilike(pat)
                | CollectingEvent.verbatim_locality.ilike(pat)
                | CollectingEvent.event_date.ilike(pat)
                | CollectingEvent.verbatim_event_date.ilike(pat)
                | collected_by(Person.full_name.ilike(pat))
                | Habitat.name.ilike(pat)
                | Country.name.ilike(pat)
                | StateProvince.name.ilike(pat)
                | County.name.ilike(pat)
                | Island.name.ilike(pat)
            )
        )
    q = q.order_by(CollectingEvent.updated_at.desc(), CollectingEvent.id.desc()).limit(limit)
    return [EventOption(id=e.id, summary=format_event_summary(e)) for e in q]


def event_option(session: Session, event_id: int) -> EventOption | None:
    """The one event as the search offers it, also if it is too old to be among those; None if it is gone."""
    ev = session.get(CollectingEvent, event_id)
    return ev and EventOption(id=ev.id, summary=format_event_summary(ev))


# What "Reuse locality" copies, by form field name: where, never when / who / how.
PLACE_FIELDS = (
    "country", "country_iso", "state_province", "state_province_iso",
    "administrative_region", "county", "municipality", "island",
    "locality", "verbatim_locality",
    "decimal_latitude", "decimal_longitude", "coordinate_uncertainty_in_meters",
    "minimum_elevation_in_meters", "maximum_elevation_in_meters",
)


@dataclass(frozen=True)
class LocalityOption:
    event_id: int          # the latest event at this place; the copy is taken from it
    summary: str


def _place_summary(ev: CollectingEvent) -> str:
    parts = [o.name for o in (ev.country_obj, ev.state_province_obj,
                              ev.administrative_region_obj, ev.county_obj) if o]
    parts += [ev.municipality, ev.island_obj.name if ev.island_obj else None,
              ev.locality, ev.verbatim_locality]
    out = ", ".join(p for p in parts if p)
    extra = []
    if ev.decimal_latitude is not None and ev.decimal_longitude is not None:
        coords = f"{ev.decimal_latitude:.4f}, {ev.decimal_longitude:.4f}"
        if ev.coordinate_uncertainty_in_meters is not None:
            coords += f" ±{ev.coordinate_uncertainty_in_meters:g} m"
        extra.append(coords)
    elev = [f"{e:g}" for e in (ev.minimum_elevation_in_meters,
                               ev.maximum_elevation_in_meters) if e is not None]
    if elev:
        extra.append(f"elev. {'–'.join(dict.fromkeys(elev))} m")
    return f"{out} ({'; '.join(extra)})".strip() if extra else out


# Two events share a place only when all of these are equal.
_PLACE_COLUMNS = (
    "country_id", "state_province_id", "administrative_region_id", "county_id", "island_id",
    "municipality", "locality", "verbatim_locality", "decimal_latitude", "decimal_longitude",
    "coordinate_uncertainty_in_meters", "minimum_elevation_in_meters",
    "maximum_elevation_in_meters",
)


def _place_key(ev: CollectingEvent) -> tuple:
    return tuple(getattr(ev, c) for c in _PLACE_COLUMNS)


def place_is_confidential(session: Session, event_id: int) -> bool:
    """True if any event at the place of ``event_id`` (itself included) is confidential."""
    ev = session.get(CollectingEvent, event_id)
    if ev is None:
        raise ValueError(f"CollectingEvent {event_id} not found")
    return session.query(CollectingEvent.id).filter(
        CollectingEvent.confidential == 1,
        *(getattr(CollectingEvent, c).is_not_distinct_from(v)
          for c, v in zip(_PLACE_COLUMNS, _place_key(ev))),
    ).first() is not None


def locality_options(session: Session) -> list[LocalityOption]:
    """Every distinct place among the events, the most recently used first.

    Two events share a place only when ALL place columns are equal; two places that read
    the same (they differ in a far decimal, or an ISO code) are told apart by event number.
    An event with no place data at all offers nothing to reuse."""
    places: dict[tuple, list[CollectingEvent]] = {}
    for ev in session.query(CollectingEvent).order_by(
            CollectingEvent.updated_at.desc(), CollectingEvent.id.desc()):
        key = _place_key(ev)
        if any(v not in (None, "") for v in key):
            places.setdefault(key, []).append(ev)
    texts = [_place_summary(evs[0]) for evs in places.values()]
    return [
        LocalityOption(
            event_id=evs[0].id,
            summary=(f"{txt} — event #{evs[0].id}" if texts.count(txt) > 1 else txt))
        for txt, evs in zip(texts, places.values())
    ]


def place_snapshot(session: Session, event_id: int) -> dict | None:
    """Only the PLACE_FIELDS of ``event_form_snapshot``; None if the event is gone."""
    snap = event_form_snapshot(session, event_id)
    return None if snap is None else {k: snap[k] for k in PLACE_FIELDS}


@dataclass(frozen=True)
class RecentEventRow:
    id: int
    summary: str
    confidential: bool
    n_specimens: int


def recent_events(session: Session, limit: int = 10) -> list[RecentEventRow]:
    """Latest `limit` events by updated_at, with confidentiality + specimen count —
    richer than EventOption (whose plain-text search dropdown has no use for either
    and would pay a per-row count query for up to 1000 rows for nothing). For the
    Records "recently updated events" list (#145/#176), rendered through the same
    rs.event_html the rest of the app uses, so a confidential event still shows its
    padlock here."""
    from app.models import CollectionObject as _CO
    from sqlalchemy import func

    rows = (
        session.query(CollectingEvent, func.count(_CO.id))
        .outerjoin(_CO, _CO.collecting_event_id == CollectingEvent.id)
        .group_by(CollectingEvent.id)
        .order_by(CollectingEvent.updated_at.desc(), CollectingEvent.id.desc())
        .limit(limit)
        .all()
    )
    return [
        RecentEventRow(
            id=ev.id, summary=format_event_summary(ev),
            confidential=bool(ev.confidential), n_specimens=n,
        )
        for ev, n in rows
    ]


def get_event(session: Session, event_id: int) -> CollectingEvent | None:
    return session.get(CollectingEvent, event_id)


def event_form_snapshot(session: Session, event_id: int) -> dict | None:
    """Snapshot an event into the dict shape build_collecting_event_form.load()
    expects (keys = the form's field names + recorded_by full_name).

    Built inside the session so the lazy recorded_by_person relationship resolves
    before the event detaches (avoids DetachedInstanceError). Returns None if the
    event is missing."""
    ev = session.get(CollectingEvent, event_id)
    if ev is None:
        return None
    return {
        "country":                          ev.country_obj.name if ev.country_obj else None,
        "country_iso":                      ev.country_obj.iso_code if ev.country_obj else None,
        "state_province":                   ev.state_province_obj.name if ev.state_province_obj else None,
        "state_province_iso":               ev.state_province_obj.iso_code if ev.state_province_obj else None,
        "administrative_region":            ev.administrative_region_obj.name if ev.administrative_region_obj else None,
        "county":                           ev.county_obj.name if ev.county_obj else None,
        "municipality":                     ev.municipality,
        "island":                           ev.island_obj.name if ev.island_obj else None,
        "locality":                         ev.locality,
        "verbatim_locality":                ev.verbatim_locality,
        "event_date":                       ev.event_date,
        "verbatim_event_date":              ev.verbatim_event_date,
        "decimal_latitude":                 ev.decimal_latitude,
        "decimal_longitude":                ev.decimal_longitude,
        "coordinate_uncertainty_in_meters": ev.coordinate_uncertainty_in_meters,
        "minimum_elevation_in_meters":      ev.minimum_elevation_in_meters,
        "maximum_elevation_in_meters":      ev.maximum_elevation_in_meters,
        "habitat":                          ev.habitat_obj.name if ev.habitat_obj else None,
        "sampling_protocol":                ev.sampling_protocol_obj.name if ev.sampling_protocol_obj else None,
        "field_number":                     ev.field_number,
        "verbatim_label":                   ev.verbatim_label,
        "recorded_by": ev.recorded_by,
        "collectors": [p.full_name for p in ev.collectors],
        "confidential": ev.confidential,
    }


def update_collecting_event(session: Session, event_id: int, **fields) -> CollectingEvent:
    """Update fields on an existing CollectingEvent. Empty string → None."""
    ev = session.get(CollectingEvent, event_id)
    if ev is None:
        raise ValueError(f"CollectingEvent {event_id} not found")
    further = fields.pop("further_recorded_by_ids", None)
    _resolve_geo_fields(session, fields)
    _reject_unknown_event_keys(fields)
    if further is not None:
        _set_further_collectors(session, ev, [])      # or the new first one may still be here
    for attr, val in fields.items():
        if val == "":
            val = None
        if val is not None and attr in _FLOAT_ATTRS:
            val = _number(attr, val)
        setattr(ev, attr, val)
    _mirror_single_elevation(lambda a: getattr(ev, a), lambda a, v: setattr(ev, a, v))
    ev.updated_at = _utcnow()
    session.flush()
    if further:
        _set_further_collectors(session, ev, further)
    return ev


def _set_further_collectors(session: Session, ev: CollectingEvent, person_ids) -> None:
    """Replace the second, third … collector. The first (``recorded_by_id``) must be stored."""
    if ev.further_collectors:
        ev.further_collectors.clear()
        session.flush()               # the old rows go before new ones claim their places
    now = _utcnow()
    for position, pid in enumerate(person_ids, start=2):
        ev.further_collectors.append(CollectingEventCollector(
            person_id=pid, position=position, created_at=now, updated_at=now))
    session.flush()


def count_co_at_event(session: Session, event_id: int) -> int:
    """Number of CollectionObjects linked to this event."""
    from app.models import CollectionObject as _CO
    return session.query(_CO).filter(_CO.collecting_event_id == event_id).count()


def count_sightings_at_event(session: Session, event_id: int) -> int:
    """Field observations at this event that stand for themselves. The host of a specimen is one
    too, but it belongs to that specimen: it shares nothing with anybody else."""
    from app.models import BiologicalAssociation as _BA, FieldOccurrence as _FO
    return session.query(_FO).filter(
        _FO.collecting_event_id == event_id,
        ~session.query(_BA).filter(_BA.object_field_occurrence_id == _FO.id).exists()).count()


def users_text(n_specimens: int, n_observations: int) -> str:
    """"3 specimens and 1 observation", what an event is shared by."""
    parts = [f"{n} {word}{'s' * (n != 1)}" for n, word in
             ((n_specimens, "collection object"), (n_observations, "field occurrence")) if n]
    return " and ".join(parts) or "0 collection objects"


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two lat/lon points."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_events(session: Session, event_id: int, n: int = 5) -> list[dict]:
    """The ``n`` geographically closest OTHER collecting events (both must have coordinates).

    Returns ``[{id, label, distance_m, n_specimens}, …]`` nearest first. SQLite has no
    spatial functions, but the event count is small enough that a haversine over every
    coordinate-bearing event and a sort is instant.
    """
    ev = session.get(CollectingEvent, event_id)
    if ev is None or ev.decimal_latitude is None or ev.decimal_longitude is None:
        return []
    lat0, lon0 = ev.decimal_latitude, ev.decimal_longitude
    others = (session.query(CollectingEvent)
              .filter(CollectingEvent.id != event_id,
                      CollectingEvent.decimal_latitude.isnot(None),
                      CollectingEvent.decimal_longitude.isnot(None))
              .all())
    scored = sorted(
        ((_haversine_m(lat0, lon0, o.decimal_latitude, o.decimal_longitude), o) for o in others),
        key=lambda t: t[0])
    out = []
    for dist, o in scored[:n]:
        out.append({
            "id": o.id,
            "label": format_locality_label(o) or f"Event #{o.id}",
            "distance_m": dist,
            "n_specimens": count_co_at_event(session, o.id),
        })
    return out


def find_events_at(session: Session, latitude: float | None, longitude: float | None,
                   event_date: str | None) -> list[dict]:
    """Existing events with IDENTICAL coordinates and eventDate — and nothing else.

    The Digitize check panel's "this event may already exist" suggestion. Every other
    column is deliberately ignored: this only *suggests* a candidate for the user to
    examine, unlike ``get_or_create_exact_event``, which decides reuse on its own and so
    demands a 100% match. An incomplete key (no date, or not both coordinates) matches
    nothing — two blanks are not "identical".

    Returns ``[{id, label, n_specimens}, …]``, most recently updated first.
    """
    date = (event_date or "").strip()
    if latitude is None or longitude is None or not date:
        return []
    rows = (session.query(CollectingEvent)
            .filter(CollectingEvent.decimal_latitude == float(latitude),
                    CollectingEvent.decimal_longitude == float(longitude),
                    CollectingEvent.event_date == date)
            .order_by(CollectingEvent.updated_at.desc(), CollectingEvent.id.desc())
            .all())
    return [{"id": e.id, "label": format_event_summary(e),
             "n_specimens": count_co_at_event(session, e.id)} for e in rows]


def _copy_event(session: Session, old_ev: CollectingEvent) -> CollectingEvent:
    from sqlalchemy import inspect as _inspect
    new_ev = CollectingEvent(created_at=_utcnow(), updated_at=_utcnow())
    skip = {"id", "created_at", "updated_at"}
    for col_attr in _inspect(CollectingEvent).mapper.column_attrs:
        if col_attr.key in skip:
            continue
        setattr(new_ev, col_attr.key, getattr(old_ev, col_attr.key))
    session.add(new_ev)
    session.flush()
    _set_further_collectors(session, new_ev, [c.person_id for c in old_ev.further_collectors])
    return new_ev


def hosts_at_its_event(co) -> tuple[list, list]:
    """The hosts of a collection object at its event: those observed for it alone, which go where it goes, and those
    another one names too, which stay."""
    hosts = {a.object_field_occurrence for a in co.subject_associations} - {None}
    hosts = [h for h in hosts if h.collecting_event_id == co.collecting_event_id]
    own = [h for h in hosts if all(x.subject_collection_object_id == co.id for x in h.object_associations)]
    return own, [h for h in hosts if h not in own]


def _record(session: Session, kind: str, record_id: int):
    from app.models import CollectionObject as _CO, FieldOccurrence as _FO
    row = session.get({"collection_object": _CO, "field_occurrence": _FO}[kind], record_id)
    if row is None:
        raise ValueError(f"{kind} {record_id} not found")
    if kind == "field_occurrence" and row.object_associations:
        raise ValueError("The host of a collection object shares its event.")
    return row


def relink_event(session: Session, kind: str, record_id: int, ev_id: int) -> None:
    """Another event for a collection object (with the hosts observed for it alone) or a field occurrence of its own.
    Its event so far stays, also if nothing uses it any more."""
    record = _record(session, kind, record_id)
    if session.get(CollectingEvent, ev_id) is None:
        raise ValueError("That event no longer exists.")
    for row in [record, *(hosts_at_its_event(record)[0] if kind == "collection_object" else [])]:
        row.collecting_event_id = ev_id
        row.updated_at = _utcnow()
    session.flush()


def copy_and_relink_event(session: Session, kind: str, record_id: int) -> int:
    """An event of its own, which begins as a copy; the one so far is untouched. Returns the new event id."""
    record = _record(session, kind, record_id)
    if record.collecting_event_id is None:
        raise ValueError("It has no collecting event to detach")
    new_id = _copy_event(session, record.collecting_event).id
    relink_event(session, kind, record_id, new_id)
    return new_id


def _reject_unknown_event_keys(fields: dict) -> None:
    """Fail loudly on any key that is not a real collecting_event column (after geo
    name→id resolution). A NAME key that a caller forgot to resolve — e.g.
    ``recorded_by`` instead of ``recorded_by_id`` — would otherwise be silently
    dropped by the setattr loop, losing data with no warning (#61; "never skip
    silently")."""
    valid = {c.key for c in sa_inspect(CollectingEvent).mapper.column_attrs}
    unknown = set(fields) - valid
    if unknown:
        raise ValueError(
            "unknown collecting_event field(s): " + ", ".join(sorted(unknown))
            + " — resolve any name key to its FK id (e.g. recorded_by → recorded_by_id) "
            "before saving.")


# Columns that are not part of an event's identity for create/matching purposes.
_EVENT_IDENTITY_SKIP = frozenset({"id", "created_at", "updated_at"})
# Columns whose "unset" stored value is not NULL but a default, so an exact-match
# comparison must treat a missing field as the default, not as NULL.
_EVENT_COLUMN_DEFAULTS = {"geodetic_datum": "WGS84", "confidential": 0}


def _event_data_columns() -> list[str]:
    return [c.key for c in sa_inspect(CollectingEvent).mapper.column_attrs
            if c.key not in _EVENT_IDENTITY_SKIP]


def _number(attr: str, value) -> float:
    """A bad one (a typo like "48,1") refuses the save, so that it is corrected and not silently
    left out (#62). "nan" is a float, too, but SQLite stores it as nothing (#201)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number):
        raise ValueError(f"{attr.replace('_', ' ')} must be a number (got {value!r}).")
    return number


def _normalize_event_fields(session: Session, fields: dict) -> dict:
    """Resolve geo names → FK ids, coerce '' → None and numeric strings → float,
    and return a full ``{column: stored_value}`` map covering *every* data column
    (an unset column takes its default: None, or WGS84 / 0).

    This is exactly what a row created from `fields` stores, so the one map drives
    both the insert and the 100%-identical match — there is no second place the
    normalisation could drift."""
    _resolve_geo_fields(session, fields)
    _reject_unknown_event_keys(fields)
    target: dict = {}
    for col in _event_data_columns():
        raw = fields.get(col)
        if raw is None or raw == "":
            target[col] = _EVENT_COLUMN_DEFAULTS.get(col)
        elif col in _FLOAT_ATTRS:
            target[col] = _number(col, raw)
        else:
            target[col] = raw
    _mirror_single_elevation(target.get, target.__setitem__)
    return target


def _insert_event(session: Session, target: dict, further=()) -> CollectingEvent:
    ce = CollectingEvent(created_at=_utcnow(), updated_at=_utcnow())
    for col, val in target.items():
        if val is not None:
            setattr(ce, col, val)
    session.add(ce)
    session.flush()
    if further:
        _set_further_collectors(session, ce, further)
    return ce


def create_collecting_event(session: Session, **fields) -> CollectingEvent:
    """Insert a new collecting_event. Coerces '' -> None and str -> float for
    numeric columns. ISO-8601 date strings are stored as-is.

    ``further_recorded_by_ids``: the second, third … collector (``persons.recorded_by_ids``)."""
    further = fields.pop("further_recorded_by_ids", None) or []
    return _insert_event(session, _normalize_event_fields(session, fields), further)


def get_or_create_exact_event(
    session: Session, **fields
) -> tuple[CollectingEvent, bool]:
    """Reuse an existing collecting_event that is **100% identical** to `fields`;
    otherwise create one. Returns ``(event, created)``.

    "Identical" means every data column equals what a new row built from these
    fields would store (`_normalize_event_fields` — same geo resolution, float
    coercion and defaults as the insert), so a match is exact: an event that also
    carries a coordinate, a habitat, or any other filled column the new fields lack
    is *not* reused. Erring toward create is safe (at worst a duplicate, the
    current behaviour); a false match would silently attach a specimen to the wrong
    locality, which this must never do (CLAUDE.md §2).

    Used by Import & Assign so a batch sharing one collecting event does not spawn
    1400 identical event rows. Other create paths keep making fresh events.

    If the DB already holds *several* identical rows (e.g. duplicates created before
    this dedup existed, or by a create path that does not dedup), the **oldest** one
    is reused — deterministically, via ``order_by(id)`` — and no new row is added.
    Pre-existing duplicates are left as they are; this prevents new ones, it does not
    merge old ones.
    """
    further = list(fields.pop("further_recorded_by_ids", None) or [])
    target = _normalize_event_fields(session, fields)
    q = session.query(CollectingEvent)
    for col, val in target.items():
        attr = getattr(CollectingEvent, col)
        q = q.filter(attr.is_(None) if val is None else attr == val)
    # The same people in the same order: exactly these further collectors, and no more.
    C = CollectingEventCollector
    q = q.filter(select(func.count(C.id)).where(C.collecting_event_id == CollectingEvent.id)
                 .correlate(CollectingEvent).scalar_subquery() == len(further))
    for position, pid in enumerate(further, start=2):
        q = q.filter(exists().where(C.collecting_event_id == CollectingEvent.id,
                                    C.person_id == pid, C.position == position)
                     .correlate(CollectingEvent))
    existing = q.order_by(CollectingEvent.id).first()
    if existing is not None:
        return existing, False
    return _insert_event(session, target, further), True
