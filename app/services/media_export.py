"""Pictures and other files leave the app under names one can read (docs/export.md "Pictures and files").

The store names a file by its checksum. Here it is named after the catalog number or the taxon.
`gather` reads what there is, `plan` gives the names (no database, no disk), `write` copies.
"""
from __future__ import annotations

import re
import shutil
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from io import BytesIO
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_config
from app.models import BiologicalAssociation, CollectionObject, FieldOccurrence, MediaAttachment, \
    Person, Repository
from app.services import biological, media as media_svc, record_values, table_export, taxa
from app.services.label_text import format_place

NAMED_AFTER = {"number": "Catalog number", "taxon": "Taxon name", "both": "Taxon name and catalog number",
               "taxonworks": "For TaxonWorks"}
BETWEEN = {"_": "_", "-": "-", ".": ".", " ": "space"}
WITHOUT_NUMBER = {"leave_out": "Leave out", "taxon": "Use the taxon name"}
KINDS = {"Image": "Pictures", "Sound": "Sounds", "Video": "Videos", "Document": "Documents",
         "Sequence": "Sequences", "Other": "Other files"}
# What the files belong to. In this order one that belongs to several is named.
SOURCES = {"collection_object": "Collection objects", "association": "Associated organisms",
           "collecting_event": "Collecting events", "field_occurrence": "Field occurrences"}
LIST_NAME = "media.xlsx"
_HEAD = ("file", "belongs to", "catalogNumber", "collection", "scientificName", "relationship", "associated organism",
         "eventDate", "place", "kind", "caption", "photographer", "licence", "source", "note")
_BELONGS = {"collection_object": "collection object", "association": "associated organism",
            "collecting_event": "collecting event", "field_occurrence": "field occurrence"}


@dataclass(frozen=True)
class Naming:
    after: str = "number"
    between: str = "_"
    without_number: str = "taxon"

    def __post_init__(self):
        if self.after not in NAMED_AFTER or self.between not in BETWEEN or self.without_number not in WITHOUT_NUMBER:
            raise ValueError(f"No such way to name files: {self}")


def naming() -> Naming:
    """The one chosen last; the usual one where config.json holds something else."""
    c = get_config()
    try:
        return Naming(c.media_named_after, c.media_between, c.media_without_number)
    except (ValueError, TypeError):
        return Naming()


# ── the names ────────────────────────────────────────────────────────────────

_QUALIFIERS = {"?": "doubtful"}               # a question mark cannot stand in a file name


def taxon_words(determination) -> str:
    """The name for a file: "cf. Polydrusus formosus", without subgenus and author. The doubt stays
    in it: without it the file would say more than the identification."""
    return _words(determination.taxon, determination.identification_qualifier) if determination else "unidentified"


def _words(taxon, qualifier: str | None) -> str:
    if taxon is None:
        return "unidentified"
    name = taxon.scientific_name or ""
    if (taxon.taxon_rank or "") != "subgenus":
        name = re.sub(r"\s*\([^)]*\)", "", name)
    if qualifier in _QUALIFIERS:
        return f"{_QUALIFIERS[qualifier]} {name}"
    return taxa.compose_name_with_qualifier(name, qualifier)


def _clean(text: str, between: str | None = None) -> str:
    """``text`` as a part of a file name for every system. ``between``: put in place of the spaces."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", text)
    if between is not None:
        text = between.join(re.sub(r"[().\[\]]", " ", text).split())
    return " ".join(text.split()).strip(". ")[:120].rstrip(". ")


def file_name(name: str) -> str:
    """A name a file came with, allowed on every system."""
    out = _clean(Path(name).stem) or "document"
    return f"{'_' if record_values.reserved_name(out) else ''}{out}{_clean(Path(name).suffix)and Path(name).suffix}"


def stem(naming: Naming, number: str | None, taxon: str) -> str | None:
    """The name without its numbering and ending. None: left out, it has no catalog number."""
    number = _clean(number or "")
    name = _clean(taxon, naming.between) or "unidentified"
    if naming.after == "taxon":
        out = name
    elif not number:
        if naming.without_number == "leave_out":
            return None
        out = name
    else:
        out = f"{name}{naming.between}{number}" if naming.after == "both" else number
    return f"_{out}" if record_values.reserved_name(out) else out


def number_files(stems: list[tuple[str, str]], between: str, taken: set[str] = frozenset(),
                 counted: set[int] = frozenset()) -> list[str]:
    """The file names for (stem, ending) in the given order. One file of a stem has just that name,
    several are numbered 1, 2 … (01, 02 … from ten on, to sort well), whatever their ending is; also
    a single one at the places ``counted``. No name stands twice, also where the system does not tell
    capitals apart."""
    keys = [(s.casefold(), i in counted) for i, (s, _) in enumerate(stems)]
    count = Counter(keys)
    used, out = {t.casefold() for t in taken}, [""] * len(stems)
    for i, (s, ending) in enumerate(stems):          # these first: their name cannot give way
        name = f"{s}{ending}"
        if count[keys[i]] == 1 and i not in counted and name.casefold() not in used:
            out[i] = name
            used.add(name.casefold())
    at: dict[tuple, int] = defaultdict(int)
    for i, (s, ending) in enumerate(stems):
        key = keys[i]
        while not out[i]:
            at[key] += 1
            name = f"{s}{between}{at[key]:0{len(str(count[key]))}d}{ending}"
            if name.casefold() not in used:
                out[i] = name
                used.add(name.casefold())
    return out


def number_records(files: list[tuple[str, tuple, str]], between: str, taken: set[str] = frozenset()) -> list[str]:
    """The file names for (stem, record, ending). Where several records have one stem (a taxon name),
    the number of the record comes first, then that of the file: "Curculio_nucum_1_1", "…_1_2",
    "…_2_1". The numbers of the records count within one export only."""
    records: dict[str, dict[tuple, int]] = defaultdict(dict)
    for s, record, _ in files:
        records[s.casefold()].setdefault(record, len(records[s.casefold()]) + 1)
    out, counted = [], set()
    for s, record, ending in files:
        alike = records[s.casefold()]
        if len(alike) > 1:
            s = f"{s}{between}{alike[record]:0{len(str(len(alike)))}d}"
            counted.add(len(out))
        out.append((s, ending))
    return number_files(out, between, taken, counted)


_BESIDES = {"collecting_event": "event", "biological_association": "association", "field_occurrence": "field_occurrence",
            "collection_object": "collection_object"}


def own_stem(naming: Naming, number: str | None, taxon: str) -> str:
    """For a single specimen, saved by hand: without a number always after the taxon."""
    return stem(replace(naming, without_number="taxon"), number, taxon)


def event_stem(naming: Naming, *words: str | None) -> str:
    """For what has no number: "event_2024-05-11_Mittenwald". Cut by its bytes: Linux allows a name 255,
    and a Georgian letter takes three."""
    text = naming.between.join(filter(None, (_clean(w or "", naming.between) for w in words)))
    return text.encode()[:120].decode(errors="ignore")


def sheet_names(files: list[tuple[str, str]], own_kind: str, own: str, naming: Naming) -> list[str]:
    """Names for (target kind, ending) of all files on a sheet: those of its record as in the export,
    those of its event or host with a word for it: "EXC-1_event.jpg"."""
    return number_files([(own if kind == own_kind else f"{own}{naming.between}{_BESIDES[kind]}", ending)
                         for kind, ending in files], naming.between)


# ── what there is ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Item:
    """One file of one record, as it is now. A file that belongs to several is in here for each."""
    co_id: int | None           # the collection object it belongs to, itself or by its associated organism
    number: str | None          # of a collecting event: of all its collection objects here
    collection: str
    taxon: str                  # words for the file name
    name: str                   # as identified, for the list
    path: str                   # in the store
    kind: str
    size: int
    caption: str
    photographer: str
    licence: str
    source: str
    confidential: str           # why, if it is in here although confidential
    of: str = "collection_object"       # SOURCES
    record: tuple[str, int] = ("", 0)   # what it is attached to
    relationship: str = ""
    organism: str = ""          # the associated one, for the list
    words: str = ""             # the same, or the place of an event, for the file name
    date: str = ""
    place: str = ""

    @property
    def ending(self) -> str:
        return Path(self.path).suffix

    @property
    def owner(self) -> tuple[str, int]:
        return ("collection_object", self.co_id) if self.co_id is not None else self.record


@dataclass(frozen=True)
class Found:
    """``left_out`` … : (of, record), to be told only for what is ticked."""
    items: tuple[Item, ...] = ()
    left_out: frozenset = frozenset()       # confidential
    no_consent: frozenset = frozenset()     # … whose collector has not consented (Settings)
    unnamed: frozenset = frozenset()        # (of, path) without the photographer's name: that collector again
    repeated: frozenset = frozenset()       # catalog numbers of several objects in the whole database
    named_unasked: frozenset = frozenset()  # (of, path) with a photographer who has not agreed to be named
    withheld: frozenset = frozenset()       # collection objects that Settings keep from TaxonWorks
    to_check: int = 0                       # as in `table_export.Selection`, but only those with files of any kind
    not_taken: int = 0


not_included = table_export.not_included


def count(marked: frozenset, sources) -> int:
    return len({record for of, record in marked if of in sources})


def gather(session: Session, co_ids=None, *, observation_ids=(), source: str | None = None,
           privacy: table_export.Privacy | None = None) -> Found:
    """The files of the collection objects, their associated organisms and collecting events, and of the field
    occurrences ``observation_ids``; the main picture first. None: of all. Who is left out: as in
    the table (`table_export.select`)."""
    privacy = privacy or table_export.Privacy.from_settings()
    unsure, not_taken = [], []
    if source is not None:
        co_ids, chosen, unsure = table_export.source_ids(session, source)
        not_taken = [] if observation_ids is None else chosen
        observation_ids = chosen if observation_ids is None else ()

    def ids_of(query) -> set[int]:
        return {i for (i,) in query.distinct() if i is not None}
    a, m = BiologicalAssociation, MediaAttachment
    with_files = {kind: ids_of(session.query(getattr(m, column))) for kind, column in media_svc.TARGET_FK.items()}
    events = with_files["collecting_event"]
    objects = with_files["collection_object"] | {
        co_id for i, co_id, fo_id in session.query(a.id, a.subject_collection_object_id, a.object_field_occurrence_id)
        if co_id is not None and (i in with_files["biological_association"] or fo_id in with_files["field_occurrence"])
    } | {i for i, e in session.query(CollectionObject.id, CollectionObject.collecting_event_id) if e in events}
    seen = with_files["field_occurrence"] | {
        i for i, e in session.query(FieldOccurrence.id, FieldOccurrence.collecting_event_id) if e in events}
    selection = table_export.select(
        session, objects if co_ids is None else objects & set(co_ids),
        observation_ids=seen if observation_ids is None else seen & set(observation_ids),
        privacy=privacy)

    files: dict[tuple[str, int], list] = {}
    for kind, ids in with_files.items():
        some = sorted(ids)
        for i in range(0, len(some), 500):
            files |= {(kind, target): found for target, found in media_svc.list_attachments_for_many(
                session, target_kind=kind, target_ids=some[i:i + 500]).items()}
    collections = {r.id: r.collection_full_name for r in session.query(Repository)}
    people = {p.id: p for p in session.query(Person)}
    hidden_people = {p.full_name for p in people.values() if p.confidential}
    hidden_taxa = taxa.confidential_taxa(session)
    out: list[Item] = []
    left_out, no_consent, unnamed, named_unasked = set(), set(), set(), set()

    def add(of: str, target: tuple[str, int], event, blank_name: bool, reasons: tuple[str, ...], **values) -> None:
        # The names the table leaves out are not told here either.
        unasked = {p.full_name for p in event.collectors} if blank_name and event is not None else set()
        for x in files.get(target, ()):
            media, holder, why = x.media, people.get(x.media.rights_holder_id), reasons
            if {media.creator, holder.full_name if holder else None} & hidden_people:
                if privacy.collectors != table_export.NAMED:
                    left_out.add((of, _owner(values, target)))
                    continue
                why = (*reasons, "photographer")
            photographer = media.creator or (holder.full_name if holder else "")
            if photographer in unasked:
                photographer = ""
                unnamed.add((of, media.relative_path))
            elif event is not None and photographer in {p.full_name for p in event.collectors if not (p.confidential or p.consent_approved)}:
                named_unasked.add((of, media.relative_path))
            out.append(Item(
                path=media.relative_path, kind=media.category, size=media.byte_size or 0, caption=x.caption or "",
                photographer=photographer, licence=media.license or "", source=media.source or "",
                confidential=", ".join(dict.fromkeys(why)), of=of, record=target,
                date=(event.event_date if event is not None else "") or "", place=format_place(event), **values))

    def named(determination) -> dict:
        return {"taxon": taxon_words(determination), "name": taxa.compose_name_with_qualifier(
            determination.verbatim_identification or taxa.format_scientific_name(determination.taxon),
            determination.identification_qualifier) if determination else ""}

    at_events: dict[int, list] = defaultdict(list)
    for record, reasons, blank_name in selection.records:
        event = record.collecting_event
        if event is not None and event.id in events:
            at_events[event.id].append((record, reasons, blank_name))
        current = next((d for d in record.determinations if d.is_current), None)
        if isinstance(record, FieldOccurrence):
            add("field_occurrence", ("field_occurrence", record.id), event, blank_name, reasons,
                co_id=None, number=None, collection="", **named(current))
            continue
        values = dict(co_id=record.id, number=record.catalog_number,
                      collection=collections.get(record.repository_id) or "", **named(current))
        add("collection_object", ("collection_object", record.id), event, blank_name, reasons, **values)
        for link in record.subject_associations:
            targets = [t for t in (("biological_association", link.id),
                                   ("field_occurrence", link.object_field_occurrence_id)) if t in files]
            if not targets:
                continue
            host, qualifier = biological.host_taxon(session, link)
            other = link.object_collection_object
            own, taxon = table_export.confidential_reasons(other, hidden_taxa) if other is not None else ([], [])
            if record_values.host_is_confidential(link):
                own.append("associated field occurrence")
            if host is not None and host.id in hidden_taxa:
                taxon = ["taxon"]
            out_of_it, beside, _ = privacy.judge(own, taxon)
            if out_of_it:
                left_out.add(("association", ("collection_object", record.id)))
                continue
            why = (*reasons, *beside)
            for target in targets:
                add("association", target, event, blank_name, why, **values,
                    relationship=link.biological_relationship.name,
                    organism=taxa.compose_name_with_qualifier(taxa.format_scientific_name(host), qualifier)
                    if host is not None else (other.catalog_number or "") if other is not None else "",
                    words=_words(host, qualifier) if host is not None else
                    (other.catalog_number or "") if other is not None else "")
    for event_id, records in at_events.items():
        event = records[0][0].collecting_event
        # Of its records only those reasons that are the event's own; one with others is not told here.
        of_event = {"collecting event", "collector"}
        numbers = [r.catalog_number for r, reasons, _ in records
                   if isinstance(r, CollectionObject) and r.catalog_number and not set(reasons) - of_event]
        why = tuple(x for x in records[0][1] if x in of_event)
        add("collecting_event", ("collecting_event", event_id), event, records[0][2], why,
            co_id=None, number=" | ".join(sorted(numbers)) or None, collection="", taxon="", name="",
            words=event.locality or event.municipality or event.verbatim_locality or f"#{event_id}")

    for records, marked in ((selection.hidden, left_out), (selection.unasked, no_consent)):
        for r in records:
            kind = "field_occurrence" if isinstance(r, FieldOccurrence) else "collection_object"
            if (kind, r.id) in files:
                marked.add((kind, (kind, r.id)))
            if r.collecting_event_id in events and r.collecting_event_id not in at_events:
                marked.add(("collecting_event", ("collecting_event", r.collecting_event_id)))
            if kind == "collection_object" and any(
                    ("biological_association", x.id) in files or
                    ("field_occurrence", x.object_field_occurrence_id) in files for x in r.subject_associations):
                marked.add(("association", (kind, r.id)))
    # This export may hold what Settings keep from TaxonWorks; pictures named for it may not.
    settings, withheld = table_export.Privacy.from_settings(), set()
    if privacy != settings:
        usual = table_export.select(session, [r.id for r, *_ in selection.records if isinstance(r, CollectionObject)],
                                    privacy=settings)
        withheld = {r.id for r in (*usual.hidden, *usual.unasked)}
    number = func.trim(CollectionObject.catalog_number)
    repeated = {n for (n,) in session.query(number).group_by(number).having(func.count() > 1) if n}
    return Found(tuple(out), frozenset(left_out), frozenset(no_consent), frozenset(unnamed), frozenset(repeated),
                 frozenset(named_unasked), frozenset(withheld),
                 len(objects & set(unsure)), len(seen & set(not_taken)))


def _owner(values: dict, target: tuple[str, int]) -> tuple[str, int]:
    return ("collection_object", values["co_id"]) if values["co_id"] is not None else target


# ── which file gets which name ───────────────────────────────────────────────

@dataclass(frozen=True)
class Plan:
    files: tuple[tuple[str, tuple[Item, ...]], ...]     # (file name, the records it belongs to; named after the first)
    left: tuple[tuple[Item, str], ...]      # not copied, and why
    by_taxon: int                           # collection objects named after the taxon for want of a number

    @property
    def size(self) -> int:
        return sum(items[0].size for _, items in self.files)

    @property
    def records(self) -> int:
        return len({i.owner for _, items in self.files for i in items})


NO_NUMBER = "left out: no catalog number"


def plan(found: Found, how: Naming, kinds, sources=("collection_object",)) -> Plan:
    """Every file once, however many records it belongs to."""
    if how.after == "taxonworks":
        return _plan_for_taxonworks(found)
    at = {of: n for n, of in enumerate(SOURCES)}
    files: dict[str, dict] = defaultdict(dict)
    for i in sorted((i for i in found.items if i.kind in kinds and i.of in sources),
                    key=lambda i: (at[i.of], (i.number or i.taxon or i.date).casefold(), i.owner)):
        files[i.path][i.of, i.owner, i.record] = i
    named, left, by_taxon = [], [], set()
    for group in files.values():
        # The field occurrence of an associated organism is one record, also where both are ticked;
        # told as such only where that gives it a name.
        hosts = {i.record for i in group.values() if i.of == "association" and _item_stem(i, how) is not None}
        items = [i for i in group.values() if not (i.of == "field_occurrence" and i.record in hosts)]
        first = next((i for i in items if _item_stem(i, how) is not None), None)
        if first is None:
            left += [(i, NO_NUMBER) for i in items]
            continue
        items.sort(key=lambda i: i is not first)
        others = len({i.owner for i in items if i.of == first.of}) - 1
        more = f"{how.between}and{how.between}{others}{how.between}more" if others else ""
        named.append((_item_stem(first, how) + more, first.owner, first.ending, tuple(items)))
        if how.after != "taxon" and first.co_id is not None and not (first.number or "").strip():
            by_taxon.add(first.owner)
    names = number_records([(s, owner, ending) for s, owner, ending, _ in named], how.between, {LIST_NAME})
    return Plan(tuple(zip(names, (items for *_, items in named))), tuple(left), len(by_taxon))


def _item_stem(i: Item, how: Naming) -> str | None:
    if i.of == "collecting_event":
        return event_stem(how, "event", i.date, i.words)
    if i.of == "field_occurrence":
        return event_stem(how, i.taxon, i.date)
    own = stem(how, i.number, i.taxon)
    if i.of == "association" and own is not None:
        return f"{own}{how.between}{event_stem(how, i.relationship, i.words)}"
    return own


def _plan_for_taxonworks(found: Found) -> Plan:
    """Names for the task "New filename depicting image" (docs/export.md "For TaxonWorks"): a picture gets to the
    collection object whose catalog number is exactly the file name without its ending, capitals
    included (`stub_depiction`, app/models/image.rb:113-135 @ 897f385). So of several of one object
    only one can lie in a folder. A picture that is there already gets no second depiction
    (`deduplicate_create`, image.rb:139), so one of several objects is loaded for the first only.
    What is confidential never goes to TaxonWorks."""
    items = [i for i in found.items if i.of == "collection_object" and i.kind == "Image"]
    has = defaultdict(set)
    for i in items:
        has[(i.number or "").strip()].add(i.owner)
    left, files = [], defaultdict(list)
    for i in sorted(items, key=lambda i: ((i.number or "").casefold(), i.owner)):
        number = (i.number or "").strip()
        why = ("left out: confidential" if i.confidential else "left out: not for TaxonWorks (Settings)"
               if i.co_id in found.withheld else NO_NUMBER if not number else
               "left out: this number stands in several collections" if len(has[number]) > 1 or number in found.repeated else
               "left out: this number cannot be a file name" if _clean(number) != number
               or record_values.reserved_name(number) else "")
        if why:
            left.append((i, why))
        else:
            files[i.path].append(i)
    at: dict[str, int] = defaultdict(int)
    out = []
    for group in files.values():
        number = group[0].number.strip()
        at[number.casefold()] += 1
        n = at[number.casefold()]
        out.append((f"{'' if n == 1 else f'{n}/'}{number}{group[0].ending}", tuple(group)))
    return Plan(tuple(out), tuple(left), 0)


# ── the files ────────────────────────────────────────────────────────────────

def new_folder(parent: Path, title: str) -> Path:
    """A new folder; one that exists is never written into."""
    parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        folder = parent / (title if n == 1 else f"{title} ({n})")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            n += 1


def _list(p: Plan, missing: set[str], after: str = "") -> bytes:
    """One row per file and record."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    mark = any(i.confidential for _, items in p.files for i in items) or any(i.confidential for i, _ in p.left)

    def row(name: str | None, i: Item, note: str | None) -> list:
        return [x or None for x in (
            name, _BELONGS[i.of], i.number, i.collection, i.name, i.relationship, i.organism, i.date, i.place, i.kind,
            i.caption, i.photographer, i.licence, i.source, note, *([i.confidential] if mark else []))]
    rows = [[*_HEAD, *([table_export.CONFIDENTIAL] if mark else [])]]
    for name, items in p.files:
        gone = name in missing
        for i in items:
            note = "not copied: the file is missing in the media folder" if gone else None
            if not gone and after == "taxonworks" and i is not items[0]:
                note = f"TaxonWorks shows it with {items[0].number} only: add it to this one there by hand"
            rows.append(row(None if gone else name, i, note))
    rows += [row(None, i, why) for i, why in p.left]
    book = Workbook()
    sheet = book.active
    sheet.title = "Media"
    for r in rows:
        record_values.append_row(sheet, r)
    for c in range(len(rows[0])):
        sheet.cell(1, c + 1).font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(c + 1)].width = min(
            max(len(str(r[c])) for r in rows[:200] if r[c] is not None) + 2, 45)
    sheet.freeze_panes = "A2"
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def write(p: Plan, parent: Path, *, now: datetime, after: str = "", progress: Callable[[int], None] = lambda n: None) -> tuple[Path, int]:
    """Copy the files and the list into a new folder. Returns it and how many files were missing in
    the store (they stand in the list). ``after``: `Naming.after`. Whole or not at all: what fails takes its folder with it."""
    parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(parent).free < p.size + 50_000_000:
        raise OSError(f"Not enough space: {size_text(p.size)} are needed in {parent}")
    folder, missing = new_folder(parent, f"Pictures {'for TaxonWorks' if after == 'taxonworks' else 'and files'} {now:%Y-%m-%d}"), set()
    try:
        for n, (name, items) in enumerate(p.files, 1):
            source = media_svc.abs_path(items[0].path)
            if source.is_file():
                (folder / name).parent.mkdir(exist_ok=True)
                shutil.copyfile(source, folder / name)
            else:
                missing.add(name)
            progress(n)
        (folder / LIST_NAME).write_bytes(_list(p, missing, after))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)       # ours, made above
        raise
    return folder, len(missing)


def save_copy(path: str, target: Path) -> None:
    """One file of the store to where the user said, who has agreed to replace a file of that name."""
    source = _source(path)
    new = target.with_name(f".{target.name}.new")
    try:
        shutil.copyfile(source, new)
        new.replace(target)
    finally:
        new.unlink(missing_ok=True)


def save_together(files: list[tuple[str, str]], parent: Path, title: str) -> list[Path]:
    """Copy (path in the store, file name) into a new folder in ``parent``, whole or not at all."""
    sources = [_source(path) for path, _ in files]
    folder = new_folder(parent, title)
    try:
        return [Path(shutil.copyfile(source, folder / name)) for source, (_, name) in zip(sources, files)]
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)       # ours, made above
        raise


def _source(path: str) -> Path:
    source = media_svc.abs_path(path)
    if not source.is_file():
        raise FileNotFoundError("The file is missing in the media folder.")
    return source


def size_text(size: int) -> str:
    """"412 MB"."""
    for unit, factor in (("GB", 10**9), ("MB", 10**6)):
        if size >= factor:
            value = size / factor
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
    return f"{max(1, round(size / 1000))} kB" if size else "0 kB"
