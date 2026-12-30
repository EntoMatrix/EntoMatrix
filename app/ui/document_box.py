"""Scans in the form of a permit or a loan: a quiet drop zone and the list of what is there.

Nothing is stored before Save. ``documents`` is the form's list of {"name", "id"} (stored)
and {"name", "data"} (new).
"""
from __future__ import annotations

import asyncio
import html
from pathlib import Path

from nicegui import ui

from app.services import file_names, media_export
from app.ui import save_to
from app.ui.form_section import boxed_button, text_field


def row_button(icon: str, label: str, on_click):
    return ui.button(icon=icon, on_click=on_click) \
        .props(f'flat dense round size=sm aria-label="{label}"').tooltip(label)


def drop_zone(text: str, accept: str, on_file, *, multiple: bool = False,
              button: tuple[str, str] | None = None):
    """``on_file(name, data)`` for the file dropped or chosen, or with ``multiple`` for each.
    ``button`` (text, icon): the size and look of a button instead of the dashed box."""
    async def _uploaded(e) -> None:
        files = [(name, content.read()) for name, content in zip(e.names, e.contents)]
        upload.reset()
        for name, data in files:
            on_file(name, data)
    with ui.element("div").classes("pm-drop" + (" ar-file" if button else "")) as zone:
        if button:
            boxed_button(*button).props("tabindex=-1")
        else:
            ui.label(text)
        upload = ui.upload(on_multi_upload=_uploaded, auto_upload=True, multiple=multiple,
                           on_rejected=lambda _: ui.notify("This kind of file cannot be used "
                                                           "here.", type="warning")) \
            .props(f'accept="{accept}" flat')
    return zone


def entries(rows) -> list[dict]:
    """The stored documents of an entry, as its form holds them."""
    return [{"id": d.id, "name": d.media.original_filename or d.media.relative_path, "title": d.title or ""}
            for d in rows]


def shown(row) -> tuple[str, str, str]:
    """(what it is called, path in the media store, file name) of a stored document."""
    name = row.media.original_filename or "document"
    return row.title or name, row.media.relative_path, name


def show_documents(box, documents: list[dict]) -> None:
    box.clear()

    def _changed(change) -> None:
        change()
        show_documents(box, documents)
    with box:
        for doc in documents:
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("description", size="20px").style("color:var(--tp-secondary)")
                text_field("name", value=doc.get("title", ""), placeholder=doc["name"]) \
                    .classes("col") \
                    .on_value_change(lambda e, d=doc: d.update(title=e.value or ""))
                ui.label(doc["name"]).classes("ellipsis pm-soft pm-file").tooltip(doc["name"])
                row_button("close", f"Remove {doc['name']}",
                           lambda _, d=doc: _changed(lambda: documents.remove(d)))
        drop_zone("Drop PDFs or scans here or click", ".pdf,image/*",
                  lambda name, data: _changed(
                      lambda: documents.append({"name": name, "data": data})), multiple=True)


def commit_documents(session, documents: list[dict], stored, owner_id: int, svc) -> list:
    """Write the changes with ``svc`` (permits or loans). Returns the files to delete after
    the commit."""
    rows = {d.id: d for d in stored}
    kept = {d["id"] for d in documents if "id" in d}
    unlink = [svc.remove_document(session, i) for i in list(rows) if i not in kept]
    if gone := [d["name"] for d in documents if "id" in d and d["id"] not in rows]:
        raise ValueError(f"“{gone[0]}” was removed elsewhere meanwhile. Remove it here too, or open the form again.")
    taken: dict[int, str] = {}              # row id -> file name, of those written here
    for doc in documents:
        row = rows[doc["id"]] if "id" in doc else \
            svc.add_document(session, owner_id, doc["data"], doc["name"])
        if row.id in taken:
            raise ValueError(f"“{taken[row.id]}” and “{doc['name']}” are the same file. Remove one of them.")
        taken[row.id] = doc["name"]
        row.title = (doc.get("title") or "").strip() or None
    session.flush()
    return unlink


def snapshot(documents: list[dict]) -> tuple:
    return tuple((d.get("id") or d["name"], (d.get("title") or "").strip()) for d in documents)


def document_links(docs: list[tuple[str, str, str]]) -> None:
    """``shown`` of each: a link that opens it in the browser, and a button that saves a copy."""
    for label, path, name in docs:
        with ui.row().classes("items-center gap-0 no-wrap min-w-0"):
            with ui.link(target=f"/media/{path}", new_tab=True).classes("boxed-btn pm-doc").tooltip(name):
                ui.icon("picture_as_pdf" if path.lower().endswith(".pdf") else "image", size="18px")
                ui.html(html.escape(label), tag="span")
            row_button("save_alt", f"Save a copy of {label}",
                       lambda _, n=copy_name(label, path), p=path: _save_copy(n, p))


def copy_name(label: str, path: str) -> str:
    """The file name of a saved copy: what it is called, with the ending of the file."""
    ending = Path(path).suffix
    label = label.replace("/", "-").replace("\\", "-")         # else read as folders, and cut off
    return label if label.lower().endswith(ending.lower()) else label + ending


@save_to.on_page
async def _save_copy(name: str, path: str) -> None:
    try:
        target = await save_to.save_file(file_names.file_name(name))
        if target is None:
            return
        await asyncio.to_thread(media_export.save_copy, path, target)
    except OSError as e:
        ui.notify(f"Not saved: {e}", type="negative", timeout=8000)
        return
    await save_to.written(target)
