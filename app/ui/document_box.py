"""Scans in the form of a permit or a loan: a quiet drop zone and the list of what is there.

Nothing is stored before Save. ``documents`` is the form's list of {"name", "id"} (stored)
and {"name", "data"} (new).
"""
from __future__ import annotations

import asyncio
import html

from nicegui import ui

from app.services import file_names, media_export
from app.ui import save_to
from app.ui.form_section import boxed_button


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


def show_documents(box, documents: list[dict]) -> None:
    box.clear()

    def _changed(change) -> None:
        change()
        show_documents(box, documents)
    with box:
        for doc in documents:
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("description", size="20px").style("color:var(--tp-secondary)")
                ui.label(doc["name"]).classes("ellipsis min-w-0")
                ui.space()
                row_button("close", f"Remove {doc['name']}",
                           lambda _, d=doc: _changed(lambda: documents.remove(d)))
        drop_zone("Drop PDFs or scans here or click", ".pdf,image/*",
                  lambda name, data: _changed(
                      lambda: documents.append({"name": name, "data": data})), multiple=True)


def commit_documents(session, documents: list[dict], stored, owner_id: int, svc) -> list:
    """Write the changes with ``svc`` (permits or loans). Returns the files to delete after
    the commit."""
    kept = {d["id"] for d in documents if "id" in d}
    unlink = [svc.remove_document(session, i) for i in [d.id for d in stored] if i not in kept]
    for doc in documents:
        if "data" in doc:
            svc.add_document(session, owner_id, doc["data"], doc["name"])
    return unlink


def snapshot(documents: list[dict]) -> tuple:
    return tuple(d.get("id") or d["name"] for d in documents)


def document_links(docs: list[tuple[str, str]]) -> None:
    """(name, path in the media store): a link that opens it in the browser, and a button that saves a copy."""
    for name, path in docs:
        with ui.row().classes("items-center gap-0 no-wrap min-w-0"):
            with ui.link(target=f"/media/{path}", new_tab=True).classes("boxed-btn pm-doc").tooltip(name):
                ui.icon("description", size="18px")
                ui.html(html.escape(name), tag="span")
            row_button("save_alt", f"Save a copy of {name}", lambda _, n=name, p=path: _save_copy(n, p))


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
