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

from sqlalchemy.orm import Session

from app.config import get_config
from app.models import CollectionObject, MediaAttachment, Person, Repository
from app.services import media as media_svc, permit_report, table_export, taxa

NAMED_AFTER = {"number": "Catalog number", "taxon": "Taxon name", "both": "Taxon name and catalog number"}
BETWEEN = {"_": "_", "-": "-", ".": ".", " ": "space"}
WITHOUT_NUMBER = {"leave_out": "Leave out", "taxon": "Use the taxon name"}
KINDS = {"Image": "Pictures", "Sound": "Sounds", "Video": "Videos", "Document": "Documents",
         "Sequence": "Sequences", "Other": "Other files"}
LIST_NAME = "media.xlsx"
_HEAD = ("file", "catalogNumber", "collection", "scientificName", "kind", "caption", "photographer", "licence",
         "source", "note")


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
    if determination is None or determination.taxon is None:
        return "unidentified"
    name = determination.taxon.scientific_name or ""
    if (determination.taxon.taxon_rank or "") != "subgenus":
        name = re.sub(r"\s*\([^)]*\)", "", name)
    qualifier = determination.identification_qualifier
    if qualifier in _QUALIFIERS:
        return f"{_QUALIFIERS[qualifier]} {name}"
    return taxa.compose_name_with_qualifier(name, qualifier)


def _clean(text: str, between: str | None = None) -> str:
    """``text`` as a part of a file name for every system. ``between``: put in place of the spaces."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", text)
    if between is not None:
        text = between.join(re.sub(r"[().\[\]]", " ", text).split())
    return " ".join(text.split()).strip(". ")[:120].rstrip(". ")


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
        out = number if naming.after == "number" else f"{name}{naming.between}{number}"
    return f"_{out}" if permit_report.reserved_name(out) else out


def number_files(stems: list[tuple[str, str]], between: str, taken: set[str] = frozenset()) -> list[str]:
    """The file names for (stem, ending) in the given order. One file of a stem has just that name,
    several are numbered 1, 2 … (01, 02 … from ten on, to sort well), whatever their ending is. No
    name stands twice, also where the system does not tell capitals apart."""
    count = Counter(s.casefold() for s, _ in stems)
    used, out = {t.casefold() for t in taken}, [""] * len(stems)
    for i, (s, ending) in enumerate(stems):          # these first: their name cannot give way
        name = f"{s}{ending}"
        if count[s.casefold()] == 1 and name.casefold() not in used:
            out[i] = name
            used.add(name.casefold())
    at: dict[str, int] = defaultdict(int)
    for i, (s, ending) in enumerate(stems):
        key = s.casefold()
        while not out[i]:
            at[key] += 1
            name = f"{s}{between}{at[key]:0{len(str(count[key]))}d}{ending}"
            if name.casefold() not in used:
                out[i] = name
                used.add(name.casefold())
    return out


_BESIDES = {"collecting_event": "event", "biological_association": "association", "field_occurrence": "observation",
            "collection_object": "specimen"}


def own_stem(naming: Naming, number: str | None, taxon: str) -> str:
    """For a single specimen, saved by hand: without a number always after the taxon."""
    return stem(replace(naming, without_number="taxon"), number, taxon)


def event_stem(naming: Naming, *words: str | None) -> str:
    """For what has no number: "event_2024-05-11_Mittenwald"."""
    return naming.between.join(filter(None, (_clean(w or "", naming.between) for w in words)))[:120]


def sheet_names(files: list[tuple[str, str]], own_kind: str, own: str, naming: Naming) -> list[str]:
    """Names for (target kind, ending) of all files on a sheet: those of its record as in the export,
    those of its event or host with a word for it: "EXC-1_event.jpg"."""
    return number_files([(own if kind == own_kind else f"{own}{naming.between}{_BESIDES[kind]}", ending)
                         for kind, ending in files], naming.between)


# ── what there is ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Item:
    """One file of one specimen, as it is now."""
    co_id: int
    number: str | None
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

    @property
    def ending(self) -> str:
        return Path(self.path).suffix


@dataclass(frozen=True)
class Found:
    items: tuple[Item, ...] = ()
    left_out: int = 0           # specimens with files, but confidential
    no_consent: int = 0         # … whose collector has not consented (Settings)
    unnamed: int = 0            # files without their photographer's name: that collector again


def gather(session: Session, co_ids=None, *, leave_out_records: bool = True, leave_out_taxa: bool = True) -> Found:
    """The files of the specimens themselves, not of their events and hosts, the main picture first.
    ``co_ids`` None: of every specimen. Who is left out: as in the table (`table_export.select`)."""
    with_files = {i for (i,) in session.query(MediaAttachment.collection_object_id).filter(
        MediaAttachment.collection_object_id.is_not(None)).distinct()}
    chosen = with_files if co_ids is None else with_files & set(co_ids)
    selection = table_export.select(session, chosen, leave_out_records=leave_out_records,
                                    leave_out_taxa=leave_out_taxa)
    records: list[tuple[CollectionObject, tuple[str, ...], bool]] = selection.records
    ids = [co.id for co, _, _ in records]
    files: dict = {}
    for i in range(0, len(ids), 500):
        files |= media_svc.list_attachments_for_many(session, target_kind="collection_object",
                                                     target_ids=ids[i:i + 500])
    collections = {r.id: r.collection_full_name for r in session.query(Repository)}
    people = {p.id: p for p in session.query(Person)}
    hidden = {p.full_name for p in people.values() if p.confidential}
    out, left_out, unnamed = [], selection.left_out, 0
    for co, reasons, blank_name in records:
        # The names the table leaves out are not told here either.
        unasked = {p.full_name for p in co.collecting_event.collectors} if blank_name else set()
        current = next((d for d in co.determinations if d.is_current), None)
        withheld = False
        for a in files.get(co.id, ()):
            m, holder = a.media, people.get(a.media.rights_holder_id)
            why = reasons
            names = {m.creator, holder.full_name if holder else None} - {None, ""}
            if names & hidden:
                if leave_out_records:
                    withheld = True
                    continue
                why = (*reasons, "photographer")
            photographer = m.creator or (holder.full_name if holder else "")
            if photographer in unasked:
                photographer, unnamed = "", unnamed + 1
            out.append(Item(
                co.id, co.catalog_number, collections.get(co.repository_id) or "", taxon_words(current),
                taxa.compose_name_with_qualifier(
                    current.verbatim_identification or taxa.format_scientific_name(current.taxon),
                    current.identification_qualifier) if current else "",
                m.relative_path, m.category, m.byte_size or 0, a.caption or "",
                photographer, m.license or "", m.source or "", ", ".join(why)))
        left_out += withheld
    return Found(tuple(out), left_out, selection.no_consent, unnamed)


# ── which file gets which name ───────────────────────────────────────────────

@dataclass(frozen=True)
class Plan:
    files: tuple[tuple[str, Item], ...]     # (file name, item)
    nameless: tuple[Item, ...]              # left out: no catalog number
    by_taxon: int                           # specimens named after the taxon for want of a number

    @property
    def size(self) -> int:
        return sum(i.size for _, i in self.files)

    @property
    def specimens(self) -> int:
        return len({i.co_id for _, i in self.files})


def plan(found: Found, how: Naming, kinds) -> Plan:
    items = sorted((i for i in found.items if i.kind in kinds), key=lambda i: ((i.number or "").casefold(), i.co_id))
    named = [(stem(how, i.number, i.taxon), i) for i in items]
    kept = [(s, i) for s, i in named if s is not None]
    names = number_files([(s, i.ending) for s, i in kept], how.between, {LIST_NAME})
    return Plan(tuple(zip(names, (i for _, i in kept))), tuple(i for s, i in named if s is None),
                0 if how.after == "taxon" else len({i.co_id for _, i in kept if not (i.number or "").strip()}))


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


def _list(p: Plan, missing: set[str]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    mark = any(i.confidential for _, i in p.files) or any(i.confidential for i in p.nameless)

    def row(name: str | None, i: Item, note: str | None) -> list:
        return [name, i.number, i.collection, i.name or None, i.kind, i.caption or None, i.photographer or None,
                i.licence or None, i.source or None, note] + ([i.confidential or None] if mark else [])
    rows = [[*_HEAD, *([table_export.CONFIDENTIAL] if mark else [])]]
    rows += [row(None, i, "not copied: the file is missing in the media folder") if n in missing else row(n, i, None)
             for n, i in p.files]
    rows += [row(None, i, "left out: no catalog number") for i in p.nameless]
    book = Workbook()
    sheet = book.active
    sheet.title = "Media"
    for r in rows:
        permit_report.append_row(sheet, r)
    for c in range(len(rows[0])):
        sheet.cell(1, c + 1).font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(c + 1)].width = min(
            max(len(str(r[c])) for r in rows[:200] if r[c] is not None) + 2, 45)
    sheet.freeze_panes = "A2"
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def write(p: Plan, parent: Path, *, now: datetime, progress: Callable[[int], None] = lambda n: None) -> tuple[Path, int]:
    """Copy the files and the list into a new folder. Returns it and how many files were missing in
    the store (they stand in the list). Whole or not at all: what fails takes its folder with it."""
    parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(parent).free < p.size + 50_000_000:
        raise OSError(f"Not enough space: {size_text(p.size)} are needed in {parent}")
    folder, missing = new_folder(parent, f"Pictures and files {now:%Y-%m-%d}"), set()
    try:
        for n, (name, item) in enumerate(p.files, 1):
            source = media_svc.abs_path(item.path)
            if source.is_file():
                shutil.copyfile(source, folder / name)
            else:
                missing.add(name)
            progress(n)
        (folder / LIST_NAME).write_bytes(_list(p, missing))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)       # ours, made above
        raise
    return folder, len(missing)


def save_together(files: list[tuple[str, str]], parent: Path, title: str) -> list[Path]:
    """Copy (path in the store, file name) into a new folder: two specimens may have the same name."""
    _all_there(files)
    return save_copies(files, new_folder(parent, title))


def _all_there(files: list[tuple[str, str]]) -> None:
    gone = [name for path, name in files if not media_svc.abs_path(path).is_file()]
    if gone:
        raise FileNotFoundError(f"Missing in the media folder: {', '.join(gone)}")


def save_copies(files: list[tuple[str, str]], folder: Path) -> list[Path]:
    """Copy (path in the store, file name) into ``folder``. A copy that is there already is not made
    again; another file of that name is kept, and this one is called "… (2)"."""
    _all_there(files)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for path, name in files:
        source, wanted, n = media_svc.abs_path(path), Path(name), 1
        while True:
            target = folder / (name if n == 1 else f"{wanted.stem} ({n}){wanted.suffix}")
            if not target.exists():
                shutil.copyfile(source, target)
                break
            if target.is_file() and target.read_bytes() == source.read_bytes():
                break
            n += 1
        out.append(target)
    return out


def size_text(size: int) -> str:
    """"412 MB"."""
    for unit, factor in (("GB", 10**9), ("MB", 10**6)):
        if size >= factor:
            value = size / factor
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
    return f"{max(1, round(size / 1000))} kB" if size else "0 kB"
