"""Pictures and other files leave the app under names one can read (docs/export.md "Pictures and files").

The store names a file by its checksum. Here it is named after the catalog number or the taxon.
`gather` reads what there is, `plan` gives the names (no database, no disk), `write` copies.
"""
from __future__ import annotations

import re
import shutil
from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import BiologicalAssociation, CollectionObject, FieldOccurrence, MediaAttachment, \
    Person, Repository
from app.services import biological, media as media_svc, record_values, table_export, taxa
from app.services.file_names import READY_MADE, SOURCES, USUAL, Facts, Names, all_names, clean, join, refuse_too_long, values
from app.services.label_text import format_place

KINDS = {"Image": "Pictures", "Sound": "Sounds", "Video": "Videos", "Document": "Documents",
         "Sequence": "Sequences", "Other": "Other files"}
LIST_NAME = "media.csv"          # beside a CSV; in an Excel file it is the sheet "Media"
_HEAD = ("file", "belongs to", "catalogNumber", "collection", "scientificName", "relationship", "associated organism",
         "eventDate", "place", "kind", "caption", "photographer", "licence", "source", "note")
_BELONGS = {"collection_object": "collection object", "association": "associated organism",
            "collecting_event": "collecting event", "field_occurrence": "field occurrence"}


# ── the names ────────────────────────────────────────────────────────────────

_QUALIFIERS = {"?": "doubtful"}               # a question mark cannot stand in a file name


def taxon_words(determination) -> str:
    """The name for a file: "cf. Polydrusus formosus", without subgenus and author. The doubt stays
    in it: without it the file would say more than the identification."""
    return words(determination.taxon, determination.identification_qualifier) if determination else "unidentified"


def words(taxon, qualifier: str | None) -> str:
    if taxon is None:
        return "unidentified"
    name = taxon.scientific_name or ""
    if (taxon.taxon_rank or "") != "subgenus":
        name = re.sub(r"\s*\([^)]*\)", "", name)
    if qualifier in _QUALIFIERS:
        return f"{_QUALIFIERS[qualifier]} {name}"
    return taxa.compose_name_with_qualifier(name, qualifier)


_BESIDES = {"collecting_event": "collecting_event", "biological_association": "association",
            "field_occurrence": "association", "collection_object": "collection_object"}


def sheet_names(files: list[tuple[str, str, dict]], own: Facts, names: Names) -> tuple[str, list[str]]:
    """The folder and the names for (target kind, ending, relationship and organism of an association) of all files on
    the sheet of a record: as in the export, "EXC-1_event.jpg". Without a number after the taxon. A sheet must open
    whatever the template says: where a name gets too long, after the catalog number or the taxon."""
    all_ = [(own if kind == own.of else replace(own, of=_BESIDES[kind], **host), ending) for kind, ending, host in files]
    for how in (names, USUAL, READY_MADE["Taxon name"]):
        how = replace(how, without_number="taxon")
        try:
            return refuse_too_long(join(how.pieces, values(own, how))), all_names(all_, how)
        except ValueError:
            continue
    raise AssertionError("a taxon name is cut to fit")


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
    words: str = ""             # the same for the file name
    date: str = ""
    place: str = ""
    locality: str = ""
    hidden_name: re.Pattern | None = None       # finds the name of a collector that is taken out

    @property
    def ending(self) -> str:
        return Path(self.path).suffix

    @property
    def owner(self) -> tuple[str, int]:
        return ("collection_object", self.co_id) if self.co_id is not None else self.record


@dataclass(frozen=True)
class Found:
    """``left_files`` … : (of, kind, path), to be told only for what is ticked (`count`). Records that are left
    out are told by the table (`table_export.Selection`)."""
    items: tuple[Item, ...] = ()
    left_files: frozenset = frozenset()     # confidential, although their record is not
    unnamed: frozenset = frozenset()        # without the photographer's name: a collector who is not to be named
    named_unasked: frozenset = frozenset()  # with a photographer who has not agreed to be named
    repeated: frozenset = frozenset()       # catalog numbers of several objects in the whole database


def count(marked: frozenset, sources, kinds) -> int:
    """How many files."""
    return len(_paths(marked, sources, kinds))


def _paths(marked: frozenset, sources, kinds) -> set[str]:
    return {path for of, kind, path in marked if of in sources and kind in kinds}


def told(found: Found, p: Plan, sources, kinds) -> tuple[int, int, int]:
    """How many files are (withheld as confidential, exported without the photographer's name, exported with a name nobody
    has agreed to). A file is one, whatever it belongs to: withheld at one record and exported with another, it is exported."""
    exported = {items[0].path for _, items in p.files}
    return (len(_paths(found.left_files, sources, kinds) - exported), len(_paths(found.unnamed, sources, kinds) & exported),
            len(_paths(found.named_unasked, sources, kinds) & exported))


def named_in_text(p: Plan) -> int:
    """How many files have a name, or a text beside them in the list, that may name a collector who is not to be named."""
    def says(i: Item, hidden, name: str = "") -> bool:
        texts = [text for text in (name, i.caption, i.source, i.photographer, i.place, i.collection) if text]
        # In the file name it may stand right beside another word: "Garten_Müllerfoto.jpg".
        return any(h.search(text) for h in hidden for text in texts) or any(
            m.group().casefold() in name.casefold() for h in hidden for value in (i.locality, i.collection) for m in h.finditer(value))

    def hidden(items) -> set:
        return {i.hidden_name for i in items} - {None}
    # From ``every``: the row of a host may be that of the collection object only, whose collector is another one.
    return len({i.path for (name, items), every in zip(p.files, p.every) for i in items if says(i, hidden(every), name)}
               | {i.path for i, _ in p.left if says(i, hidden([i]))})


def gather(session: Session, co_ids=None, *, observation_ids=(), source: str | None = None,
           privacy: table_export.Privacy | None = None) -> Found:
    """The files of the collection objects, their associated organisms and collecting events, and of the field
    occurrences ``observation_ids``; the main picture first. None: of all. Who is left out: as in
    the table (`table_export.select`)."""
    privacy = privacy or table_export.Privacy.from_settings()
    if source is not None:
        co_ids, chosen, _ = table_export.source_ids(session, source)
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
    left_files, unnamed, named_unasked = set(), set(), set()

    def add(of: str, target: tuple[str, int], event, blank_name: bool, reasons: tuple[str, ...], *, host_event=None,
            **values) -> None:
        """``host_event``: the one of the host, if it is another one and its collector is not to be named."""
        # The names the table leaves out are not told here either.
        nameless = [e for e in (event if blank_name else None, host_event) if e is not None]
        unasked = {p.full_name for e in nameless for p in e.collectors}
        name = record_values.not_to_be_named(*nameless)
        for x in files.get(target, ()):
            media, holder, why = x.media, people.get(x.media.rights_holder_id), reasons
            this = (of, media.category, media.relative_path)
            if {media.creator, holder.full_name if holder else None} & hidden_people:
                if privacy.collectors != table_export.NAMED:
                    left_files.add(this)
                    continue
                why = (*reasons, "photographer")
            photographer = media.creator or (holder.full_name if holder else "")
            if photographer in unasked:
                photographer = ""
                unnamed.add(this)
            elif event is not None and photographer in {p.full_name for p in event.collectors if not (p.confidential or p.consent_approved)}:
                named_unasked.add(this)
            out.append(Item(
                path=media.relative_path, kind=media.category, size=media.byte_size or 0, caption=x.caption or "",
                photographer=photographer, licence=media.license or "", source=media.source or "",
                confidential=", ".join(dict.fromkeys(why)), of=of, record=target,
                date=(event.event_date if event is not None else "") or "", place=format_place(event),
                locality=(event.locality or event.municipality or event.verbatim_locality or "") if event is not None else "",
                hidden_name=name,
                **values))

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
                left_files |= {("association", x.media.category, x.media.relative_path) for t in targets for x in files[t]}
                continue
            why = (*reasons, *beside)
            for target in targets:
                of_host = None
                if target[0] == "field_occurrence" and (host_fo := link.object_field_occurrence).collecting_event_id != record.collecting_event_id:
                    # Shared with an object of another event: its own collector counts, too.
                    out_of_it, _, nameless = privacy.judge(["collector"] if any(
                        p.confidential for p in host_fo.collecting_event.collectors) else [], [])
                    unasked = any(not (p.confidential or p.consent_approved) for p in host_fo.collecting_event.collectors)
                    if out_of_it or unasked and privacy.unasked == table_export.LEFT_OUT:
                        left_files |= {("association", x.media.category, x.media.relative_path) for x in files[target]}
                        continue
                    if nameless or unasked and privacy.unasked == table_export.NAME_REMOVED:
                        of_host = host_fo.collecting_event
                add("association", target, event, blank_name, why, host_event=of_host, **values,
                    relationship=link.biological_relationship.name,
                    organism=taxa.compose_name_with_qualifier(taxa.format_scientific_name(host), qualifier)
                    if host is not None else (other.catalog_number or "") if other is not None else "",
                    words=words(host, qualifier) if host is not None else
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
            words="")

    number = func.trim(CollectionObject.catalog_number)
    repeated = {n for (n,) in session.query(number).group_by(number).having(func.count() > 1) if n}
    left_files -= {(i.of, i.kind, i.path) for i in out}         # there with another record
    return Found(tuple(out), frozenset(left_files), frozenset(unnamed), frozenset(named_unasked), frozenset(repeated))


# ── which file gets which name ───────────────────────────────────────────────

@dataclass(frozen=True)
class Plan:
    files: tuple[tuple[str, tuple[Item, ...]], ...]     # (file name, the records it belongs to; named after the first)
    left: tuple[tuple[Item, str], ...]      # not copied, and why
    by_taxon: int                           # collection objects named after the taxon for want of a number
    every: tuple[tuple[Item, ...], ...]     # to ``files``: also a field occurrence that is told as the associated organism
    for_taxonworks: bool = False

    @property
    def size(self) -> int:
        return sum(items[0].size for _, items in self.files)

    @property
    def records(self) -> int:
        return len({i.owner for _, items in self.files for i in items})

    def by_record(self, gone: Collection[str] = ()) -> dict[tuple[str, int], list[str]]:
        """The names of the files of each collection object, field occurrence and collecting event, but for those ``gone``."""
        out: dict[tuple[str, int], list[str]] = defaultdict(list)
        for (name, _), items in zip(self.files, self.every):
            for owner in dict.fromkeys(i.owner for i in items if name not in gone):
                out[owner].append(name)
        return dict(out)


NO_NUMBER = "left out: no catalog number"


def plan(found: Found, names: Names | None, kinds, sources=("collection_object",),
         taken: Collection[str] = (LIST_NAME,)) -> Plan:
    """Every file once, however many records it belongs to. ``names`` None: for TaxonWorks. ``taken``: names of
    other files in the folder."""
    if names is None:
        return _plan_for_taxonworks(found)
    at = {of: n for n, of in enumerate(SOURCES)}
    files: dict[str, dict] = defaultdict(dict)
    for i in sorted((i for i in found.items if i.kind in kinds and i.of in sources),
                    key=lambda i: (at[i.of], (i.number or i.taxon or i.date).casefold(), i.owner)):
        files[i.path][i.of, i.owner, i.record] = i
    named, left, by_taxon, every = [], [], set(), []
    for group in files.values():
        # The field occurrence of an associated organism is one record, also where both are ticked;
        # told as such only where that gives it a name.
        hosts = {i.record for i in group.values() if i.of == "association" and values(facts(i), names) is not None}
        items = [i for i in group.values() if not (i.of == "field_occurrence" and i.record in hosts)]
        first = next((i for i in items if values(facts(i), names) is not None), None)
        if first is None:
            left += [(i, NO_NUMBER) for i in items]
            continue
        items.sort(key=lambda i: i is not first)
        every.append(tuple(group.values()))
        named.append((facts(first, len({i.owner for i in items if i.of == first.of}) - 1), first.ending, tuple(items)))
        if names.uses("catalogNumber") and first.co_id is not None and not (first.number or "").strip():
            by_taxon.add(first.owner)
    done = all_names([(f, ending) for f, ending, _ in named], names, set(taken))
    return Plan(tuple(zip(done, (items for *_, items in named))), tuple(left), len(by_taxon), tuple(every))


def facts(i: Item, others: int = 0) -> Facts:
    numbers = (i.number or "").split(" | ") if i.of == "collecting_event" else [i.number or ""]
    return Facts(i.of, number=numbers[0], taxon=i.taxon, date=i.date, locality=i.locality, collection=i.collection,
                 relationship=i.relationship, organism=i.words, others=others or len(numbers) - 1, record=f"#{i.record[1]}")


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
        why = ("left out: confidential" if i.confidential else NO_NUMBER if not number else
               "left out: this number stands in several collections" if len(has[number]) > 1 or number in found.repeated else
               "left out: this number cannot be a file name" if clean(number) != number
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
    return Plan(tuple(out), tuple(left), 0, tuple(items for _, items in out), True)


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


def gone(p: Plan) -> set[str]:
    """The files that are missing in the store, by the names they would get."""
    return {name for name, items in p.files if not media_svc.abs_path(items[0].path).is_file()}


def list_rows(p: Plan, missing: Collection[str] = ()) -> list[list]:
    """What tells of every file: the header, then one row per file and record."""
    mark = any(i.confidential for _, items in p.files for i in items) or any(i.confidential for i, _ in p.left)

    def row(name: str | None, i: Item, note: str | None) -> list:
        return [x or None for x in (
            name, _BELONGS[i.of], i.number, i.collection, i.name, i.relationship, i.organism, i.date, i.place, i.kind,
            i.caption, i.photographer, i.licence, i.source, note, *([i.confidential] if mark else []))]
    rows = [[*_HEAD, *([table_export.CONFIDENTIAL] if mark else [])]]
    for name, items in p.files:
        for i in items:
            note = "not copied: the file is missing in the media folder" if name in missing else None
            if note is None and p.for_taxonworks and i is not items[0]:
                note = f"TaxonWorks shows it with {items[0].number} only: add it to this one there by hand"
            rows.append(row(None if name in missing else name, i, note))
    return rows + [row(None, i, why) for i, why in p.left]


def table_names(title: str, kind: str) -> tuple[str, ...]:
    """What the table is called in the folder, and the list of files beside a CSV."""
    return (f"{title}.{kind}",) if kind == "xlsx" else (f"{title}.{kind}", LIST_NAME)


def tables(session: Session, selection: table_export.Selection, columns, header: str, kind: str, p: Plan,
           missing: Collection[str], title: str) -> dict[str, bytes]:
    """What lies beside the files: an Excel file with two sheets, or two CSV files."""
    rows = list_rows(p, missing)
    table = table_export.build(session, selection, columns, header, kind, files=p.by_record(missing),
                               media=rows if kind == "xlsx" else None)
    return dict(zip(table_names(title, kind), (table, table_export.csv_bytes(rows))))


def write(p: Plan, parent: Path, title: str, beside: dict[str, bytes], missing: Collection[str] = (), *,
          progress: Callable[[int], None] = lambda n: None) -> Path:
    """Copy the files, but for those ``missing``, and write ``beside`` (`tables`) into a new folder called ``title``.
    Whole or not at all: what fails takes its folder with it."""
    parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(parent).free < p.size + 50_000_000:
        raise OSError(f"Not enough space: {size_text(p.size)} are needed in {parent}")
    folder = new_folder(parent, title)
    try:
        for n, (name, items) in enumerate(p.files, 1):
            if name not in missing:
                (folder / name).parent.mkdir(exist_ok=True)
                shutil.copyfile(media_svc.abs_path(items[0].path), folder / name)
            progress(n)
        for name, data in beside.items():
            (folder / name).write_bytes(data)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)       # ours, made above
        raise
    return folder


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
