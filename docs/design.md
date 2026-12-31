# Application Design

Working design document. Each section is written and agreed before implementation.
Overrides or refines anything in CLAUDE.md where they conflict.

---

## 1. Program overview

A local-first, single-user desktop application for maintaining an entomological specimen
collection (primary focus: Coleoptera). Runs in the browser at localhost; the SQLite
database on disk is the sole source of truth.

The application serves three practical purposes:

1. **Digitising specimens** — recording where and when a specimen was collected, what it
   is (identification), and assigning it a permanent physical identifier label.
2. **Managing the taxonomy** — maintaining a local taxon tree, sourced from TaxonWorks,
   against which identifications are made.
3. **Producing labels** — printing identifier labels and locality/identification labels
   that are physically pinned with each specimen.

A secondary purpose, not yet built, is **synchronising** the local records one-way to
TaxonWorks as a published mirror.

The data structure follows the Darwin Core standard and mirrors TaxonWorks' data model as
closely as practical, so that records can be exported, imported, and verified against
TaxonWorks without lossy transformation.

---

## 2. Startup sequence

Understanding startup order matters when code has dependencies (engine, config, DB
tables) that must exist before other code runs.

```
python run.py
  └─ import app.ui.main           ← module-level code runs immediately
       ├─ get_engine()             ← SQLAlchemy engine created and cached
       ├─ get_session_factory()    ← session factory bound to that engine
       ├─ ensure_higher_taxa()     ← idempotent DB backfill, runs inside a session
       └─ seed_root_taxa()         ← idempotent seed, same session
  └─ ui.run()                     ← NiceGUI starts; browser connects
       └─ index()                  ← @ui.page('/') handler, runs per browser tab
            └─ get_config()        ← first config access, reads config.json
```

**Key rule:** anything that needs the engine or the DB tables must not run at Python
import time (module level outside a function). The engine is available from the moment
`main.py` is imported, but table existence is only guaranteed after `alembic upgrade head`
has been run manually before starting the app.

**Engine caching:** `get_engine()` in `app/database.py` caches by URL. Every call with
the same URL returns the same SQLAlchemy engine object and the same connection pool.
This matters because multiple modules call `get_engine()` independently; without caching
each call would create a separate pool to the same SQLite file.

**Config:** `get_config()` is called only inside the page handler and callbacks, never
at module level, so the engine and DB are always ready when config is first accessed.
Config is persisted to `data/config.json` (flat JSON, one key per field).
It survives DB resets, which is intentional.

**Loading screen ("Entering EntoMatrix", `boot_screen.py`)** comes in three forms
built from one source:

- **Splash** — `run.py` writes `data/splash.html` and opens it as a local file *first*,
  before NiceGUI or the service layer load (those imports stay light:
  `app/services/__init__.py` re-exports lazily). It needs no server: it rains while it loads
  the image `/static/beetle_white.png` every 100 ms, and once that answers it changes to the
  start page with `#tp-boot=<start ms>-<usual ms>-<1 if the app had to start>`. A file cannot
  read browser storage, so the theme comes from `config.theme`, which the page copies from
  `localStorage` on every load and toggle.
  Even when the server is already running the window opens on the splash, because a
  Chromium app window keeps the taskbar identity of the address it opened with, and the
  app-menu entry's `StartupWMClass` names the splash's (`launcher.app_window_id`, measured).
  A second, hidden entry has that id as its file name: KWin takes the icon in the frame from there.
  If the splash cannot be written, or a local file might open in a text editor instead of a
  browser (`launcher.opens_local_files`), `run.py` waits for the port and opens the app directly.
- **KDE Plasma 6.8 with a Chromium whose own menu entry has `StartupWMClass=chromium`** (Arch, Manjaro): the
  taskbar shows the window as Chromium. It compares that line with the program's name before it looks
  at our entry (plasma-workspace v6.8.2 libtaskmanager/tasktools.cpp `serviceFromMetadata`; bugs.kde.org 527440).
  Only a copy of `chromium.desktop` in `~/.local/share/applications` without the line helps. It is
  another program's entry, so the app does not write it.
- **Start page** (`/start`, `start_document`) — small, and there almost at once: while the app
  loads, `app/services/early_server.py` (standard library only) serves it on the app's port and
  answers everything else with 503; `run.py` stops it just before `ui.run`. The page rains on,
  asks for the app (`/?raining=1`: `index()` without the overlay) until it answers, and writes
  that page into its own document (`document.open`) under the rain. Then, once `#app` has drawn
  its layout, a curtain of weevils falls out of the rain and uncovers the app softly (about 1 s;
  the app can be used meanwhile). After 60 s without the app it says so (and keeps asking).
  If anything goes wrong it opens `/` the ordinary way.
- **Overlay** — the same screen before NiceGUI's `#app` when `/` is opened without the start
  page (a reload); it starts its own rain.
- **App icon** (menu, taskbar, window, browser tab, notifications): `collection_icon_green_rim.png`, the weevil of
  `weevil_front.svg` in white on black, rim `#22c55e`, like the start screen when loaded (2026-12-26). A changed picture gets a new file name:
  desktops and browsers keep the old one under the same name. `collection_icon.png` is the earlier, white and blue one.
- **Timing:** the rain lasts as long as the loading, with no minimum. The badge is the app icon
  as a drawing (`weevil_front.svg`, traced from `collection_icon.png`) in the rain's green, and
  its rim is a ring that closes meanwhile. The ring runs against the usual time: the median of
  the last five starts (`data/start_times.json`, sent by the page as `tp_boot_took`), for a
  reload the last one (browser storage). Later than usual it slows down; only the app being
  ready closes it. Starts over 60 s (the
  first-launch download) and windows opened while the app was already running are not counted.
- **The rain** (chosen by the user from a live mockup, 2026-12-25; it replaced the jump to
  hyperspace): each weevil writes whole genus names down its column, turned sideways, in the
  label font and Matrix green (`--tp-boot-rain`, `--tp-boot-bright`). Rejected on the way:
  only weevils (looks like a pattern), letters below each other and names that start in the
  middle or fade letter by letter (unreadable), a serif. The newest letters flicker as 0 and
  1, and 0 and 1 stand between the names. No name crosses badge and title.
- **The names** are the genera in the collection (`taxa.genera_in_collection`: current
  determinations of specimens, no host plants). The splash cannot read the database, so the
  page keeps them in `data/start_names.json` on every load. On the first start, and topping up
  a collection with fewer than 12 genera, the built-in weevil genera rain.
- **Why it is smooth:** a change of page stops everything until the new page has drawn
  something (60 to 90 ms even for the small one, far more for the app's ~1 MB). So there is
  only one, right after the window opens, and none while it rains. The rain
  (`app/static/boot_rain.js`) is worked out from the clock and a seed (the start time), never
  from the frame before, so every page and worker draws the same picture at the same moment.
  For that all must rain the same names: `index()` updates the file only after they were read.
  Nothing in the first frame may load later: letters are outlines (`rain_letters.json`,
  `scripts/build_rain_letters.py`; a web font came a moment late), badge and weevils inline SVG
  paths, the title a system font with pinned size and line height.
- **While the app is set up** the page is blocked for long stretches (0.6 s with 3500 rows).
  Rain, ring and curtain are therefore drawn by a worker (`OffscreenCanvas`), from the same
  source; without that support the page draws them itself. A worker's canvas cannot appear for
  the first time while the page is blocked, so the overlay's `_HOLD` stops the reading of the
  page until it is there (~0.1 s, at most 0.3 s).
- **Measured** in Chromium, filmed frame by frame while logging what the page does: once the
  rain runs, the longest time without a new picture is ~34 ms (one missed) up to the end of the
  curtain. Dead ends: a still picture at the change of page (clunky); changing to the app's page
  in mid-rain and carrying on from the clock (still a visible jolt); removing the first canvas
  before the worker's was on the screen (the app flashes through); holding with `blob:` scripts
  (no pause between them, so the page is blocked all the time).

All use the app's tokens (`theme_tokens.CSS`, shared with `main.py`) and weevil icons,
and stand still under "reduce motion" (then the overlay fades instead of the curtain).

### Data directory

All mutable data lives in `data/` at the project root. This directory is never
committed to git.

| File | Contents |
|---|---|
| `data/collection.db` | SQLite database (WAL mode) |
| `data/config.json` | Application settings (TW token, default names, etc.) |
| `data/splash.html` | Start-up splash page, rewritten on every launch (`boot_screen.py`) |
| `data/start_names.json` | The collection's genera for the next start's splash |
| `data/start_times.json` | How long the last five starts took, for the ring |

Both paths are computed as absolute paths derived from `__file__` in their respective
modules (`app/database.py`, `app/config.py`), so the app works correctly regardless of
the working directory it is launched from. The `data/` directory is created automatically
on first import if it does not exist.

`alembic/env.py` overrides the URL from `alembic.ini` with the same absolute path, so
`alembic upgrade head` always targets the right file even when run from a subdirectory.

**After a fresh clone or a DB wipe**, run `alembic upgrade head` once before starting
the app. `data/config.json` is preserved across DB resets.

---

## 3a. Layer architecture

The application is structured in three layers:

**Data** — SQLite database, SQLAlchemy ORM models, and Alembic migrations. The schema is
the authoritative definition of what data exists and what constraints it must satisfy.
Business logic does not belong here; the data layer only defines structure and enforces
integrity (foreign keys, CHECK constraints, NOT NULL).

**Services** — Python modules in `app/services/` that contain all business logic:
querying, creating, and updating records; communicating with the TaxonWorks API;
generating label PDFs. Services are the only layer that touches the database. They have
no knowledge of the UI. Services are shared — the same function is called from any tab
or widget that needs it.

**UI** — NiceGUI pages and widgets in `app/ui/`, split into two sub-levels:

- *Tabs* or *Tasks* — the actual tab screens. They assemble widgets, wire up callbacks, and call
  services on save. Tab code should be thin: layout and coordination only, no business
  logic. VERY IMPORTANT: The tab needs to make sure that all widgets and fields live-read existing values from the place where they also store entries. Stale values are a menace.
- *Forms* - Sections, don't have their own code, design only — e.g. "Identification", "Collecting Event", "Specimen"
- *Widgets* — self-contained, reusable UI components (taxon search, collecting event
  picker, map picker, etc.). A widget knows how to display itself and fire a callback
  when something is selected or changed. It has no knowledge of which tab it lives in.
  Minor variations between tabs are handled through parameters and callbacks, not by
  duplicating the widget.


---

## 3. UI conventions

**Drawn icons** — `app/ui/icons.py` holds the app's own icons, for places where no Material icon
says what is meant; a name from there goes wherever a Material icon name does and takes the text
colour. `icons.DIGITIZE` (a weevil with a plus) means entering specimens: the Specimen Digitization
tab, its Standard mode, "Digitize this loan". `biotech` (the microscope) stays for identification
and for sequence files.

### Automatic change indicator

Any time the application changes a value without the user explicitly typing the result —
whether correcting a format, auto-selecting a default, or normalising input — it must
signal this consistently.

**Symbol:** `auto_fix_high` (Material icon, the magic wand). Used everywhere, without
exception. Never a different icon for "auto-corrected" or "auto-selected".

**Two forms depending on whether the change is persistent or one-shot:**

#### One-shot correction (value was changed and the change is done)

The field value updates in place. A `ui.notify` appears immediately:

```
icon: auto_fix_high   type: info   timeout: 4 s
message: "Normalised: <old value> → <new value>"
```

Example: user types `15.06.2026`, tabs away → field becomes `2026-06-15`,
notification reads *"Normalised: 15.06.2026 → 2026-06-15"*.

If the input cannot be parsed at all, the field is **wiped** (`inp.value = ""`) and a
warning appears explaining what formats are accepted:

```
icon: auto_fix_high   type: warning   timeout: 8 s
message: "Invalid date removed — <error>.  Expected: <format hint>"
```

Format hints by field type:
- Single-date field: `"Expected: YYYY, YYYY-MM, YYYY-MM-DD, or European DD.MM.YYYY / MM.YYYY."`
- eventDate field (allow_interval=True): `"Expected: YYYY-MM-DD, YYYY-MM-DD/YYYY-MM-DD, or European equivalents."`

The field is wiped so no invalid value can slip through to the save path. The user
sees a blank field and can re-enter correctly.

#### Overridable auto-selection (system made a choice the user may want to change)

A small grey `auto_fix_high` icon (14 px, still, like the mark on filled-in fields) stands next
to the item's normal state icon. A pulsing, glowing one was too loud and is gone.

Its tooltip:
```
"Automatically selected — <reason>. Click '<action>' to override."
```

Example: *"Automatically selected — most recent dateIdentified.
Click 'Set current' on another row to override."*

The icon goes as soon as the user makes a manual choice.

#### Implementation pattern

```python
# One-shot correction (date fields, format normalisation, etc.)
from app.ui.date_input import attach_date_validation
attach_date_validation(inp)                        # single date
attach_date_validation(inp, allow_interval=True)   # eventDate (range allowed)

# Overridable auto-selection (identification list, future pickers)
# 1. Track which item was auto-selected in a list[int | None] state variable.
# 2. In _render_row: if is_auto, add the small grey auto_fix_high icon beside the
#    normal state icon.
# 3. Clear the auto state when the user makes a manual choice.
```

---

### Themes and colours

`theme_tokens.py` is the only place where a colour is written. `THEMES` holds one set of values per
theme (light and dark), every name in every theme; the rest of the app uses `var(--tp-…)`.
`tests/test_theme.py` refuses a colour anywhere else, a name that does not exist, a theme with a name
missing, and text that is hard to read on its surface. What must look the same in every theme is listed
there with the reason: the label sheet (paper), pins and controls on map tiles, colours the user chose.

- **Another theme:** a new entry in `THEMES` with a class of its own, and a way to choose it (today the
  switch in the header knows light and dark: `main.py`, `theme_tokens.CHOOSE_JS`, `boot_screen.py`). A theme with
  dark surfaces also needs the class `dark`: Quasar's own dark rules and the map tiles go by it.
- **Names say what a colour is for** (`heading`, `section`, `chosen`, `warning`), not how it looks. Text and
  icons use `danger` / `warning` / `success`; a surface with white text uses `fill-…`. A soft badge mixes
  the text colour into the card: `color-mix(in srgb, var(--tp-success) 14%, var(--tp-base-foreground))`.
- Quasar's names (`color=secondary`, `positive`, `negative`, `warning`, `text-grey`) are tied to ours at the end
  of the file, so `.props("color=secondary")` is fine. Tailwind's colours (`text-red-600`) and `dark:` are not.
- Charts are drawn by a script, not CSS: it reads `chart-1` … `chart-8` and the axis colours from the theme.

**Headings are never blue** (as in TaxonPages): `--tp-heading`, sentence case, no capitals. Blue is for what can
be clicked or is chosen. An icon in a card's heading keeps its colour: the green leaf, the blue pin.

**Nothing that holds text is black or nearly black.** In dark mode the page is darkest, a card lighter
(38), a section in it lighter again (48). `--tp-base-background` is only the page itself.

**Variation is wanted where it helps.** The list of permits, projects and loans keeps a frame with a blue
left edge for the entry that is open: it is a choice, not a heading. The check panel keeps its orange
edge. Catalogue-style lists keep their capitals for families and orders.

### Two greys: read or recede

The base palette is TaxonPages' (source: `src/assets/css/vars.css` in
SpeciesFileGroup/taxonpages). Grey text uses one of two tokens, by purpose:

| Token | Light | For |
|---|---|---|
| `--tp-base-soft` | `98,105,119` (≥ 4.5:1) | secondary text meant to be **read**: section titles, hints, place / date / collector lines, `det.`, authorship, unselected tabs |
| `--tp-base-faint` | `148,155,167` (about 2.5:1) | what is meant to **recede**: "No … yet" notes, rank labels, separators, ✕, scrollbar |

A note that tells the user what to do or what will happen is `soft`, even beside an empty
list. In dark mode both are the same grey. Never hard-code a grey for text.

**Light mode has no black and no white.** Text is `--tp-base-content` (dark grey, about 10:1), cards
and fields are `--tp-base-foreground` (nearly white), sections in them `--tp-section`.
Quasar's own black and white (fields, tables, menus, tab areas) are overridden in `main.py`. White
stays only as text on a filled colour, on maps, and on the label sheet, which shows paper.

### Auto-fill tiers

Every field in every form falls into exactly one of three tiers. The tier determines how
the field is pre-populated and what the user must do to change it.

**Tier 1 — Auto-filled and editable**
Pre-populated with a sensible constant when a new record is created. The user sees the
value and can change it before saving. Used for values that are almost always the same.

| Field | Pre-filled value |
|---|---|
| `basisOfRecord` | `PreservedSpecimen` |
| `disposition` | `in collection` |

**Tier 2 — One-click configurable default**
Field starts empty. A small `📌` (pin) icon button sits next to the field. Clicking it
inserts the configured default. Nothing is filled silently — the user must actively click.
This prevents stale values appearing during rapid digitising.

The pin icon is always `push_pin` (Material icon), placed adjacent to the field (not
inside it), for every Tier 2 field without exception.

| Field | Configured default |
|---|---|
| `identifiedBy` | user's full name |
| `recordedBy` | user's full name |
| `dateIdentified` | today's full date (e.g. `"2026-10-06"`, `date_input.append_today_pin`) — the full date, not the year, so identification activity is countable per day/month; the determination label still prints only the year |

**What the app filled in is marked** where that is not obvious (`filled_mark.py`): a small grey
wand on the field's edge, its tooltip says where the value came from, and it goes once the value
is another one. Used for what "Detect location" wrote and for Mounting's default person and
date, whose fields also pulse once when the window opens (tried and rejected: coloured fields).
Not for constants such as `pinned`, nor for a value inserted with a pin.

**Exception — Mounting:** a new identification starts with `identifiedBy` (the configured
default) and `dateIdentified` (today) already filled in; the user removes them with the ✕.
A stored identification opens as it was saved, so a removed value stays removed.

Every `dateIdentified` field shows a ✕ at the right while it holds a value (`append_today_pin`).

**Placement (mandatory):** the button must be a **sibling adjacent** to the field (in a flex
row), **not** inside the field's `add_slot("append")`. Quasar QSelect intercepts all events
inside its append slot and opens the dropdown, so `on_click` never fires independently. For
`ui.input` (QInput) the append slot does work, but `push_pin` is still placed adjacent for
visual consistency across all Tier 2 fields.

**Tier 2 implementation pattern** (a `ui.select` person field; adapt for inputs):
```python
with ui.row().classes("flex-1 min-w-40 items-center gap-1"):
    sel = ui.select(opts, label="identifiedBy", with_input=True, clearable=True).classes("flex-1")
    (
        ui.button("", icon="push_pin")
        .props("flat dense round size=xs")
        .tooltip("Insert default name")
        .on_click(lambda: sel.set_value(get_config().default_identified_by) if get_config().default_identified_by else None)
        .bind_visibility_from(sel, "value", lambda v: not v)   # hide once the field has a value
    )
```

Always call `get_config()` **inside the lambda at click time** — never capture the value at
render time, or the button freezes to whatever was configured when the page loaded.

**Tier 3 — Background invisible default**
Written silently into every saved record. Never shown as an editable form field.
Configured once in Settings and then forgotten.

| Field | Source | Stored |
|---|---|---|
| `institutionCode` | Settings config | per row on `collection_object` |
| `collectionCode` | Settings config | per row on `collection_object` |

Both fields are required. If either is not configured, saving any record is blocked with
a warning. Both are also enforced NOT NULL at the database level.

In the Digitize tab (and any other tab that creates records), both values are shown as
read-only display fields in the "more fields" section so the user can see what will be
recorded. They are not editable from the specimen form — to change them the user goes to
Settings.

#### Tier 3 display field — UI template

Every tier-3 field that is shown read-only in a form must follow this pattern:

```python
field_disp = (
    ui.input("fieldName", value=get_config().field_name)
    .props("readonly outlined dense")
    .classes("col-span-1")          # or whatever grid span applies
    .tooltip("Set in Settings — applies to every new record")
)

def _refresh_field_display():
    field_disp.value = get_config().field_name

ui.timer(2.0, _refresh_field_display)
```

**A searchable select (`with_input=True`) on a timer goes through
`live_select.set_options_if_changed`**: pushing even an equal list resets the typed filter, so
the full list reappears under the typed text and a click takes the wrong record.

The `ui.timer(2.0, ...)` is mandatory. NiceGUI renders each page once at load time;
any field whose value comes from mutable state (config, database) will be stale without
a periodic refresh. The timer fires every 2 seconds, re-reads the source, and updates
the display. This is the same mechanism used for DB-backed `ui.select` options.

The timer is created in the synchronous page-handler context and is per-client — it
stops automatically when the browser tab closes.

### Collection identity configuration

`institutionCode` and `collectionCode` are edited in Controlled Vocabularies; Settings only picks the default collection.
They are independent fields to allow future support for specimens from guest collections,
where the two values may differ from the home collection defaults.

### "det." display convention

Whenever an identifying person's name is shown in **any UI display context** — a list row,
a table cell, a summary line — it must be prefixed with `det.`:

```
det. Firstname Lastname
```

This applies to:
- The meta line in the identification list (`identification_list.py`)
- The "det" column in the recent specimens table (`digitize_tab.py`)
- The secondary info line in mounting session specimen rows (`mounting_session.py`)
- Label PDFs (`labels.py`) — already uses this prefix

It does **not** apply to form field labels, field placeholders, or the field value inside
an `identifiedBy` input — only to read-only display of a resolved person name.

---

### Added entries (`added_rows.py`)

What has been added to a record (identifications, biological associations; Digitize and
Records) is an **outlined pill with a faint fill**, below the form that adds it, so a new one
appears next to what was just typed.

- Every entry looks the same: icon, name, then its buttons with ✕ (remove) last, all inside
  the pill and on one line. Only colour and order differ.
- Association: green, the relationship before the name.
- **Current identification: first, blue.** Earlier ones below it: grey, no fill, with "Set
  current". Type status, sex, "det. …" and date follow the name, quieter. Removing the current
  one makes the most recent of the others current.
- Names are written as everywhere (`render_full_name`): italic, author upright.
- **There is one form, never two:** the pencil of an identification puts "Edit identification" in the place of "New
  identification", with "Cancel editing" and "Save identification"; its pill is filled stronger (`added_row(editing=True)`).
  While something is in the form for a new one, the pencil is refused: nothing entered is ever hidden (user, 2026-12-29).
  "Clear entry" in its heading, there once it holds something, empties it. verbatimIdentification is filled in only where
  the stored name differs from the taxon's name of today. A saved one has a warning in the heading (`head_warning`): a new
  identification keeps the history. While there are changes,
  the pencils are refused; only "Cancel editing" drops them. Text typed in a field with a list but not chosen counts as a
  change, and stops "Save identification" and "Add identification" (`_typed`): the field knows it only by `unpicked()`. Rejected: a second form below the pill (user, 2026-12-29).
- Tried and rejected: a framed box (reads as one more section to fill in), a solid band across
  the card (too loud).
- Build with `added_list` (after the form), `added_row`, `added_text`.

### New-entry badge standard

Whenever a widget presents the user with an item or field value that **does not yet exist
in the database and will be created on save**, it must signal this with a `✚ add` badge.
This is the single, app-wide convention for "will be created". No other icon, colour, or
label is used for this purpose.

**Visual spec (`.pf-new-badge` / `.tw-import-badge` family):**

```
✚ add
```

- Background: `var(--tp-tint)`, text: `var(--tp-secondary)`
- Border-radius: 4px; padding: 1px 6px; font-size: .72rem; font-weight: 600

All widgets that need this badge inject their own CSS class with these rules via
`ui.add_head_html`. The class names may differ per widget (`.tw-import-badge`,
`.powo-import-badge`, `.pf-new-badge`) but they must produce visually identical output.

**Where it is used:**

| Widget | Trigger | Location |
|---|---|---|
| Taxon search — TaxonWorks results | TW name not yet in local DB | Dropdown item (right side) |
| Taxon search — POWO results | POWO name not yet in local DB | Dropdown item (right side) |
| Person field | Typed name not in person table | Dropdown item (top of list) |

**Implementation note — person field:** the badge is a selectable dropdown option with key
`"✚ add <text>"`.  It is injected dynamically as the user types via Quasar's `input-value`
event (see §6).  When selected it stays in the field as-is (`"✚ add <text>"`), signalling
that the person is a pending new entry.  `get_value()` and `commit()` strip the prefix at
save time.

### Specimen-row export badges (`record_summary.py`, #170)

The shared specimen row (`rs.specimen_html`, used by Explore, Records, the record sheets
and the event sheet's specimen list) ends its name line with up to **three** trailing
badges. They are the three independent grounds `dwc_export.export_decision` withholds a
specimen on, rendered **in its own rule order** — see CLAUDE.md §5c for the policy, which
is what these render; this table is only the visual vocabulary.

| glyph | source field | states + colour |
|---|---|---|
| `lock` | `confidential` / `event_confidential` | amber `var(--tp-warning)` — this record's own flag (rules 1–2) |
| `person_off` | `ExportDecision.recorded_by_state` | `confidential` **red `var(--tp-danger)`**; `blocked` amber; `redacted` `var(--tp-base-faint)` (rules 3–4) |
| `question_mark` | `ExportDecision.determination_reasons` | amber — the determination's own certainty (rule 5) |

Three rules govern the set, and they are what keep it from growing into a row of icons:

- **One badge per *ground*, never per sub-reason.** A badge whose ground has several
  sub-reasons collapses them into one glyph and lists them all in its tooltip — the
  padlock has always done this for own-vs-event confidentiality, and the question mark
  does the same for "qualified", "not to species", and "no current identification".
- **Red is reserved for a record withheld because its collector is confidential.** Everything else withholding is amber ("restricted, not
  wrong"), and the still-exported `redacted` state is grey: it is informational, so its
  tooltip must not read as a withholding ("exported with the collector's name removed").
- **Every tooltip is a sentence naming its own consequence**, in `confidential_reason`'s
  voice. A bare noun ("Confidential") does not say what follows from it or which party it
  is about.

**The third export ground has no badge — the catalog slot carries it.** A specimen without
a catalog number (possible only in a foreign collection; CLAUDE.md §5c rule 6) renders its
catalog slot as a muted, italic "no number" (`rs._catalog_html`) with the consequence in the
tooltip. The slot already has to say *something* where the number would stand, and that
wording is the reason it is not exported — a fourth glyph beside it would say it twice.

An unrecognised `recorded_by_state` renders **nothing** rather than raising: the browse
surfaces build a whole results panel's rows in one loop, so one bad value taking down every
other row's render is a far worse failure than a missing badge.

### Digitize layout modes (normal / single-card)

The Digitize tab has two layouts, chosen in Settings (`AppConfig.digitize_layout`,
`"normal"` | `"single_card"`). The *policy/decision* lives in `docs/app_structure.md` → "Digitize
layout modes"; this is the build detail.

Both layouts use the **same cards** (`specimen_card` / `spec_visiting["card"]`,
`identification_card`, `event_card`, `bio_card`) built once — the layout only changes the
container width and which cards are visible. There is no duplicate card tree.

The form column (`dig_container`) and the check panel sit in one centred, non-wrapping row
(`dig_root`, class `tp-dig-root`); the form's `max-w-*` is set only by
`_apply_digitize_layout`: `max-w-4xl` single-card, `max-w-5xl` Mounting (a row table plus
the event card needs no more), `max-w-7xl` normal.

- **Normal:** container is `max-w-7xl`; Specimen and Identifications sit in one
  `flex flex-wrap` row (each card `flex-1 min-w-[360px]`, so they pair on wide screens and
  stack when narrow). Collecting Event and Biological Associations are full-width below.
- **Single-card (stepper):** container is `max-w-4xl`; one card shows at a time. A chip bar
  (`.tp-stepper-bar` → `.tp-step-chip`, current chip `.active`) and a Back/Next row
  (`step_nav_row`) appear; on the **last** step the Next row is hidden and the normal Save
  bar (`std_save_row`) shows instead — the single real Save is unchanged. Mounting mode
  ignores the stepper (keeps its own staging layout).

**Single source of truth for visibility:** `_refresh_card_visibility()` computes each card's
visibility as *create-mode-visible* AND (*normal* OR *is current step*). `_on_mode_toggle`,
the step nav, and the Settings save all funnel through `_apply_digitize_layout()` →
`_refresh_card_visibility()`. The step list comes from `_step_cards()` (the first card swaps
standard↔visiting). The stepper **never commits per card**; it only toggles visibility, so
value-based unsaved-change detection (which polls field *values*, not visibility) keeps
working for off-screen steps.

**Anchored Back/Next and Save (single-card only):** `step_nav_row` always, and
`std_save_row` while single-card is active, carry `.tp-sticky-bar` (`position:sticky;
bottom:0`), so a long card never scrolls them out of sight. **Sticky needs the two rules
under `.tp-main-panels` in `main.py`**: Quasar makes every tab panel a scroll container
(`.q-panel-parent{overflow:hidden}`, `.q-panel.scroll{overflow:auto}`), and a sticky element
then sticks to that never-scrolling box — i.e. it just scrolls away. Measured on a bare
NiceGUI page (header + tab panels): without the rules a `bottom:0` element sat 2400px below
the viewport after scrolling, with them it held at the viewport edge. `overflow:clip` on the
parent still clips the slide transition without being a scroll container; the panel's own
overflow is lifted **only** for the panel containing `.tp-dig-root` (`:has`), so no other tab
changes. Anything that sticks *below* the fixed header offsets by `--tp-header-h`, which a
`ResizeObserver` in `main.py` keeps equal to the header's height.

**Next and Save say whether they are ready (`ready_button.py`).** One list,
`digitize_tab._blockers()`, decides the colour and text of both buttons, the check panel's
required rows and Save's refusal, in both layouts (not Mounting, which has its own Save):

| Colour | Meaning | Click |
|---|---|---|
| blue | ready | Next adds a complete identification and moves on; Save adds complete entries and saves |
| orange outline | recommended fields are missing: of the event (`missing_event_fields`), or `identifiedBy` / `dateIdentified` once a taxon is chosen (`det_state["missing"]`) | works; Save asks as before |
| red outline | required input missing, entry half filled in, malformed event value | stays (Save: goes to that step), cursor in the field |

- Required: identifier code (visiting: the collection) and one identification. Nothing is
  required for the event. An association may be empty or complete; only a relationship, only
  a taxon or only a qualifier blocks.
- An add row with other content but no taxon is half filled in; `identifiedBy` = the user and
  `dateIdentified` = today do not count (`det_state["half_entered"]`).
- The text beside the button names what is missing; "Clear entry" beside it empties
  half-filled entries only, never what was already added.
- **Chips and arrow keys only move**, without adding or checking: they are the way past an
  unfinished step. What was entered stays in its form.
- **The empty fields are outlined in the same colour**, in Mounting too: red = must be filled
  in, orange = should be, none = optional or done (`field_outlines`; a new recommended field
  needs its label in `_RECOMMENDED_FIELDS`). Since they are in
  view on the event step, Next only counts them; Save names them. A reused, read-only event
  has no outlines, so there Next names them too.
- Mounting recommends an identification per row: "Set identification" is orange until it is set,
  and Save asks before saving without one (one question together with missing event fields).
  In its window the taxon name and "Apply" are red until a taxon is chosen.
- A step that has been left shows a green tick, an orange ring or a red ring on its chip.

**Arrow keys:** wherever there is a Back/Next pair, ←/→ press those buttons (Controlled
Vocabularies, TaxonWorks); in the Digitize steps → moves on without Next's check. Owner: `app/ui/step_keys.py`; a new pair calls
`step_keys.mark(name, bar, prev_btn, next_btn)`. Not in a field or open list, not with a
modifier key, and not behind an open dialog or map.

---

### Check panel (`check_panel.py`)

A warning-edged card to the right of the Digitize form, in **every** Digitize mode and both
layouts, after TaxonWorks' "Soft Validation" box but in this app's tokens (left border
`--tp-warning`, small grey group headings, a small solid `Add` / `Use`
button where TW has "Fix"). It never blocks; it shows *before* Save what the Save-time
dialogs would otherwise be the first to say.

- **Generic widget, tab-owned content.** `build_check_panel(findings_fn=…)` knows nothing
  about the form. The tab returns a list of finding dicts (`group`, `key`, `text`, optional
  `fix=(label, fn)`, optional `on_click` + `tooltip`); a `ui.timer` polls it and the card
  re-renders **only when `(group, key, text)` changes** (value-based, like the
  unsaved-changes guard). A fix button re-evaluates immediately.
- **Layout.** A 300px column, `position:sticky` below the header (see "Anchored Back/Next"
  for why sticky works here at all). An empty panel is `visibility:hidden`, not removed, so
  the form does not jump sideways when the first finding appears. Below 1100px there is no
  room beside the form: the panel is hidden and the same findings stand without group
  headings, everything missing in one line ("Missing: Country · Date · …"), in the bar with Back / Next (`check_strip()`, between the two buttons) or
  Save (own line above the buttons). In a narrow window these bars stay in sight in every
  mode: at the window's bottom, below the header once scrolled past. `scroll-padding` keeps
  a field reached with Tab clear of them.
- **Findings (`digitize_tab._check_findings`):**
  0. *Required inputs missing* — `Identifier code is missing` (standard), `Collection is
     missing` (visiting), `Taxon name is missing`. They come from
     `_blockers` (see "Next and Save say whether they are ready"). In Mounting: `Row N has no identification`
     (`ms_state["rows_without_identification"]`).
  1. *Half-filled entries* — an identification or association with a part missing.
  2. *Collecting Event: X is missing* — one row per label from
     `validation.missing_event_fields`, the **same** function as the Save-time
     "event is missing…" dialog (#173), which stays. Shown for a reused event too.
  3. *Existing event at these coordinates and date* — `events.find_events_at`, matching
     **only** latitude, longitude and `eventDate` (exact stored values; an incomplete key
     matches nothing). Shown only while a new event is being entered. **The row text is a
     link that opens the event in Records** to examine it; `Use` reuses it through the
     normal reuse path (read-only fields, detach-and-copy banner). The query is cached on the
     `(lat, lon, date)` triple and dropped by the cross-tab refresher `digitize_checks`.
- **In a narrow window** what the button already says (`at_button`) is left out of the bar.
- **Nothing entered is dropped**, in Records too. Save adds complete entries first
  (`_add_entered`), and refuses half-filled ones and
  while an "Edit identification" is open with changes. A `commit` never changes the staged list: a failed save is repeated with it; the Mounting Save does the same for an association
  (`confirm_pending`).

### Collecting event form (`collecting_event_form.py`) and starting from an existing record

**Four framed sections** (`form_section(title, icon)`: icon, title, own actions top
right, a thin line below). *Place* spans the width: coordinates, then country … municipality, then locality |
verbatimLocality | island; Map / Clear / Detect location sit in its header. Clear empties
the whole section (every `PLACE_FIELDS` field and the marker), and nothing outside it. Below it, three
equal columns: *Date*, *Ecology* (habitat, samplingProtocol), *Recorded by* (recordedBy,
fieldNumber). recordedBy is a `people_field`: a person field, plus a button for the next person
once it is filled. `verbatimLabel`, Confidential and the caller's buttons share the last line.
Every field is `outlined dense` (`_text`), 8 px gaps; under 900 px the grids fold to two
columns. A new event field goes into the section it belongs to, never below the frame.

**The map strictly follows the form, and the form the map:** each opening shows the coordinates and radius the form
holds; without usable ones it shows no point at all, never that of the event before. Only the view stays where it was.

**Detect location** is greyed out until latitude and longitude are both valid, and its
tooltip says what is wrong (`_refresh_lookup_btn` owns that state). General rule: a control
that cannot work yet is disabled *with the reason in its tooltip*, not left to fail on click.
Blue means clickable, grey means not available (so the cards' Clear buttons are blue too).

**Three buttons instead of a standing search field** (Digitize, `_REUSE_MODES`). No search
field is visible until one is clicked; clicking the active one again closes it.

| Button | Searches | A pick |
|---|---|---|
| Reuse existing event | events | links it, read-only, "Detach & copy to edit" banner; the search stays open. An event chosen elsewhere (Records, Mounting's recent events, the check panel) is shown just the same |
| Detach and copy | events | everything copied into a new, editable event; search closes |
| Reuse locality | distinct places (`events.locality_options`) | fills the Place section only; search closes |

**Nothing is carried over to the next specimen by itself**, except a locked collection. "Keep event"
and "Keep determination" are gone: a forgotten checkbox produced wrong records, and "Keep event"
saved a second, identical event for every further specimen. A "Reuse last" button was tried and
removed again (December 2026): for the identification it easily copies a wrong date, for the event
"Reuse existing event" does the same, with the newest events first.

**The one lock: the collection** ("Digitize other Collection", `specimen_form` `_lock`). Locked =
read-only, tinted, blue frame (`.field-locked`), and "Locked: *name*" beside Save. The lock sits
inside the field, so it is clear what it belongs to, and shows only once a collection is chosen. The lock
vibrates when it is closed, after every save, and when the locked field is clicked. It opens on a
mode change and with a new page, follows a renamed collection and lets go of a deleted one.

**Catalog number prefix** (`namespace.catalog_number_prefix`, set at the collection in Controlled Vocabularies; user,
2026-12-28). Every field for a catalog number is `number_field.build_number_field` (Digitize, Records, "Other catalog
numbers"): the prefix is fixed text in front and cannot be deleted, one types the rest. Pasted with the prefix, in any case,
it does not get it twice (cut once, on leaving the field; a number the form fills in never is). **The prefix alone is no number** and saves as NULL. Choosing another collection changes the prefix, never
what was typed. `say(why)` writes below the field, in red, why a number cannot be used, while one types.
The prefix is an element of its own in the field's prepend slot: calling `update()` on the field itself sends its value
along, over the digits typed meanwhile (#187). Nothing in the path of choosing a collection may do that.

**"+1": previous number + 1** (`specimen_form` `_number`, `specimens.next_catalog_number`). Offered
only for a collection set to *incremental* (`repository.catalog_number_incremental`, off by
default: many identifiers are not consecutive, some not numerical).
- The field starts empty behind the prefix. A click fills in the number after the one **entered
  last** in this collection with the same beginning. Not the highest: one mistyped 99999 would lead
  all later numbers astray. A number typed before the click stays and is the first.
- On until clicked again, and it closes the collection lock; opening the lock switches it off.
- The prefix alone still saves no number; the next one continues from the last real number.
- **A taken number is never skipped**: red field, and Save names it (also without "+1").
- It changes a value at every save, so it is loud when on: solid end of the field, a tab "add
  previous number +1", and the number itself beside Save, to compare with the label.

"Reuse locality" rules:
- It copies exactly `events.PLACE_FIELDS`. **Ecology is never reused with a place** (one place
  has several habitats, and a wrong one is easy to miss), nor are date, collector or labels.
- **With an event already linked or copied, a click takes the place of that event at once** (user, 2026-12-28): the form is as if
  "Reuse locality" had been used first, with the chip "Locality from #104". A second click opens the search for another place.
  In a copy, what was changed since stays; if its place was changed, the search opens instead.
- Fields already entered stay. If an event was *linked*, it is let go together with its data:
  its date and collector were never entered for the new event.
- The place of a confidential event sets **Confidential** on the new event (with a notice);
  otherwise the withheld place would reach the export through an unmarked event.
- One place = all place columns equal. Places that read the same carry their event number.

**Origin chip** (`_set_origin`, card header). A new event is the normal case and shows
nothing. Otherwise a chip names the source: *Linked to #99* (filled, with the event's summary
line below the title), *Copied from #99*, *Locality from #99*. Clicking it opens that event in
Records, except over unsaved changes there. The locality chip goes as soon as the place no
longer matches. A linked event is reloaded whenever it changes elsewhere (`_sync_linked`), also
just before detaching, so a copy never carries outdated values. No "· text" status notes beside a title: a state worth showing gets a chip.

Switching from one reused event to another unlocks the form before loading: a locked
dropdown refuses to be emptied and would keep the first event's value.

**A list typed in line by line** (contents of an incoming loan): a `.ce-line` grid per line (number, text, the
remove `row_button`), below it a boxed "Add line" and the total at the right. One empty line to start; empty lines are
left out at Save, a line that cannot be counted is refused.

---

## 4. Date input widget (date_input.py)

`attach_date_validation(inp, *, allow_interval=False, no_future=False)` — call once on any
`ui.input` that holds a DwC date field. The widget adds a single `blur` listener; it has no
other state and does not touch layout.

**Behaviour on blur:**

| Input | Result |
|---|---|
| Empty | No action |
| Valid ISO 8601 (YYYY, YYYY-MM, YYYY-MM-DD) | Silent, no change |
| Parseable non-ISO (European DD.MM.YYYY, MM.YYYY, missing zero-padding) | Normalised in place; "Normalised: old → new" info notification |
| Invalid (unrecognised pattern, bad calendar date) | Field wiped; warning notification with format hint |
| Future date when `no_future=True` | Treated as invalid: field wiped, warning notification |
| Interval when `allow_interval=False` | Treated as invalid |

**Parameters:**
- `allow_interval=True` — for `eventDate` only (accepts `YYYY-MM-DD/YYYY-MM-DD`)
- `no_future=True` — for `dateIdentified` fields (rejects dates after today)

**Where it is used:**

| Tab / widget | Field | Flags |
|---|---|---|
| Digitize (`digitize_tab.py`) | `eventDate` | `allow_interval=True` |
| Records (`records_tab.py`) | `eventDate` (×2, edit and create) | `allow_interval=True` |
| Import & Assign (`import_assign.py`) | `dateIdentified` | `no_future=True` |
| Identification list (`identification_list.py`) | `dateIdentified` (×2, add and edit) | `no_future=True` |

**Where a full day is needed** (permits, loans) the form also asks `not_a_full_date`: the widget
accepts a year or a month, and Save would refuse it only at the end.

**Tab responsibility:** the widget only validates on blur. Loading an existing record's date
value into the field, and keeping it live if the source can change, are the tab's
responsibility — not the widget's.

---

## 5. Taxon search widget (taxon_search.py)

A single reusable widget used wherever a taxon needs to be searched and selected:
specimen identification (Digitize, Records, Import & Assign), biological associations,
and any future tab. The caller controls which data sources are queried and whether results
are filtered by nomenclatural code. The widget has no knowledge of which tab it lives in.

### Signature

```python
build_taxon_search(
    session_factory,
    on_select=None,
    *,
    nomenclatural_codes: list[str] | None = None,
    sources: tuple | list = ("local", "taxonworks"),
    placeholder: str = "Enter genus or species name…",
) -> dict
```

**`sources`** — which APIs to query, in order. Each listed source always runs; there is no
conditional fallback. Valid values: `"local"`, `"taxonworks"`, `"powo"`.

**`nomenclatural_codes`** — if set, filters the local DB section to only those codes
(e.g. `["ICN"]` for plants/fungi). Does not filter TW or POWO — those are authoritative
for their own nomenclatural domain.

**`on_select(taxon_id: int)`** — optional callback, called once after the local DB record
is confirmed. Tabs that need to react immediately (Digitize, Records) use this. Tabs that
read the selection later (bio associations) poll the state dict instead.

### State dict

```python
{"taxon_id": int | None, "label": str, "clear": callable}
```

| `taxon_id` | Meaning |
|---|---|
| `None` | Nothing selected |
| `-1` | TW or POWO import is in progress — do not read yet |
| `N > 0` | Confirmed local DB id |

`label` — plain-text name of the selected taxon (e.g. `"Achillea millefolium"`). Always
present; callers that don't need it ignore it.

### States

- **Empty** — no value entered; field shows placeholder text.
- **Searching** — user is typing; dropdown is open showing results from each source in order.
- **Selected** — a taxon has been picked; the input is hidden and replaced by a styled
  display showing the exact dropdown item HTML (including any import badge). An ✕ button
  clears the selection and returns to Empty.

### Dropdown sections

Sections appear in `sources` order. Each always runs if listed.

**Local ("In database")** — searched first; 150 ms debounce; filtered by
`nomenclatural_codes` if set. ICN taxa are prefixed with 🌿 in both the dropdown and the
selected display. Synonyms shown as: *name* ✗ = *Accepted name* ✓.

**TaxonWorks** — names already in the local DB are filtered out (deduplication). Remaining
results carry the **✚ add** badge (blue). Hovering the badge shows: *"This taxon and its
parent taxa were imported from TaxonWorks"*. Clicking imports the taxon (and all parent
ranks) into the local DB in the background; `taxon_id` is set to `-1` until import
completes, then to the confirmed DB id.

**POWO (Plants of the World Online)** — only included when `"powo"` is in `sources`.
Results carry the **🌿 add** badge (green). Hovering shows: *"This taxon was imported from
Plants of the World Online (POWO)"*. Clicking imports via the IPNI/POWO API chain.
POWO always runs alongside TW — it is not a fallback.

### Import badge behaviour

The badge rendered in the dropdown item is reused verbatim in the Selected state (the
selected display shows the exact same HTML). This means the badge and its tooltip are
always visible when a TW or POWO taxon is selected, reminding the user that the taxon was
externally sourced.

### Where it is used

| Tab / widget | `sources` | `nomenclatural_codes` | Notes |
|---|---|---|---|
| Digitize (`digitize_tab.py`) | `("local", "taxonworks")` | None | via `on_select` callback |
| Records (`records_tab.py`) | `("local", "taxonworks")` | None | via `on_select` callback |
| Import & Assign (`import_assign.py`) | `("local", "taxonworks")` | None | state dict polled |
| Identification list (`identification_list.py`) | `("local", "taxonworks")` | None | state dict polled |
| Bio associations — Digitize (`digitize_tab.py`) | `("local", "taxonworks", "powo")` | `bio_codes` (mutable list) | state dict polled; `label` used |
| Bio associations — Records (`records_tab.py`) | `("local", "taxonworks", "powo")` | `bio_codes_local` | state dict polled |

`bio_codes` is a mutable list mutated in-place by the "Show animals too" toggle and the
Settings page. The widget reads it on every keystroke, so toggling takes effect
immediately without rebuilding the widget.

---

## 6. Person field widget (person_field.py)

`build_person_field(session_factory, label, ...)` — a reusable person-select field backed
by the `person` table. Renders directly into the caller's NiceGUI context (no wrapper
element is created). The caller owns the container.

### Signature

```python
build_person_field(
    session_factory,
    label: str,
    *,
    used_in,
    default_fn=None,
    initial_value: str | None = None,
    on_change=None,
    classes: str = "flex-1",
) -> dict
```

**`used_in`** — required: the FK columns the field stands for (`persons.USED_AS_RECORDED_BY`,
`…_IDENTIFIED_BY`, `…_RIGHTS_HOLDER`, `…_CONTACT`). It decides what "recently used" means for
this field — see §6b "Order of the list".

**`default_fn`** — zero-argument callable returning the push_pin default string. Called at
click time, never at render time (so the default is always current even if config changes
after the page loads). If `None`, no push_pin button is rendered.

**`initial_value`** — pre-populate the field (e.g. a value loaded from a DB record). If
the value is not in the current person options it is added as a freestanding entry so the
field shows the right value immediately.

**`on_change`** — optional callback fired on every value change, after the indicator
updates. Used by tabs that react to event-field edits (e.g. Digitize tab marks the event
as dirty on every field change).

**`classes`** — CSS classes on the `ui.select` element. Default `"flex-1"` fills the
available width inside the caller's flex container.

### Returned state dict

```python
{
    "get_value": callable,   # → str | None; strips whitespace
    "set_value": callable,   # set_value(val: str | None)
    "commit":    callable,   # commit(session) — see below
    "refresh":   callable,   # force-refresh options from DB immediately
}
```

### Visual: new-entry indicator

When the user types a name that is not in the person table, a **`✚ add <typed text>`**
option appears at the **top of the dropdown** alongside matching existing persons.
Selecting it sets the field value to `"✚ add <name>"`, keeping the prefix visible so the
user can see it is a pending new entry and still correct or clear it before saving.

This is the app-wide convention (see §3 — new-entry badge standard). No separate badge
element or CSS injection is needed — the prefix in the option label is the indicator.

The indicator disappears automatically if:
- the user types a name already in `_known` (the option is not added)
- `commit` is called (the name is added to `_known`; the next `input-value` event omits it)

**How it works technically** (mirrors `taxon_search.py`):

- A `ui.input` is used for typing.  An absolutely-positioned `div` (`.pf-dropdown`) below
  it is shown/hidden as the user types.
- On each `value_change` event the dropdown is rebuilt: matching persons as plain
  `.pf-item` rows, plus a `<span class="pf-new-badge">✚ add</span> <name>` row at the top
  when the typed text is not an exact match in `_known`.
- Clicking a row calls `_enter_selected()`, which hides the input, shows the
  `.pf-selected-display` div (styled like an outlined input), and fires `on_change`.
- A `✕` button in the selected display calls `_clear()` to return to the search state.
- On input `blur`, the dropdown hides after a 0.2 s delay so that dropdown-item clicks
  register first — the same pattern as `taxon_search.py`.
- There is no free-text entry; the user must select from the dropdown.
- The 2-second refresh timer only updates `_known`.  The dropdown is rebuilt fresh on every
  keystroke, so new persons added elsewhere are visible immediately after the user starts
  typing again.

#### Flushing orphaned input text on blur

When the user types in the field and then tabs away without selecting a dropdown item, the
`ui.input` retains the typed text visually, but `_value[0]` was never set — so
`get_value()` returns `None` and the text is logically invisible to the save path.

The fix is to clear the input at the end of the blur handler, *after* the selection window:

```python
async def _on_blur(_) -> None:
    await asyncio.sleep(0.2)   # let dropdown item click register first
    dropdown.style("display:none")
    # If nothing was selected, wipe orphaned text so the field is
    # visibly and logically empty.
    if _value[0] is None and inp.value:
        inp.value = ""
```

The 0.2 s sleep is already there to give NiceGUI time to deliver a dropdown-item click to
Python before the blur handler runs.  If a click did arrive, `_enter_selected` will have
set `_value[0]`, so the guard `_value[0] is None` is False and the text is preserved.

**This pattern applies to any custom `ui.input` + dropdown widget** where selection is
mandatory and free-text entry is not allowed.  Always pair the 0.2 s blur delay with the
orphaned-text guard.

### commit(session)

Call `commit(session)` inside the tab's save transaction, **before** writing the main
record:

```python
with session_factory() as s:
    with s.begin():
        person_state["commit"](s)          # ensures Person row exists
        ev_svc.update_collecting_event(s, ev_id, recorded_by=person_state["get_value"](), ...)
```

`commit` is a no-op if the field is empty or the value is already in `_known`.

Internally `commit` calls `persons_svc.get_or_create_person` (not `create_person` directly)
— see **§6a** below for why this matters when multiple person fields share one transaction.

`recorded_by` and `identified_by` on the DB models are plain text fields with no FK to
the person table. `commit` creates the person row purely to keep the autocomplete table
populated — it does not satisfy any constraint.

---

## 6a. get_or_create pattern for lookup-table rows

**Problem:** A page may contain multiple widgets that each reference the same lookup table
(e.g. two `build_person_field` instances for `identifiedBy` and `recordedBy`).  If the
user types the same new name in both fields and the tab calls `commit` on each widget
inside a single `with s.begin()` block, the second `commit` would try to `INSERT` a row
that the first `commit` has already `flush()`-ed — hitting the `UNIQUE` constraint and
rolling back the entire transaction.

**Why the query finds the row:** SQLAlchemy's `session.flush()` writes the `INSERT` to the
database within the open transaction.  A subsequent `session.query()` on the *same session*
(same connection, same transaction) sees the flushed row before `commit()` is called.
This is standard SQLAlchemy behaviour — the session's identity map and the underlying
database connection share the same transaction, so flushed writes are immediately visible
to later reads in that session.

**Solution:** use `get_or_create` instead of a bare `create`:

```python
# app/services/persons.py
def get_or_create_person(session, *, full_name: str) -> Person:
    existing = session.query(Person).filter_by(full_name=full_name.strip()).first()
    if existing:
        return existing
    return create_person(session, full_name=full_name)
```

**Rule:** any service function that inserts into a table with a `UNIQUE` constraint and
may be called more than once per transaction (from different widgets or commit paths)
**must** use a `get_or_create` variant.  A bare `create` is only safe when the caller
guarantees at most one insert per unique key per transaction.

**Applies to:** `person`, and any future lookup table (locality, institution, etc.) that
follows the same "free-text entry → autocomplete table" pattern.

### Live options refresh

The widget creates a `ui.timer(2.0, refresh)` internally. No external timer is needed.
Tabs that need to trigger an immediate refresh when the person table changes elsewhere
(e.g. after a person is added via the Controlled Vocabularies tab) should call
`person_state["refresh"]()` directly.

### Placement convention

The widget renders a `ui.select` plus (optionally) a push_pin button directly into the
current context. The caller must wrap both in a flex row/div:

```python
with ui.row().classes("flex-1 min-w-40 items-center gap-1"):
    def _default_idby() -> str | None:
        with session_factory() as s:
            return pd_svc.get_defaults(s)[0]

    person_state = build_person_field(
        session_factory, "identifiedBy",
        default_fn=_default_idby,
        initial_value=loaded_value,
    )
```

**Important:** person defaults live in the `person_defaults` DB table, not in
`AppConfig`/`config.json`. Always retrieve them via `pd_svc.get_defaults(session)` —
`[0]` for `identified_by`, `[1]` for `recorded_by`. Never use `get_config()` for this.

The push_pin button uses `bind_visibility_from(sel, "value", lambda v: not v)` — it is
only visible when the field is empty, consistent with Tier 2 field behaviour (see §3).

### Where it is used

| Tab / widget | Field | `default_fn` | `on_change` |
|---|---|---|---|
| Digitize (`digitize_tab.py`) | `recordedBy` | `default_recorded_by` | `_on_event_field_edit` |
| Records — specimen form (`records_tab.py`) | `recordedBy` | `default_recorded_by` | — |
| Records — event form (`records_tab.py`) | `recordedBy` | `default_recorded_by` | — |
| Identification list — edit panel (`identification_list.py`) | `identifiedBy` | `default_identified_by` | — |
| Identification list — add panel (`identification_list.py`) | `identifiedBy` | `default_identified_by` | — |
| Import & Assign (`import_assign.py`) | `identifiedBy` | `default_identified_by` | — |

### In-memory mode (Digitize)

In the Digitize tab, identification data is held in an in-memory list (`_dets`) until the
whole specimen record is saved. At the point of adding an identification to the list
(`_do_add`), `commit` is called in a short separate transaction:

```python
with session_factory() as s:
    with s.begin():
        add_idby_state["commit"](s)   # creates person if new
_dets.append({..., "identified_by": add_idby_state["get_value"](), ...})
```

Person creation is independent of the specimen record — creating the person row early is
always safe and means the name is available in autocomplete from that point forward.

## 6b. Custom dropdown widget pattern

Use this pattern for any field that needs a styled dropdown with keyboard navigation but
is not backed by the `person` table. `type_status_field.py` is the canonical example.
Do **not** use `ui.select` with `new_value_mode` for this purpose — Quasar's QSelect
requires Enter to commit a typed value and does not let you navigate with arrow keys.

### Anatomy

Every custom dropdown widget is built from five elements inside a positionally-anchored
wrapper div:

```
wrap (position:relative, class="custom-dropdown-field ...")
├── inp          ui.input — the text field the user types into
├── sel_display  div.pf-selected-display — shown instead of inp once a value is picked
│   ├── sel_content  ui.html — the selected value (may contain badge HTML)
│   └── ✕ span  — clears the selection and returns to the search state
└── dropdown     div.pf-dropdown — absolutely positioned below inp; hidden by default
    └── (rebuilt on every keystroke as .pf-item divs)
```

The `pf-*` CSS classes are defined in `person_field.py` and shared by all widgets that
follow this pattern. Inject them via `ui.add_head_html(_CSS)` (import from
`person_field.py` or copy verbatim).

### Keyboard navigation

Every list gets `person_field.keep_cursor(dropdown)`: a press in it leaves the cursor in the field.
Without it the field's blur closes the list 0.2 s after the press, and a button held longer
chooses nothing (0.1.1 on Windows). The input has `autocomplete=off`, so the browser's own
suggestions, which choose nothing here, do not lie over the list.

All custom dropdowns get arrow-key and Enter navigation automatically via a single
client-side JS event-delegation handler defined in `person_field._NAV_SCRIPT`.

**Rules to follow so a new widget participates:**

1. The outer wrapper div **must** carry the class `custom-dropdown-field`:

   ```python
   wrap = ui.element("div").style("position:relative").classes(f"custom-dropdown-field {classes}")
   ```

2. The dropdown container **must** use the class `pf-dropdown` (or `tw-dropdown` for
   taxon-search family widgets). Items inside it **must** use `pf-item` (or
   `tw-dropdown-item`).

3. Inject the script **once per page** — it is idempotent via a `window` guard:

   ```python
   from app.ui.person_field import _NAV_SCRIPT
   ui.add_head_html(_NAV_SCRIPT)
   ```

4. Add the active-highlight CSS to your widget's `_CSS` block:

   ```css
   .pf-item.dropdown-item--active { background: var(--tp-chosen) !important; }
   ```

**Enter waits for the list.** Every fill calls `mark_term(dropdown, term)`; while the list still
answers an older text, Enter is held and replayed, so fast typing never picks from the old list.
Until then Tab and mouse clicks wait too (max. 1.5 s); typing on cancels the Enter. An Enter
that is given up says so. A slow source never reopens a taxon list the user has closed.

The JS handler listens on the document in capture phase. On ArrowDown/ArrowUp it moves
the `dropdown-item--active` class through the visible `.pf-item` children (wrapping at
both ends). On Enter it clicks the active item; if no item is active but exactly one item
is visible, it clicks that item automatically (useful when the user has typed enough to
narrow to a single match).

### Focus → show behaviour

To make the dropdown open as soon as the user tabs into the field (so arrow keys work
immediately without typing first), add a focus handler:

```python
inp.on("focus", lambda _: _update_dropdown(inp.value or ""))
```

This is present in `person_field.py` and `type_status_field.py`. Omit it for async
widgets (e.g. taxon search) where showing results on every focus would trigger unwanted
API calls.

### Order of the list

An **empty** field on a DB-backed vocabulary (persons, every `Vocabulary`, biological
relationships) opens with the **most recently used entry first**; never-used entries follow
alphabetically. As soon as something is typed, the matches are alphabetical. The first row is
highlighted, so click + Enter takes the last used entry.

"Used" is derived, never stored (`services/recency.py`): the latest `updated_at` among the
records pointing at the entry, queried when the field opens. For persons it counts per field.
Closed standard lists (sex, qualifier, typeStatus) keep their fixed order.

**Taxon names** go by rank instead, highest first, in every list that offers them
(`taxa.rank_key`). Only the very name typed goes before: Enter takes the first row, and typing
"Curculio" must not give Curculionidae.

### Label of a filled field

The selected display carries the field's name in small type (`.pf-selected-label`), as a
filled text input does. Every custom dropdown must render it.

### Blur guard — orphaned input text

After the dropdown closes, the user may have typed text that was never selected. Always
pair the 0.2 s blur delay with an orphaned-text guard (see §6 for the full explanation):

```python
async def _on_blur(_) -> None:
    await asyncio.sleep(0.2)          # let dropdown click register first
    dropdown.style("display:none")
    if _value[0] is None and inp.value:
        inp.value = ""                # wipe text that was never committed
```

### Free-text vs. selection-only

| Mode | Behaviour |
|---|---|
| **Selection-only** (person field) | User must pick from dropdown; blur with no pick wipes text |
| **Free-text allowed** (type-status field) | Custom entry appears as a `✎`-badged item at the top of the dropdown; picking it commits the typed text |

For free-text widgets, the custom item is built in `_update_dropdown` whenever the typed
text is not in the predefined list:

```python
if term.strip() and term.strip() not in PREDEFINED:
    custom_html = f'<span class="ts-custom-badge">✎</span>{escape(term.strip())}'
    item = ui.element("div").classes("pf-item pf-item--new")
    with item:
        ui.html(custom_html)
    item.on("click", lambda _, t=term.strip(), h=custom_html: _enter_selected(h, t))
```

The `✎` badge (amber, `.ts-custom-badge`) is defined in `type_status_field.py` and
signals "custom / non-standard value". Do not reuse the blue `✚ add` badge for this
purpose — that badge is reserved for "will create a new DB row" (§3).

### State dict

Every custom dropdown widget must return at minimum:

```python
{"get_value": callable, "set_value": callable}
```

`get_value()` returns the clean string value (no badge prefix) or `None`.
`set_value(val)` sets the field programmatically — used when loading an existing record.
Add `"commit": callable` only if the widget creates DB rows on save (person field pattern).

### Checklist for a new custom dropdown widget

- [ ] Outer wrapper has `custom-dropdown-field` class
- [ ] Dropdown container uses `pf-dropdown` class; items use `pf-item`
- [ ] `ui.add_head_html(_CSS)` and `ui.add_head_html(_NAV_SCRIPT)` called in the builder
- [ ] Active-highlight CSS in `_CSS` block
- [ ] Blur handler has 0.2 s delay + orphaned-text guard
- [ ] Focus handler added if the field should open on tab-focus (static options only)
- [ ] Returns `{"get_value", "set_value"}` state dict

---

## Media button + popup (media_panel.py)

`build_media_button(session_factory, *, target_kind, target_id_getter=None, staged=False,
on_change=None, icon, tooltip)` renders a compact **icon button with a count badge** that
opens a popup gallery — the progressive-disclosure entry point for the infrequently-used
media feature (the gallery is one click away; the badge shows the attachment count).
`target_kind` ∈ `{"collection_object", "collecting_event", "biological_association"}`.
Returns `{button, refresh, has_content, commit, clear, staged_items}`.

**Two modes:**
- **Bound** (`staged=False`, Records): every mutation writes straight to the DB via
  `media_svc` (add/update/set_primary/delete); the count comes from
  `media_svc.count_attachments`.
- **Staged** (`staged=True`, Specimen Digitization): the record doesn't exist yet, so files
  are written to the content-addressed store immediately (`store_bytes`) and held in an
  in-memory list; thumbnails still render via `/media/<rel>`. On Save the host calls
  `commit(session, target_id)` → `media_svc.attach_stored(...)` per item **inside the save
  transaction** (atomic). The host also wires `has_content()` into its unsaved-changes check
  and `clear()` into save / mode-switch resets.

**Popup contents:**
- **Batch upload** — `ui.upload(multiple, auto_upload, on_upload=…)`; `on_upload` fires once
  per file, covering single and multi-file selection in one action. (Do **not** also wire
  `on_multi_upload` — both firing double-processes each file.)
- **Gallery** — flex-wrap of fixed-width cards (≈230px). Each card: a `/media/<rel>`
  thumbnail (image) or category icon + download link, then the metadata **inline beneath the
  file** (no modal — the important fields must be visible without an extra click):
  - **caption** — `ui.input`, commits on blur.
  - **licence** — `ui.select` (`vocab.LICENSE_OPTIONS`) + a Tier-2 push_pin button
    (inserts `config.default_license`); commits on change.
  - **rightsHolder** — a `person_field` (Tier-2 push_pin *inside* the field inserts
    `person_defaults.default_rights_holder_id`); commits on change. (No title/creator —
    deliberately trimmed; rightsHolder suffices.)
  - a bottom row: category `ui.select`, primary star, delete.
  A category **filter** select narrows the gallery. Bound mode writes each change to the DB
  (`update_media` / `update_attachment`); staged mode updates the in-memory entry.
- **person_field pin fires on_change:** so the inline rightsHolder pin commits, the
  push_pin path in `person_field.py` now calls `on_change` after `set_value` (it's a user
  action; `set_value` itself stays silent to avoid loops).

**Snapshot-before-render:** attachments + their `media` are read into plain dicts inside a
session so the gallery renders after the session closes (no DetachedInstanceError).

**Placement:** Records — a specimen-media button (specimen form), an event-media button (in
the Collecting Event card header, both the specimen view and the standalone Event form), and
a per-association button on each association row. Digitize — staged specimen, event, and
per-association media buttons (hidden in mounting). Files are served via
`app.add_media_files("/media", media_dir())` (registered in `main.py`), range-request aware
for audio/video.

## External resource identifier button + popup (external_id_panel.py)

`build_external_id_button(session_factory, *, target_kind, target_id_getter=None,
staged=False, staged_store=None, on_change=None, tooltip)` mirrors the media button: a
link-icon button with a count badge opens a popup. `target_kind` ∈ `{"collection_object",
"biological_association"}`. Returns `{button, refresh, has_content, commit, clear,
staged_items}`; bound + staged modes work exactly as the media button.

- **Deliberately minimal:** the popup lists existing identifiers (each the URI as a
  clickable link + delete) and a **single "Resource identifier (URI)" input**. No source
  dropdown, no label field — the user pastes only the URI. `source` is left unset (nullable
  column kept for future flexibility).
- **Modal buttons** follow the app convention: **Abort** (flat) + **Save & close**
  (secondary, adds the entered URI then closes). Deletes apply immediately.
- **Placement:** Records — a button at the lower-right of the specimen card (beside the
  media button) and on each association row. Digitize — staged specimen + per-association
  buttons, committed on Save (per-association via `finalize_specimen`'s returned ids).

## Rearing / life-stage button + popup (life_stage_panel.py)

`build_life_stage_button(session_factory, *, target_id_getter=None, staged=False,
staged_store=None, on_change=None, tooltip)` — a timeline-icon button with a count badge for
a reared specimen's life-stage history. Same bound/staged structure as the media and
external-id buttons; returns `{button, refresh, has_content, commit, clear, staged_items}`.

- **Popup:** lists existing stages (`lifeStage · basisOfRecord · eventDate`, delete each)
  and an add form — `lifeStage` (`vocab.LIFE_STAGE_OPTIONS`, default `larva`),
  `basisOfRecord` (`vocab.BASIS_OPTIONS`, default `HumanObservation`), and `eventDate`
  (a `ui.input` with `attach_date_validation(allow_interval=True)`). **Abort / Save & close.**
- **Semantics:** each row is an earlier stage of the *same individual*; the locality is the
  specimen's collecting event (not duplicated). The preserved stage stays on
  `collection_object`. The service `life_stage_facets()` returns the export facets
  (preserved first) for the Phase-3 DwC export.
- **Placement:** the third footer button on the specimen card (rearing · resource id ·
  media), lower-right. Records (bound) + Digitize (staged, committed on Save). Specimen-only
  (rearing is per individual; not on events/associations).

## CatalogNumber and printing workflow

CatalogNumber format: `prefix of the own collection's namespace + 5-digit zero-padded ascending number`
(e.g. `JJPC-00001`, `JJPC-03963`). Generated via `id_svc.reserve_sequential_codes()`.

Code label layout (a **fixed 18 × 7 mm box**; follows the user's own template): the **QR on
the left**, and to its right a left-aligned stack — the full collection name (tiny), the
**prefix with its separator** (`JJPC-`, since the DB codes are `JJPC-00304`), and
the sequence **number** (large, regular weight). The QR encodes the whole `JJPC-00304`. The
box never changes size; the text shrinks to fit it (`labels._id_layout`, from the bundled
font's own advance widths, identical for both PDF backends and the preview):

1. the collection name shrinks from 2.5 pt to 2.0 pt on one line (≈ 37 characters);
2. below that it wraps onto two lines at 2.0 pt, broken at a space, and the number gives up
   the height of the second line (10.1 → 8.0 pt; ≈ 65 characters);
3. the number also shrinks for width (6+ digits, `_id_number_font_pt`), never below 6.5 pt;
4. anything that still does not fit raises `LabelDoesNotFit` naming the cause — the sheet is
   refused (preview shows the message, Print keeps the queue), never widened or clipped. The
   Collections dialog runs the same check (`identifier_name_problem`) and asks before saving
   such a name ("Save anyway" — the name is a record, not a label).

Before 2026-10-16 the box sized to its content: a name over ~31 characters silently widened
the label (96 characters → 39.6 mm). Built by `labels._id_label_inner` + `_ID_TEXT_CSS`.

**Cutting layout + borders.** All label sheets tile with a small `_LABEL_GAP` between
labels (`border-collapse: separate`), so each label keeps its **own complete border** and
neighbours are visibly separated, yet the gap is small enough that a **single cut down the
gap** parts them — no leftover strip, not two cuts. Labels within a group get this small
gap; different groups keep the large `_GROUP_GAP`. Each label type's border is a config
choice — `"black"` (a thin solid cut-guide line) or `"none"` — independently per type
(`AppConfig.label_border_data` / `_determination` / `_identifier`, default black;
`labels._border_rule`), set in Settings and passed into `identifier_sheet` / `grouped_sheet`.

### CatalogNumber lifecycle

Codes are created in two ways:
1. **Plain generation** — Labels tab, reserve a batch, print, pin physically.
2. **Mounting Session** — codes generated atomically at save time alongside the DB records.

Normal Specimen Digitization does **not** send anything to the print queue.

### Mounting Session mode

A special mode of the Digitize tab. The collecting event section, `recordedBy`, and
biological associations are shared with normal mode (same widgets, same DOM). The mode
toggle swaps visibility between:

- **Standard mode**: taxon/sex/count/etc. fields + "Save specimen" button.
- **Mounting Session**: "Specimens to be labeled" card + "Save specimens and print labels"
  button (`mounting_session.py`).

Toggling wipes all unsaved fields (both modes) for consistency.

#### Specimens to be labeled card

Each row represents one specimen. Rows are added/removed dynamically. Per-row fields:

| Field | Tier | Default |
|---|---|---|
| `specimens` (individualCount) | 1 | `1` |
| `preparations` | 1 | `pinned` |
| `lifeStage` | 1 | `adult` |
| `disposition` | 1 | `in collection` (hardcoded at save) |
| `basisOfRecord` | 1 | `PreservedSpecimen` (hardcoded at save) |
| `institutionCode` | 3 | from config |
| `collectionCode` | 3 | from config |
| identification | per-row modal | taxon: none (required before save); `identifiedBy` and `dateIdentified`: the configured person and today |

The catalog number is shown as `[auto]` and assigned at save time.

#### Row identification display

When an identification is set, the row shows:

- A button with the taxon name and a ✓ icon (click to re-open the modal).
- A secondary line in muted text with all non-empty metadata, dot-separated:
  `sex · typeStatus · qualifier · det. Firstname Lastname · dateIdentified`

#### Set identification modal

`build_identification_fields(with_verbatim=False)` — the fields of the identification form:

| Field | Widget |
|---|---|
| taxon | `build_taxon_search` (local + TaxonWorks) |
| `identifiedBy` | `build_person_field` with push_pin default |
| `dateIdentified` | `ui.input` + `attach_date_validation(no_future=True)` |
| `sex` | `ui.select` (`_SEX_OPTIONS`) |
| `typeStatus` | `build_type_status_field` |
| `qualifier` | `build_choice_field` (the closed list) |
| `remarks` | `ui.input` |

Buttons: **Cancel** / **Apply to all below** / **Apply**. "Apply to all below" copies the
identification to all rows from the current one downward — the fast path for a vial where
all specimens are the same species. A copy-from-previous (↑) shortcut and copy-to-all-below
(↓) shortcut also appear inline on rows.

#### Save behaviour

One transaction. `id_svc.reserve_sequential_codes()` generates all codes at once. The loop
creates one `collecting_event` on the first iteration and reuses its ID for all subsequent
specimens. Each specimen is finalised through the shared seam
`services.specimens.finalize_specimen(..., queue_labels=True, source=SOURCE_MOUNTING)`, which
binds the reserved code and queues **data + identifier + determination** labels for that
specimen under one shared print group. Biological associations (shared from the bio section)
are applied to every specimen row. Mounting is the only create mode that queues labels — see
`docs/workflows.md` → "Print-queue policy by create mode" for the authoritative per-mode policy.

### Grouped print sheet layout

The print queue (all sources, not just Mounting) renders as a **grouped, column-aligned
sheet** (`labels.py::grouped_sheet`, fed by `print_queue.py::queued_groups`):

- **Groups = queue additions.** Rows enqueued in one operation share a `print_group_id` +
  a `source` header (`SOURCE_MOUNTING` "Mounting Session", `SOURCE_IDENTIFIERS`
  "New identifiers", `SOURCE_REPRINT` "Reprint", `SOURCE_IDENTIFICATIONS`
  "Identification labels"). Allocate the id once per batch with
  `next_print_group_id(session)` (columns added in migration 0028). Groups flow as
  inline-block boxes that wrap, separated by a large gap.
- **Within a group, one column per specimen**, with bands stacked top→bottom: **data /
  identifier / determination**. The chunk `<table>` is `border-collapse: separate` with a
  small `_LABEL_GAP`, so **every label keeps its own complete border** and neighbours are
  separated by a thin gap — small enough for one cut down the gap, no leftover strip
  (decided 2026-07-07: small gap within a group, large gap between groups; only same-group
  labels need cutting in one run). Built as an HTML `<table>` per chunk (WeasyPrint's
  grid/inline-block sizing is unreliable; tables are not). Wide groups wrap at
  `_LABELS_PER_ROW` columns. Per-type borders come from config (`AppConfig.label_border_*`,
  default black; see "Code label layout" above); gap metrics are named constants in
  `labels.py` — tune by eye against a real PDF.
- **A gap wider than one cut lane means "different group" — and nothing else (requirement,
  2026-10-06).** Two gap sizes exist on the sheet and each has exactly one meaning: the
  small `_LABEL_GAP` separates labels that are cut apart with **one cut**; the large gap
  separates **groups**, and is what stops labels of one batch being pinned to the wrong
  specimens. So a wide gap must never appear *inside* a batch of like labels: it costs a
  second cut and reads as a group boundary that is not there. Consequence for wrapping:
  a **single-band group** — identifier-only ("New identifiers") or determination-only
  ("Identification labels") — that exceeds `_LABELS_PER_ROW` is **one multi-row table**
  (`.id-grid` / `.det-grid`), so the gap between its rows is the same single
  `border-spacing` as between its columns. Wrapping each row into its own chunk table
  stacks two border-spacings plus `_CHUNK_GAP` (~2.3 mm) and is wrong for these groups.
  A **multi-band** group (data / identifier / determination per specimen) still wraps into
  separate chunks: there each chunk is a row of *specimens*, and the wider gap between
  chunks keeps one specimen's stacked labels visibly together. Any new label kind that can
  form a single-band group must follow the single-table rule.
- **Column reconstruction:** a data/determination row joins its column by
  `collection_object_id`; an identifier row joins by its label code's `collection_object_id`
  (set at assign time), or stands alone if the code is reserved-but-unassigned (a pre-print
  identifier batch → an identifier-only group).
- **Earlier prints:** "Open folder with previous prints", top right, opens that folder with the newest sheet selected.
  Nothing in the app reads the PDFs again, so its "?" says that old ones can be deleted.
- **Timestamp + archival:** the sheet prints a small "Printed: …" timestamp; on print, the
  PDF is saved to `config.printed_pdf_dir` (default `data/printed_labels/`,
  `config.printed_pdf_dir()` resolves + creates it) as `labels_<YYYYMMDD-HHMMSS>.pdf` before
  the queue is cleared, for reprint/audit.

**Planned (not built):** re-printing existing records by sending them to the print queue.
The `enqueue_*` services are standalone, so this is an "enqueue for an existing
`collection_object`, no `assign_code`" path (its own group, `SOURCE_REPRINT`);
`finalize_specimen` is create-time only and need not change.

---

## Controlled Vocabularies tab — section tabs

The tab renders **one section per tab** (People, Collections / Institutions, then one per
`VOCAB_REGISTRY` entry) inside `ui.tabs()` + `ui.tab_panels(...)`, with labelled **Prev /
Next** buttons that wrap around, so the sections form a ring. Always enabled — unlike the
Digitize stepper (a layout *preference*), this is the only layout here, because the lists
(people, countries, states) grow without bound.

Build constraint, learned the hard way:

- **Label the Prev / Next buttons.** Quasar draws its own `‹ ›` arrows *inside* the tab strip
  to scroll it when it overflows; two unlabelled arrow pairs side by side read as one control
  with two meanings.

**One list, one form, one merge window (#184, the pattern for the other windows).** Owner:
`app/ui/vocab_windows.py`. `vocab_list`: heading, filter and "Add …" in one row, 50 rows a page;
the filter searches all of them. `build_entry_window`: the same window adds and edits; a section
passes only its fields (framed sections, `text_field`), what they show and what is saved. The
required name is outlined in red and named beside Save until it is filled in; the cursor starts
there, Enter saves. `build_merge_window`: what is deleted, what is kept, how many records
change. The list is redrawn only when its rows changed, or it would jump back to page 1 every
two seconds. *Tags & data attributes* and *Biological relationships* (`tw_vocab_section.py`) use
it too; their TaxonWorks buttons stand before "Add …", hidden without TaxonWorks. A merge that is
not possible says why in the merge window.

### Form cards, headings and sections

The look of the collecting event form is the look of every data-entry form (Digitize, its
Mounting rows and "Set identification" dialog, the windows of Records):

- **Card heading** — `card_heading(title)` (`card_heading.py`): Specimen = `bug_report`,
  Identifications / Specimens to be labeled = `label` (all in the text colour), Collecting
  Event = `place` blue, Biological Associations = `eco` green. The leaf means associations
  only; Ecology is `forest`.
- **A toggle is one choice.** What stands beside it, another toggle or a button, keeps clearly more distance than the halves of
  the toggle have: one rule in `form_section.py` for the whole app (user, 2026-12-28).
- **Framed sections** — `form_section(title, icon)` (`form_section.py`) returns
  `(header, body)`: icon, title, the section's own actions top right, a thin line, fields in a
  `field_grid`. Related fields share a section. 8 px between fields and between sections.
- **One field look** — outlined and dense: `text_field`, `.props("outlined dense")` on selects
  and numbers, like the custom dropdowns.
- **Actions** — `boxed_button`, blue; the one filled button is the card's or page's Save.
- **Seldom-used fields** — `collapsed_section(title, icon, summary_fn)`: starts closed and
  shows in its header what the hidden fields hold. A click anywhere on the bar opens and closes it (user, 2026-12-28);
  the arrow is there for the keyboard.
- **No empty space** — no "nothing here yet" lines (the check panel says what is missing).
  Hide a container that has nothing to show: empty, it still takes the parent's gap. In
  Digitize the first card and the check panel start level.
- **Defined once** — `build_identification_fields` (add, edit, Mounting dialog) and
  `build_association_list` (Digitize, Records), `build_specimen_form` (Digitize, Records), `build_number_field`.

### A button at each card

The page of a record in Records is read; each of its cards has a button that opens its own part in a window
(`record_windows.py`; user, 2026-12-28). There is no edit page, except for a collecting event.

- **Edit** at the top: the record itself. **edit** at Identifications and Life & ecology, **change** at Collecting event.
- What stands in a window is the form of Digitize, never a copy of it. `_window` is the one shell: heading, what is
  missing in red beside Save, Cancel and Esc (ask only after a change), Enter = Save. One window = one transaction.
- **An empty card** says what can be added, with a boxed button in it ("Add identification", "Add biological association"),
  and has no "edit" in its heading.
- **change** chooses the event, it does not edit it. Before saving it says what the event was, who else has the new one and
  which field occurrences move along. "Edit event" and "Detach and copy" lead to the event's own form and back.
- A new part of a record gets its own button and window in the same way.

### Overview

`app/ui/overview_tab.py`, the page the app opens on. One card per subject:
"Collection" and "Taxonomic health checks", the latter with "last compared …" and the filled button at the top right.

- **Collection:** four figures over all collections, no colour of judgement; what is counted is in
  `app/services/collection_figures.py`. A share has a thin bar, "n of m", and "show n", which opens the specimens
  that are missing in Explore. For coordinates it is "show n events", in the Events view: they are entered once per
  event. Specimens without an event have their own link, and events without specimens (Explore cannot list them) are
  only counted. "Specimens" and "collecting events" carry their Darwin Core class for the "?" (`mark`).
- **A tile per check:** a number in the warning colour, or a green "OK"; under it the check and what the
  number counts. Not asked yet is a grey "–", never "OK". A click shows its list below, one at a time;
  the first tile with something open is shown at the start.
- **A list row** shows the names one under the other, labelled invalid / valid (synonym / accepted for
  plants), and has **one** button at the right. The decision is made in a window, never in the list.
  Identifications under an invalid name have two: "Add updated identification" (below) and "Keep old
  identification". Each has its text behind the "?" (`explain`).
- **The window** has the sections "TaxonWorks says", "Source of the synonymy" and "What happens" (every
  step in words, before it is done), a warning if something has to be checked first, and "Keep mine"
  beside the main button. No Enter: it is a real either/or question.
- **What was decided is not gone:** "… kept as you have it" / "… old identifications kept" is a closed line below
  the list, where the decision can be taken back. It does not count in the tile.
- **Orphaned records**, only if there are any: one `form_section` for each kind, its number in the warning colour at the top
  right and what it means behind the "?"; list rows as above, with "Open" or, for pictures and files, "Delete".
- **Version** (`app/ui/version_card.py`), the last card: the version, one line on whether there is a newer one,
  "Check now" at the top right, and the switch "Check once a day". A newer one has the only filled button,
  and beside it the warning to back up the data folder first (user, 2026-12-28), with "Open data folder" and "Repository".
- **Reminder:** when the app is opened and the last comparison is over 30 days old or there is none;
  "Later" is for the rest of the day (browser storage).

### Updated identification

`app/ui/new_identification.py` (#189): one identification for many specimens at once, at most 500. Opened
from the Overview (the valid name is filled in) and from Batch tools (the set).
Not from Explore: that page finds, it does not change (user, 2026-12-27).

- Sections Name, Identified by, Specimens (all ticked; untick to leave out), What happens. The last says every
  step for what is chosen right now and is hidden while there is no name or no specimen.
- Name required; identifiedBy and dateIdentified recommended, never filled in by themselves.
- Labels are queued only if the box is ticked, as one group.

### Taxon window

Owner: `app/ui/taxon_editor.py` (`open_taxon_window`), for "New taxon", the pencil of the
checklist and the manual add of Import & Assign.

- One form for new and existing names; the full name is shown on top while you type.
- **"Valid name" / "Synonym of …"** is a switch, not a field to leave empty. Plants say "accepted".
- The parent field offers only higher ranks (`build_taxon_search(ranks=…)`); the code is shown,
  never entered.
- A name in use says by what (`taxa.taxon_usage`), beside the disabled Delete.
- No "select a taxon" list: a name is edited where it is seen.
- Changes run every refresher (`refresh_all.build_refresh_all`, shared with Batch tools).

### Keyboard order in a section with an "Add" button

Enter in a dropdown moves to the next focusable element **in page order**. A section whose
header holds the "Add" button is built with `form_section(…, actions_last=True)`: the header
comes after the fields in the page and is only shown above them, so Enter/Tab lead to Add.

### Clearing finer place levels

Replacing or clearing a filled country, stateProvince or county empties the finer
administrative levels. Filling in an empty one does not, and the locality is never touched:
it is typed by hand (`_level_changed` in `collecting_event_form.py`).

### Help mode (`dwc_help.py`)

Works like the help of TaxonWorks: the "?" in the header (or Alt+Shift+/, also inside a
dialog) shades the page and leaves bright, each with a "?" bubble, everything it can explain.
Pointing at a bubble hides the others and shows its text. A click on the shaded page, Esc, the
"?" or the shortcut ends it; the bright fields stay usable. It runs in the browser on the
visible labels, so **a new or renamed one needs a line in the matching dict**:

| Explained | Dict | Text |
|---|---|---|
| Darwin Core field of a form | `LABELS` | official definition, up to four examples, link to `dwc.tdwg.org/list/` |
| panel standing for a class (Specimen → `MaterialEntity`, Identifications → `Identification`, Observation → `Occurrence`, Collecting Event → `Event`, Place → `dcterms:Location`, Biological Associations → `ResourceRelationship`, Name → `Taxon`) | `CLASSES` | the same, for the class |
| row of the read-only Records pages | `SHEET_LABELS` | the same |
| value shown without a label (name, date, collector …) | wrap it in `mark(term, html)` | the same |
| tab, sub-tab, Digitize mode | `TABS` | our own: what it is for |
| the Labels page: headings, buttons, the sheet | `labels_help.TEXTS`, set with `help_for` | our own: what cannot be seen by looking at it |
| any other button or panel | `explain(element, title, …)` | our own |

The Darwin Core texts are the standard's own (CC BY 4.0), stored in
`app/static/dwc_terms.json` and built by `scripts/build_dwc_terms.py`, so they work offline.
Open choice lists are cut out of the shade too; the "?" button is not while a dialog covers
it (the click would close the dialog). What is not Darwin Core (admin. region, Collection) gets no bubble. Bubbles sit on a corner or
beside a row, never on the text.

### Specimen map

Owner: `app/ui/specimen_map.py` (`build_specimen_map`), modelled on the TaxonPages map. Used by
Explore → Map (between Events and Dashboard) and by the Records sheets, in the panel of the place
or event; also for the area of a permit, where
`start_drawing` lets the user click a polygon on it (docs/permits.md → Area).

- **One dot per specimen.** 12 px; dots closer than 14 px form a numbered 22 px circle
  (wider from 100 on; small, so that the place names stay readable); a click zooms in, and
  specimens on exactly the same point fan out. Specimens without coordinates are counted beside it.
- **Blue with a white ring**, not TaxonPages' red: blue means clickable here, as in the picker.
- **A clicked dot shows its uncertainty circle**; a sheet always shows it.
- The popup is the shared specimen row (`record_summary`) plus "Open record", fetched on click.
- Dark mode recolours the street map only, never the satellite image.
- On a sheet the mouse wheel scrolls the page until the map is clicked. The line above the
  map has the coordinates and the picker's Country / Region / Site buttons
  (`map_picker.ZOOM_BUTTONS`), centred on the point; they act on the map, so not in the heading.
- **A map of one place opens at Country** (`DEFAULT_ZOOM`), sheet and picker alike; Explore opens
  on all its dots.
- **No automatic zoom goes into the uncertainty circle** (`tpZoomTo`, both maps): Site stops
  where the whole circle still fits, and so does a click on a numbered circle, which then fans out. Only the user's own zooming goes closer.
- **The pressed zoom button stays filled** (`aria-pressed`) until the map is zoomed another way.
- Explore's **Large map** opens the same map, at the same place, in a dialog that only Esc, its
  X or "Open record" closes.
- Explore's **Select an area** (`area_field.DRAWING` is the hint while drawing, as for permits) stands above the map
  beside "Large map", and in the head of the large one, which closes when the area is drawn.
- Never set `position` on a marker's class: Leaflet needs its own, or the markers move.

`area=` draws a permit's area below the dots, and a fifth value per point colours the dot
(`check`, `added`, `excluded`). A numbered circle has the colour all its dots share; a mixed one is blue.

### Error messages

Messages are shown at the bottom, one taskbar height above the edge like the "unsaved changes"
banner (a window can reach behind the taskbar), and fade; pointing at one holds it. A red one (`type="negative"`)
is also written to the log, without access tokens (`error_notice.py`, installed once in `main.py`).
Call `ui.notify` as usual.

### Enter and Esc in dialogs

Owner: `app/ui/dialog_keys.py`. **Esc closes** every dialog and the map. **Enter presses the
main button**, which each dialog marks with `.classes(dialog_keys.ENTER)`: Save, Apply, Add,
or Close where there is nothing to save. Do not mark a red or orange button (delete, merge,
"Save anyway") or a real either/or question: a stray Enter must not answer those. Never add
a `keydown.enter` handler to a field in a dialog; it would run the action twice. A `persistent`
dialog also marks its Cancel button with `dialog_keys.ESC`. Since Enter saves, an "add" row in
a dialog must start empty: a prefilled one would be saved by just closing. Text typed into a
pick-from-list field but not picked holds Enter back, with a message; Esc closes an open list first.

### Merge dialogs (Persons and the generic vocabulary cards)

**Any merge list can get long**, so the "entry to keep" picker is one shared builder,
`merge_target_list.build_merge_target_list` (`app/ui/merge_target_list.py`; also serves
annotation terms and biological relationships) (search box, scrolls inside the dialog, at
most 100 rows rendered) — used by the Persons dialog and every vocabulary card. The Taxonomy
"Merge names" dialog picks both sides with the taxon search widget and needs no list.

Both sides are named with one `{id: label}` map — `_person_label` (name · abbreviation ·
ORCID) for persons, `vocab.merge_label` — the code, or **"(no code)"** in a coded
vocab — in the header *and* the target list, from one `{id: label}` map; the "Kept" side
once showed the bare name, so folding `Austria` into `Austria (AT)` read "Austria → Austria".
The entry to keep is **pre-selected in one case only**: the absorbed row has no code and
exactly one other row has its name *and* a code (`Austria (no code)` → `Austria (AT)`).
Never the reverse, never between two coded rows (Limburg BE-VLI / NL-LI are different
places), never for persons. Otherwise nothing is selected and Merge stays disabled. A
selected entry beyond the 100-row cap is moved to the top so it is always visible.

### The ISO-code pill (`.pf-code`)

A code-bearing vocabulary (`Vocabulary(code_attr=…)`: `country`, `state_province`) renders its
ISO code as a muted monospace chip after the name — in the dropdown rows, in the selected
display, and **inside the `✚ add` badge** (a geocoded name can be new to the vocab and already
carry a code, so `✚ add Greece  GR` must not hide the `GR` it is about to create).

`.pf-code` lives in `vocab_field.py`, **not** in person_field's shared `_CSS`: a person has no
ISO code, and only this widget renders one. Shared means shared; widget-specific stays local.

The dropdown lists `vocab.entries()` (one item per DB row), never `options()` — the latter is a
`{name: name}` dict, and `Limburg` (BE-VLI) / `Limburg` (NL-LI) would collapse to one entry.

---

## Annotation chips (`annotation_chips.py`)

Annotations show as chips on the condensed record sheets; the footer button that edits them
is the `sell` icon (`annotation_panel.py`, same bound / staged structure as the media button).

- **Colour:** the chip background is the term's `css_color`; text is black or white by the
  background's luminance.
- **No colour:** a neutral chip.
- **Unlinked terms** carry a small "local" badge; a term linked to TaxonWorks does not.

---

## Records — the specimen and event sheets

`app/ui/record_sheet.py`, reworked 2026-12-27 (design approved by the user in a mockup).

- **Three columns over the full width**, two below 1350 px, one below 860 px. Specimen: media and
  identifications · the event with its map, life & ecology · in the collection, tags, permits and
  loans. Event: the place · specimens · media and nearby events.
- **Plain panels**: thin grey border, small grey heading, no icon. The form sections' coloured edge
  is for forms; on a page to read it was "too pushy".
- **Every stored field is shown, and nothing that is empty.** `tests/test_record_sheet.py` fills
  every column and looks for it on the page, so a column added later is asked for by itself.
- **Each fact stands with its owner.** Links, media, tags and remarks can belong to the specimen, its
  event or a host. A link of the specimen is under "This specimen", one of the plant under the
  plant, and each picture says what it shows. Never list them together without the owner.
- **Adding without "Edit":** media, links and tags have named buttons at the top (for the
  specimen or event) and small ones beside each host. They are the shared windows in their bound
  mode and save at once.
- **Labels** (`printed_labels_view.py`) stand in "In the collection", on an event in a panel of
  their own: the label as it prints, larger (`labels.single_label_html`, the print's own markup and styles; the
  mouse on it enlarges it), "printed <date>" / "in the print queue" / "no print recorded",
  and in orange what the record says today if the label no longer matches ("Now …", "Changed
  since: date"). *Print again* queues one label exactly as printed, edits by hand included;
  *Print updated* takes today's data; an event asks how many, starting with last time's number.
  They follow the queue without a reload.

## TaxonWorks tab — the page (#184)

Reworked 2026-12-26. One page instead of three steps: a line of choices, the graph, and below it
the specimens of the box chosen in the graph (`app/ui/tw_sync_tab.py`). The eye should find what
matters at once, so:

- **Everything comes from one Check.** Before the first one "Check now" is in the graph, as its next box, and
  at the top right; then "Check again" stays there, filled like every main button. It never starts by itself,
  except on coming back to a page that was checked already. After a Check the first box that has
  something is open: Leaked, Not uploaded, Diverged, …
- **Line of choices:** collection, taxon ("All taxa" or its name with an ✕), and the state as a dot
  with a few words: green "Checked 10:42", orange "Changed since the check", red "Not checked".
- **Explanations are behind the "?"** (`dwc_help.explain`): why one collection, what the taxon
  restricts, what to do before uploading, what cannot be exported. Their wording is the user's;
  do not edit it. On the page there is only what is the case and what to do.
- **A warning is one sentence, what it is about, and the button that helps** (`tw_export_view.warn`).
  A problem many specimens share is said once.

### The graph (`app/ui/tw_flow.py`)

```
specimens ─┬─ Not eligible ── Leaked
           └─ Eligible ─┬─ Not uploaded
                        └─ Uploaded ─┬─ Synced
                                     ├─ Diverged
                                     └─ Not fully checked
```

- **Box size never encodes the count**: to scale, a single leaked specimen would be a sliver.
- A box with nothing in it is left out; before a Check the later ones are unknown, not 0.
- A result is filled: blue not uploaded, orange diverged / not fully checked, red leaked, green synced.
  The steps before it (not eligible, eligible, uploaded) are only tinted, so the result stands out.
  A line has the colour of the box it leads to; the chosen box has a black (dark: white) border.
- Children are centred on their parent; "Not eligible" stands above all that hangs on "Eligible"
  (`tests/test_tw_flow.py` draws every combination: no two boxes touch).
- A click or Enter opens a box's list below; each list has **Show in Explore**. "Uploaded" only groups.

### Not uploaded: the export

`tw_export_preview` decides, `tw_export_view.problems` words it. Three situations:

1. **Something is in the way:** "3 things to fix before the export", Export grey, one line each with
   its button: Create there, Edit here, Edit terms, Check again … What is ready is a closed line.
2. **Nothing is:** "28 specimens ready", **Export**, and the specimens (25, then "n more").
3. **Exported:** "File with 28 specimens saved at 10:45", the file name (shows it in the file manager)
   and **Upload in TaxonWorks**. They stay "Not uploaded" until a Check finds them there.

An earlier file with the same specimens that is not uploaded yet is in the way too; "Export anyway"
asks first. After any change of data or scope the plan is dropped and only a new Check brings Export
back. OTU ids of another server are a warning that does not block. "About this file" (closed) holds
removed collector names, notes on names and the annotation columns.

## TaxonWorks tab — the compare report

For the boxes Leaked, Diverged, Not fully checked and Synced: which specimens differ (`app/ui/tw_divergence_view.py`,
drawing a `tw_divergence.DivergenceReport`). Reworked 2026-12-26: what needs doing is open and
comes first, what is fine is one line. Top to bottom:

1. **One red line per sub-check that could not run** ("Associations could not be checked: … — run
   Check again."), never repeated per specimen.
2. **The heading of the chosen state** (`headline`), each with **Show in Explore**: "2
   specimens should not be on TaxonWorks" (confidential ones named and first), "1 specimen differs",
   "3 specimens not fully checked. Run Check again."
3. **A specimen is listed once**, with everything about it: number and name, then one line per
   difference (what it is about · here · TaxonWorks). Either side can be the wrong one, so there are
   two buttons: **Edit here** (Records) and **TaxonWorks**; **Prepare files** when media are missing
   there. A duplicate has a link per TaxonWorks record instead.
4. **What is fine:** "12 specimens match", and the checks that found nothing in one line
   (`clean_checks`). A check that failed is never in it.
5. **"3 specimens match, with a note"**, closed: matches with something worth knowing, e.g. a life stage that
   TaxonWorks shows as sex. Then the report's muted notes.

When no specimen in scope is on TaxonWorks, it says "No specimens in scope are on TaxonWorks yet —
nothing was compared.": an empty compare must not read as "no differences" (#166).

The report has no Names block: names block the export, not the compare, so they live in the
Export step (below). Not yet uploaded, orphans, moved specimens and namespace mismatches are
not rendered (the last three wait for #178).

