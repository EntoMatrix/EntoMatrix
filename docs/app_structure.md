# Application structure and data safety

> Moved verbatim out of `CLAUDE.md` on 2026-10-07 to keep the always-loaded file compact.
> This file is now the **one home** for the detail below; `CLAUDE.md` keeps only the binding
> rule and a link here. `§n` references are `CLAUDE.md` section numbers: §2 principles and §8
> conventions are in `CLAUDE.md`; §4 → `data_model.md`, `vocabularies_geography.md`,
> `taxonomy.md`; §5 / §5b / §5c → `taxonworks.md`; §6 → `app_structure.md`.

## 6. Application structure

### App tabs

A tab with several ways of working (Digitize, Import / Export) or lists (Taxonomy: ICZN, ICN, all codes) shows them as buttons in the bar below the tabs,
always built with `mode_row.build_mode_row`.

The title at the top left is the name of the default collection (`header_title.py`), "Collection" until
one is chosen.

`app/ui/main.py` is the **page shell** — head scripts, the tab bar, the unsaved-changes
banner — and calls one `build_…` function per tab. **Every tab's UI lives in its
own module** (`digitize_tab.py`, `records_tab.py`, `explore.py`, `taxonomy_tab.py`,
`labels_tab.py` — Labels *and* the Print queue —, `import_assign.py`, `bulk_import_tab.py`, `export_tab.py`,
`tw_sync_tab.py`, `batch_tab.py`, `controlled_vocab_tab.py`); the small `*_field.py` /
`*_panel.py` / `*_form.py` files are widgets shared between tabs. Digitize, Taxonomy and
Labels were extracted from `main.py` on 2026-10-06 as pure moves. Still inline in
`main.py`: the print queue's client-side JavaScript (it talks to
`labels_tab.py` by event name only). A new tab gets its own module; whatever it needs from
the page (`_refreshers`, another tab's handle) is passed in as an argument, never reached
for through `main.py`'s scope. What the page needs back from a tab is a **handle
dict of callables** (`_records_handle["open_specimen"]`, `_taxonomy_handle["on_shown"]`,
`_digitize_handle["reset_layout"]`) — never the tab's internal widgets or state.

| Tab | Purpose |
|-----|---------|
| **Overview** | The page the app opens on: the figures of the collection (`app/services/collection_figures.py`) and taxonomic health checks (#185), one tile each for identifications under invalid names, new synonymies and classifications in TaxonWorks, and broken links between names; the card *Orphaned records*, only if there are any (`deleting.orphans`, `data_model.md`); last the version of the app (`version_card.py`, `releasing.md` "How users learn of a new version"). `overview_tab.py`; the comparison is `app/services/tw_taxonomy_compare.py`, see `taxonomy.md` "Comparing the taxonomy with TaxonWorks". |
| **Digitize** | Main specimen entry form: collecting event (search/create), taxon (local-first search + TW fallback), sex, count, preparations, notes. Saves to DB. A mode for field occurrences (`field_occurrence.md` §6). Standard/Visiting modes queue **no** labels (see "Print-queue policy by create mode"); only Mounting queues a sheet. Two layouts (see "Digitize layout modes"). |
| **Records** | View/edit a single specimen, collecting event or field occurrence (search → its page, each card with a button that opens its part in a window: `record_sheet.py`, `record_windows.py`, `design.md` "A button at each card"). An event has a form of its own (`collecting_event_form`); **Add collection objects** at it opens Digitize with the event chosen, after asking for the mode, and is refused while Digitize holds something unsaved (#203, `start_at_event.py`). Reached directly or drilled into from Explore (`open_specimen` / `open_event` / `open_observation` handle). |
| **Explore** | Dataset browse/query (#40): one faceted search bar (taxa / geography / people / collections / dispositions / catalog numbers, typed or as a pasted list / annotation tags + data attributes — an annotation chip matches on the specimen, its event or its associations) drives a **drawer-order taxa checklist** (family→genus headers, species rows w/ material count + ⚠ needs-attention, expand → lots) and an **events** view; click drills into Records; the filtered set is exported on the Export page. A switch adds the field occurrences. Service: `app/services/explore.py`. A **map** view shows one dot per matching specimen (`app/ui/specimen_map.py`, also on the Records sheets); **Select an area** there makes a drawn polygon a filter (#194, below). The count beside the view buttons is that of the open view only (`count_text`); on the map, what has coordinates. It opens in the view last picked (`explore_view` in `config.json`); a link from another tab says which view it opens (`open_groups(groups, view)`, the list "Records" by default), and that does not count as picked. |
| **Batch tools** | A set is put together in **Add records** (user, 2026-12-28): the search field and **Add from Explore** of Permits (`record_search.py`; off while nothing is filtered, or it would be the whole collection), and **Add from permit, project or loan**. **Records in the set**, last on the page, is the one list of all, without pages; a row switches between Included and Excluded, and what is excluded stays so when more is added, unless it is picked by hand. **Show in Explore** sends the included ones there as a temporary filter (below). Then one op is applied to all that will be changed: add an updated identification (#189), set disposition, mark as confidential (the specimens or their collecting events, #150), or reassign to another collection (#78); adding to a permit, project or loan is done on their own pages only (user, 2026-12-28). **Every operation asks first** (user, 2026-12-28), and *Empty the set* too: how many, and what it replaces, leaves out; a new operation does the same. An event is shared, so its mark also withholds specimens outside the set, even in other collections: the confirmation counts them first. The working collection is the home collection for every new set; specimens in other collections are listed as not changed, and a click works on those instead. They can **never** be modified across collections (see below). Service: `app/services/batch_ops.py`. |
| **Taxonomy** | Checklist tree (family → synonyms). Filter by rank and by code (the buttons in the header). "Reorder" adds boxes to the families and above, to arrange them in drawer order (`drawer_order.py`). Flat or indented, and down to which rank it is open, is remembered in `config.json` (`checklist_view.py`). Links to TaxonPages. Rebuilds on every tab switch and on every save (via `_refreshers["taxonomy_tree"]`). |
| **Labels** | Generate identifier label batches (4-char codes). Preview + download PDF. Reprint a whole batch if unused. Staged-codes dashboard. Also queues **plain identification labels** (no specimen) — N copies of a chosen name + determiner/date/sex/type status/qualifier. |
| **Print queue** | Preview and print all staged labels in one grouped PDF (per queue addition; data/identifier/determination column-aligned per specimen). Saves the PDF to `printed_pdf_dir` on print, then clears the queue. |
| **Permits/Projects/Loans** | Permits and projects: named sets of specimens with conditions and limits (#180), see `permits.md`. Loans in both directions (#186), see `loans.md`. |
| **Import / Export** | Three sub-tabs under one tab; it opens with the one last used (`import_page` in `config.json`). **Import & Assign** — the row-by-row retroactive-digitisation flow (upload a DwC CSV; live-filter rows; assign taxon + per-specimen fields; save). **Bulk import** — wholesale, staged import of specimen **records** (#39), modelled on TaxonWorks' Import Dataset: upload → stage every row (writes nothing) → status grid + per-reason blocker list → import the `ready` rows, resumable via a cursor. Service: `app/services/bulk_import.py`. See "Bulk import" below. **Export** — specimens as an Excel or CSV table with chosen columns (`export.md`). |
| **TaxonWorks** | Sync with the TaxonWorks mirror (#149). Only present while TaxonWorks is on (`taxonworks_enabled`, `taxonworks.md` §5c). Checks every taxon name against the configured instance **before** anything is emitted, reports withheld (privacy) / refused (TW would reject) / redacted specimens, emits the DwC **TSV** for TW's DwC-A Import, and reconciles per-instance OTU ids. See §5c for the contract. |

**The area filter of Explore** (#194, `explore.add_area`): a facet `{"kind": "area", "key": WKT}`, so it works in all
views, with AND / OR / NOT, in favorites and for Batch tools. Only the point counts, not its
uncertainty; a record without coordinates is in no area, and the NOT of an area keeps it. A second polygon
widens the area (a place cannot be in two at once). It joins a search only if all its filters have to match,
else it gets its own: in an OR it would add records instead of limiting them. "Compare searches" on the
Dashboard looks at each search by itself, so there it limits only the search it stands in.
While drawing, keys typed into a field or another window are left alone (`specimen_map`).

**A temporary filter in Explore** (user, 2026-12-28; `open_groups(groups, view)`): what another page sends, Batch tools its set, Overview,
Taxonomy and TaxonWorks what a link stands for, instead of all other filters: "Temporary filter: record list from Batch tools".
The facet has `temporary`, which is never stored. More filters can be added to it. Its ✕, or removing its search, brings back what
was set before the first one, also the switch for field occurrences and the identifications searched; "Clear all" and a favorite
bring back only that switch. It starts without field occurrences. As a fixed list (`co_ids`) it can be neither a favorite nor the filter of a permit.

**A filter that is set follows changes elsewhere** (`stored_filters.OpenFilter`): a new name of a person, a merge, and what is
deleted. Otherwise NOT of a renamed person would show everything, and SQLite gives the id of what was deleted to the next new row.
A date filter counts an event of several days by its start.

**Extra filters** (#196): the disposition is a filter of that search, the identifications looked at hold for all
searches; two sections, one Apply.

**Settings** (`settings_page.py`, #181) is a tab panel without a tab: the gear opens it and
leads back. Categories as in Controlled Vocabularies, one Save for all of them; what is not
saved stays while other tabs are used and is named in the unsaved-changes banner. Opening the
page re-reads `config.json`. Its *Name sources* (`name_sources_settings.py`) act at once and
keep running in the background. *General → Data folder* shows `collection.db` in the file manager: that,
not a page in the app, is the way to look at the database itself (decided 2026-12-26).

#### Digitize layout modes (decided)

The Digitize tab offers two layouts, selectable in Settings and persisted as
`AppConfig.digitize_layout` (`"single_card"` | `"normal"`); the toggle applies **live**
(no page reload, so unsaved form entry survives the switch). Both render the *same* cards —
the choice only changes width and which cards are visible (one shared card tree, no
duplicate form):

- **Multi-card (`normal`):** wide page (`max-w-7xl`) with **Specimen and Identifications paired
  side-by-side**, Collecting Event + Biological Associations full-width below — fits more on
  one screen, less scrolling. (Chosen over a full two-column layout, which read as
  distracting.)
- **Single card (guided stepper, the default):** one card at a time (Specimen → Identifications →
  Collecting Event → Biological Associations) with a clickable step bar, Back/Next, and
  ←/→ arrow keys. **A specimen is still one Save** — the stepper only changes which card is
  visible and never commits per card; the single real Save lives on the last step. **Mounting
  mode ignores the stepper** (it keeps its own multi-specimen staging layout).

**A row entered but not added is never dropped silently.** An identification or biological
association sitting in its add row is added by Next / Save when it is complete; when a part
is missing, the button is red, names the part and refuses. Moving with the step chips or the
arrow keys is always possible and leaves the entry in its form. Build detail → design.md
"Next and Save say whether they are ready".

**Why this is a policy, not an incidental:** a specimen record is atomic (specimen + IDs +
event + associations save together), so "commit a card and advance" can only mean *advance
the view*, never a partial DB write. The build detail (single-source visibility function,
arrow-key event, chip styling) is design.md's concern → "Digitize layout modes".

### Service layer (`app/services/`)

| Module | Responsibility |
|--------|---------------|
| `taxa.py` | Taxon search, TW import, parent-row creation, name composition (`compose_scientific_name`/`recompose_subtree`/`element_from_name`), `format_scientific_name()` |
| `taxonomy.py` | Checklist tree builder, stats, filter options |
| `taxonworks.py` | All TW API calls (async). Token hardcoded as `TW_TOKEN` at the top of the file. |
| `events.py` | Collecting event CRUD + search |
| `specimens.py` | `CollectionObject` + `TaxonDetermination` creation |
| `field_occurrence.py` | Field occurrences: create, change, delete, the save of Digitize (`field_occurrence.md`) |
| `inaturalist.py` | Reads iNaturalist observations by link: name, date, place, observer; distance and time to an existing event |
| `identifiers.py` | `reserve_sequential_codes(coll_code, n)` → `(batch_id, codes_list)` — always unpack the tuple |
| `labels.py` | WeasyPrint HTML → PDF for data (locality/date/collector), determination, and identifier labels |
| `window_icon.py` | Windows: gives the app window its taskbar icon in the size of the screen, again whenever the browser sets its small one |
| `app/ui/outside_links.py` | App window: links open in the default browser of the system, not in the browser that shows the window. The page asks the server, which takes the request only from the app's own page |
| `app/ui/main_tabs.py` | The list of tabs, and the one the app opens on (`start_tab` in `config.json`; Overview if it is not there) |
| `app/ui/offline_maps_settings.py` | Settings → General → Detect location: download, update and remove the offline maps |
| `app/ui/launch_choice.py` | Browser tab or app window, asked at the first start of an installed app and in Settings |
| `print_queue.py` | Stage + retrieve + clear print-queue items |
| `printed_labels.py` | What was printed when with which text (`printed_label`), whether the record still says so, print one label again |
| `table_export.py`, `export_templates.py` | The table of Import / Export → Export: fields, selection with its privacy rules, file; the saved columns and media (`export.md`) |
| `dwc_import.py` | Parse DwC CSV, field aliasing, row-to-form-field mapping |
| `media.py` | Content-addressed media store (store/dedup/verify/delete) + attachment CRUD (attach to specimen/event/association) |
| `external_ids.py` | External resource identifier CRUD (attach to specimen/association) |
| `life_stage.py` | Reared-specimen life-stage history CRUD + `life_stage_facets()` export projection (Phase 3) |
| `vocab.py` | Generic single-name controlled-vocabulary service (`Vocabulary`: list/options/get_or_create/update/delete/merge, dynamic FK re-pointing) |
| `vocabularies.py` | Vocabulary instances + `VOCAB_REGISTRY` (the Controlled Vocabularies tab renders one section per entry) |
| `repositories.py` | Collections/institutions CRUD (multi-column vocab, #56) + `name_map` (collectionCode→full name) for the identifier label + `display_label` (the one human rendering — `JJPC — Name`, or just the name for a codeless collection) + `get_or_create_by_name` (the collection picker's save-time seam for `collection_object.repository_id`; a new collection gets a name and nothing else) + `delete_repository` guard (blocked while specimens reference it, #72) |
| `explore.py` | Explore-tab querying (#40): `search_facets`, `query_specimens(filters)`, `checklist(filters)` (drawer-order taxa+lots), `events(filters)`, `counts` |
| `name_source.py` | The generic offline-name-source engine (DwC Archive → SQLite index → search → import chain). WCVP is one instance; user datasets are others. See "Offline name sources" below |
| `datasets.py` | User-added name datasets (**experimental**): install from a chosen file → `data/name_sources/<slug>/`, rebuild, remove, `import_all` |
| `coordinates.py` | The only reader of a typed or pasted latitude / longitude: a decimal comma becomes a point, a pair fills both fields, and what can be read in two ways (`48,137,11`) stays as typed, so the save refuses it. The form calls it on leaving the field or on paste, never while typing: rewriting would swallow the next digits. |
| `bulk_import.py` | Bulk import (#39): staged wholesale import, two `kind`s — `create_occurrence_dataset` (records, the primary path: catalogNumber required, collection column, dedup on `UNIQUE(repository_id, catalogNumber)`, reuses the event/determination save + the taxon resolver) and `create_taxon_dataset` (name checklist / internal resolver). Shared: `restage` / `set_dataset_code` (resolve-once) / `import_ready` (resumable) / `retry_errored` / `progress` / `blocker_summary`. |
| `dwc_export.py` | DwC export (#149): `export_decision` (the single owner of "may this specimen leave the building, and with which fields blanked" — read by both the comparison and the writer, so they cannot disagree), `occurrence_row` (the projection), `export_occurrences` (validate + write the TSV). See §5c. |
| `tw_sync.py` | TaxonWorks sync (#149): `check_names` (the pre-flight gating any export), `taxa_to_export`, `otu_instance_state` / `reconcile_otu_ids` (per-instance OTU ids, verified in reverse). Read-only except `reconcile_otu_ids`. |
| `batch_ops.py` | Batch tools (#78): `by_collection` (where the specimens of a set are) / `fetch_by_ids` (the list) + `apply_disposition` / `apply_confidential` / `apply_event_confidential` (with `event_reach`) / `apply_repository`. **Cross-collection safety is structural** — `_load_in_scope` re-asserts every specimen belongs to the working collection before any write, so a bulk op can never touch a specimen held in another collection. `catalog_number` is never changed. |
| `annotations.py` | Annotations: the local `annotation_term` vocabulary (tags and data attributes, allowed targets), colour and value validation, `set`/`add` annotations on specimens, events and associations, term merge rules. |
| `tw_links.py` | The single owner of link / fetch / unlink / verify for TW keywords, data-attribute predicates and biological relationships. `tw_host` is stamped from the fetch, never assumed. The launch sync is gone; verification is explicit. |
| `annotation_export.py` | `TW:Tag` / `TW:DataAttribute` columns for the DwC export, plus the term pre-flight that blocks the export. |
| `tw_annotation_compare.py` | Compare for annotations (TaxonWorks tab). |
| `tw_association_compare.py` | Read-only association compare (#149): TaxonWorks associations per specimen (`/basic` + plain, joined), host OTU → taxon name, matching and divergence groups, association tags / data attributes |
| `tw_export_preview.py` | The export's decision, pure (#149): `build_export_preview` sorts the Check's export plan into ready / name blocks / rejected, and says whether the export may run and why not (`docs/taxonworks.md` §5c). |
| `file_manager.py` | `reveal(path)`: show a file selected in the OS file manager (best effort; Windows/macOS untested). |
| `tw_divergence.py` | The per-specimen divergence report (#149): `build_divergence_report` merges a Check's four results into one state per specimen (leaked / diverged / not fully checked / synced) and its problems by kind. Pure; the single owner of a checked specimen's state (`docs/taxonworks.md` §5c). |
| `biological.py` | Biological-association CRUD plus the biological-relationship vocabulary: `relationship_vocab`, `create_` / `rename_` / `merge_relationships` (merge refuses a linked absorbed entry). The launch sync is removed; linking and verifying live in `tw_links.py`. |

### UI modules for annotations (`app/ui/`)

| Module | Role |
|--------|------|
| `annotation_panel.py` | The `sell`-icon footer button + popup (staged / deferred / bound). |
| `annotation_chips.py` | Annotation chips on record sheets (see design.md "Annotation chips"). |
| `tw_vocab_section.py` | The two Controlled Vocabularies sub-tabs (Tags & data attributes, Biological relationships). |
| `merge_target_list.py` | Shared merge-target picker. |

### UI modules for the TaxonWorks tab (`app/ui/`)

| Module | Role |
|--------|------|
| `tw_sync_tab.py` | The page: choices, the one Check, the graph and the list of the chosen box, the export (design.md "TaxonWorks tab — the page"). |
| `tw_divergence_view.py` | What differs, for the box chosen in the graph (design.md "TaxonWorks tab — the compare report"). |
| `tw_flow.py` | The graph of the TaxonWorks page, pure (design.md "TaxonWorks tab — the page"). |
| `tw_export_view.py` | What blocks the export, in words with a button each, and the specimens that are ready (same section). |

### Setup assistant (`setup_assistant.py`, `services/first_setup.py`)

A window at the start of a new collection: your name, your collection and its abbreviation, TaxonWorks (without,
or with a guide to the project token). It comes after the question for the data folder.

- **Only for an empty database:** no default collection and no specimen (`first_setup.needed`). So it never
  appears over an existing collection. "Later" puts it off until the next start; until then *Settings →
  General → Default collection* has a button for it (there it asks before it loads the page again).
- **Nothing is stored before Finish.** Then the name becomes all three default names, the collection the
  default collection (database), TaxonWorks goes into `config.json`, and the page is loaded again.
- **The TaxonWorks connection is tried first;** if it fails, the reason is shown and one can correct it, save
  it all the same (no internet at the moment), or go without.
- The abbreviation is asked for with the first catalog number it leads to: it is printed on every label. A name
  too long for the identifier label is pointed out, as in Controlled Vocabularies (`label_fit_ok`).

### Where the data folder is

`app/paths.py` is the only place that works it out (config, database and Alembic ask it).

- **From the source:** `data/` beside the code. **Installed** (`installed.txt` beside `run.py`, written only by
  an installer): asked at the first start, `data_folder_dialog.run_first`.
- **Settings → Data folder → Change** copies everything to an empty folder and starts the app anew with the
  copy, or uses a collection that lies there. The choice is one line in `data_folder.txt`: beside `run.py`,
  or in the user's settings folder of an installed app. Per copy of the source on purpose: a second
  checkout, or a test, must never open the real data by itself.
- **Nothing is moved or deleted** (`services/data_folder.py`). Every file is compared; the database is
  copied last, whole, and checked; a copy that fails is removed.
- **No fallback.** A chosen folder without `collection.db` stops the start with a page that says so. A drive
  that is not plugged in often leaves an empty folder; a new collection in it would look like lost data.

### Data safety (crash recovery + unsaved-changes guard) — decided

The durability guarantee and the three mechanisms that back it (#41):

- **Committed data is durable; in-progress edits are not.** WAL + atomic transactions
  (`database.py`) mean a crash can never leave half a specimen in the DB — committed Saves
  survive. What is lost on a crash or page-close is whatever was typed into a form but not
  yet Saved. This is by design (DB-is-source-of-truth, no half-records), and the guard below
  covers that gap.
- **Startup checks (`app/services/db_safety.py`, run from `run.py` before the UI serves).**
  In order: WAL-checkpoint → **launch snapshot** → thorough `PRAGMA integrity_check`. On
  anything but `ok` the page shows a blocking red banner ("integrity check FAILED") rather
  than letting the user keep working on a damaged file (CLAUDE.md §2). The result is cached
  in `db_safety.LAST_RESULT`; the `@ui.page` handler reads it. `integrity_check` swallows a
  "disk image is malformed" *exception* into a reported problem so severe corruption still
  trips the banner. Tested in `tests/test_db_safety.py`.
- **Snapshots** land in `data/snapshots/collection-<timestamp>.db` (gitignored with `data/`),
  one per launch, **keep last 10** (`DEFAULT_KEEP`). Checkpoint-first so each copy is
  self-contained (the WAL caveat above). Pruned by the timestamp embedded in the filename,
  **not** mtime — `copy2` copies the source's mtime, so mtimes are not creation order.
- **A silent window is not a closed one (`session_resume.py`, `auto_shutdown.py`).** An open
  "leave page?" dialog freezes the page, so to the server it looks disconnected; close-to-quit
  used to stop the server after ~14 s of that, under a form with unsaved edits. Now a page's
  session is kept as long as the server runs and the page resumes it with the form intact,
  while a real close is reported by the page itself (`pagehide` beacon) and quits after 8 s.
  **No timeout may quit:** a limit of 10 min stopped the app when a Windows computer woke up,
  because its clock goes on during sleep. The
  timeout is set on the page, not in `ui.run` (NiceGUI derives its ping interval from the global
  one), and NiceGUI's own prune of disconnected sessions older than 60 s is replaced. Input made while
  disconnected is held until the page has identified itself again (NiceGUI dropped it silently,
  leaving the screen and the server with different values). Restarting
  the server still loses unsaved forms. Tested in `tests/test_session_resume.py`.
- **Logging:** `alembic/env.py` must not apply the ini's logging inside the app (it silenced all
  INFO lines), and `httpx` stays at WARNING because its INFO lines contain the TaxonWorks token.
- **Unsaved-changes detection + banner.** A scope-aware bottom banner ("Unsaved changes in:
  *tab*") plus a `beforeunload` guard fire while a data-entry area has unsaved edits (in-app
  tab switches keep the SPA alive, so they never warn). **The banner lists only areas other
  than the one in view** (`window.tpSetActiveScope`, pushed on every tab / Import sub-tab
  switch): edits in the open tab are in plain sight, so it is purely a reminder of what was
  left behind elsewhere; the `beforeunload` guard still counts every area. Detection is **value-based on every
  data-entry tab** (Digitize, Records, Import & Assign — #41, #47): a per-tab `ui.timer`
  polls the form's real field *values* via `has_content()` and pushes the scope to the client
  via `window.tpSetScope()` only when the boolean flips. This is deliberate — **DOM
  event-based detection only catches typed input**, missing programmatic fills (map picker,
  Tier-2 push-pins, reverse-geocode), which would leave values in fields the app is unaware
  of. There is no longer any `.tp-dirty-scope`/`input`/`change` head-script listener.
  - **Digitize** — `_has_any_content()` aggregates each card's `has_content()`; clears when
    every card is cleared.
  - **Records** — "changed since loaded": after a specimen/event loads, a baseline of the
    editable specimen + collecting-event field values is snapshotted (`_norm` treats None ≡
    empty, strips strings); `has_content()` = current ≠ baseline. Editing a field back to its
    loaded value correctly clears the banner. The determination / association sub-cards save
    immediately on their own and are not part of this check.
  - **Import & Assign** — `has_content()` = an assign card is open (a row staged for
    assignment, not yet saved); it self-clears when the card hides on save.

  Python also clears a scope at every deliberate reset via `window.tpClearDirty(label)`
  (`_mark_form_clean(scope)`): after a save and after a Digitize mode switch (the timer
  agrees on the next tick).
- **Mode-switch confirm + per-card Clear.** Switching Digitize mode wipes the form, so it
  first asks "Discard unsaved data?" — but only when a card actually holds content
  (`_has_any_content()` aggregates each card's `has_content()`). Each of the four Digitize
  cards (Specimen, Identifications, Collecting Event, Biological Associations) has a header
  **Clear** button to reset just its own uncommitted fields.

## 7. Build phases — current status

**Phase 1 — Database structure.** ✅ **Complete.**
18 migrations. 6 STRICT core tables + label/print-queue models. 44 tests. All constraints
verified (FK enforcement, exclusive-arc CHECK, coordinate bounds).

**Phase 2 — Frontend.** ✅ **Largely complete.**
NiceGUI app with 5 tabs: Digitize, Taxonomy, Labels, Print queue, Import & Assign.
Specimen map: `app/ui/specimen_map.py` (Explore → Map, and the Records sheets); design in `docs/design.md`.
Biological association UI: CRUD in DB, UI not yet built.

**Phase 3 — Validation, export, sync tools.** 🟡 **Started (#149).**
- *DwC export:* ✅ **built** — `dwc_export.py` emits the occurrence **TSV** (not CSV: TW's flat
  upload defaults to tab), gated on the name pre-flight. See §5c for the whole contract; the
  eligibility/privacy policy is `export_decision`. No `TW:` columns are emitted yet.
- *Sync diff:* ✅ **built** — Step 1 of #149, `tw_compare.py` + the TaxonWorks tab's
  Collections step. Existence is answered by the `/identifiers` catalog-number index (**not**
  `dwc_occurrences`, where `catalogNumber` is populated on 1/500 rows and which lags a fresh
  import); `dwc_occurrences` supplies only the field values, and only for catalog numbers the
  index says are there. The two scopes differ on purpose: existence is namespace-**un**scoped
  (a specimen under another namespace is still on TW, and per-namespace identifier uniqueness
  means TW would accept the re-upload silently), the orphan sweep is namespace-scoped. The
  Export step's "already uploaded" exclusion reads the same index, so the file can never
  re-carry a specimen TW already holds.
- *Media compare (step 1.6):* ✅ **built** — `tw_media_compare.py`, reusing the same
  `/identifiers` index the occurrence compare already fetched. Matches local
  `media_attachment` files to TW `Depiction`/`Image` rows by MD5 (`media.md5_fingerprint`,
  migration 0070 — TW's `image_file_fingerprint` is MD5 despite its OpenAPI doc claiming
  SHA256; verified live against sandbox.taxonworks.org). Diagnostic only: TW's DwC importer
  has no media path and there is no public API route to create an Image, so the tab can
  only report local-only files with a deep link to TW's own upload UI and a "Prepare
  files" button that stages them in a temp folder for drag-and-drop.
- *Validation script:* ⬜ required DwC fields, coordinate bounds, determination completeness.
  (Row-level validity for the export specifically is already enforced by `_validate_row`, which
  refuses rather than rewrites — §5c.)
- *Habitat enrichment (GeoPandas):* ⬜ uncertainty-aware spatial join against a European
  habitat layer (EUNIS or CORINE; CRS likely EPSG:3035 / ETRS89-LAEA).

---
