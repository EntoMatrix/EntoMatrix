# Export with media: plan

**Goal:** one Export page: the table, and the media with it if wanted; one template for both.
**Spec:** `docs/superpowers/specs/2026-12-28-export-with-media-design.md`. Carried out in order, in one session, each task committed with its tests.
**Constraints:** no migration; more than one file always in a new folder; privacy is stored in no template; texts as the user wrote them; the real database is never opened.

**What the tests must not miss:** the picture of an event that several records share; a file missing in the store (not named in the table);
an old template without `media`; "For TaxonWorks" with TaxonWorks switched off; a file called like the table.

1. **Rename in the ⋮ menu** (`app/ui/saved_rail.py`). Test in the browser first: Menu → Rename → the window is there → saved.
   `ask_name(...)` becomes a function of the module, its window belongs to the page and not to the menu.
2. **Services.** `table_export`: `MEDIA_FIELD = "associatedMedia"`, `media_keys(record)`, `build(..., files=None, media=None)`,
   `csv_bytes(rows)`. `media_export`: `Found.left_files` (left out for a reason of their own), `Plan.by_record(gone)`, `plan(..., taken)`,
   `gone(p)`, `list_rows(p, gone, after)`, `tables(...) -> {file name: bytes}`, `write(p, parent, title, tables, gone)`.
   What only the old page read goes (`_list`, `Found.left_out`, `no_consent`, `to_check`, `not_taken`).
   `export_templates`: `media` in the payload; `load` returns None for it where a template has none.
   `associatedMedia` in `dwc_terms.json`, by `scripts/build_dwc_terms.py`.
3. **The page.** `export_media` is the card and what was chosen in it; `export_tab` counts, tells, checks and writes for both.
   The tests of the page follow: table only, Excel and CSV with media, TaxonWorks locks privacy, templates old and new.
4. **Texts and docs.** `docs/export.md`, CLAUDE.md, `tools/texts/pages/export.py` and its pictures. Whole suite, looked at in light and dark, code review.
