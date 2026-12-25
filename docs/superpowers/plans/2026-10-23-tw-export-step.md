# TaxonWorks Export step — one Check, a preview, export on top · Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Step 2 of the TaxonWorks tab stops running its own check: opening it runs step 1's
Check, which also builds the export plan; the step shows a preview of what goes into the file,
with the Export action pinned top right, and writes the `.tsv` into `data/taxonworks_exports/`.

**Architecture:** Two new pure/IO services (`tw_export_preview.py` decides headings and whether
Export is allowed; `file_manager.py` reveals a file), a file writer in `dwc_export.py`, a shared
"full Explore row" loader/renderer used by Explore and both TaxonWorks steps, then the UI:
`_on_check_repo` additionally builds the export plan, and the Export step panel is rebuilt to
read it.

**Tech Stack:** Python, SQLAlchemy, NiceGUI, pytest (conda env `collection`).

**Spec:** `docs/superpowers/specs/2026-10-23-tw-export-step-design.md` — read it in full; the
decisions are numbered there and referenced here as "spec D1…D10".

## Global Constraints

- Logic in `app/services/`, UI thin (CLAUDE.md §6). `export_decision` stays the single owner
  of eligibility, `tw_sync.check_names` the name pre-flight, `tw_divergence` the compare state.
- No second index fetch, no second name check. The one extra TaxonWorks request is
  `annotation_export.check_terms`.
- When nothing blocks, the written file is **byte-for-byte** `ExportResult.tsv` encoded UTF-8
  (no newline translation — write bytes, never text mode).
- Wording: **"Export spreadsheet (.tsv)"**, never "download"; `ui.download` is no longer used
  for the export.
- Never call a name "missing" unless `NameCheck.status == "missing"` (§5c).
- Colours: only Quasar `primary` / `positive` / `warning` / `negative` / `grey` and the app
  tokens (`--tp-secondary`, `--tp-base-soft`, `--tp-base-border`); red text is
  `text-red-600 dark:text-red-400` (`tw_divergence_view._RED_TEXT`). Light and dark mode.
- Linux-only dev: Windows/macOS branches of the file-manager reveal are untested — say so in
  the code.
- Every task ends with the full suite green: `conda run -n collection pytest -q` (baseline
  1421 passed). Commit per task on `feature/tw-compare-gui`; never break the running tree
  (land a module before wiring its import into the tab).
- No action on the live DB; no server left on port 8080.

## Review Focus

1. **Catalog numbers repeat across collections** — a preview row must be the working
   collection's specimen, never another collection's specimen with the same number. Pinned in
   Task 3 (`specimen_rows_by_id` keys by `co_id`).
2. **Two exports in the same minute** — the second must not overwrite the first; it gets
   `_2`, `_3`… Pinned in Task 2.
3. **Term check fails but the Check completes** — Export disabled with "annotation terms
   could not be checked … re-run the Check", never enabled. Pinned in Task 1.
4. **Nothing new to export** (every eligible specimen already on TaxonWorks, or none
   eligible) — Export disabled with "Nothing new to export", not an empty file. Pinned in
   Task 1.
5. **Opening the Export tab while a Check is already running** (started in step 1, or the tab
   left and re-entered) — no second Check starts, no "already running" error toast; the
   Export step shows progress and renders when that Check finishes. Pinned in Task 5
   (UI check list), logic via `state["checking_repo"]`.

---

### Task 1: Export preview — the pure decision

**Files:**
- Create: `app/services/tw_export_preview.py`
- Modify: `app/services/tw_sync.py` (add `eligible_taxon_ids`)
- Test: `tests/test_tw_export_preview.py`, `tests/test_tw_sync_eligible_taxa.py`

**Interfaces:**
- Produces:
  - `tw_sync.eligible_taxon_ids(cos: Iterable[CollectionObject]) -> dict[str, int]` —
    catalog number → current-determination taxon id, for specimens `export_decision` says are
    eligible (same filter as `taxa_to_export`, which it should share code with).
  - `tw_export_preview.NAME_REASON: dict[str, str]` =
    `{"missing": "missing on TaxonWorks", "ambiguous": "several matches on TaxonWorks",
    "rank_mismatch": "rank differs on TaxonWorks", "error": "lookup failed — re-run the Check"}`
  - `@dataclass(frozen=True) class ExportPreview` with fields
    `ready: tuple[str, ...]` (catalog numbers, file order),
    `name_blocked: tuple[tuple[str, str], ...]` (catalog number, reason text),
    `rejected: tuple[tuple[str, tuple[str, ...]], ...]` (catalog number, `RowProblem.message`s
    verbatim, prefixed `"<column>: "`),
    `blocking_names: tuple[NameCheck, ...]`,
    `term_problems: tuple[tuple[str, str], ...]` (term name, reason),
    `terms_error: str | None`, `already_on_tw: int`, `withheld: int`,
    `can_export: bool`, `block_reasons: tuple[str, ...]`.
  - `build_export_preview(result: ExportResult, *, taxon_of: Mapping[str, int],
    name_checks: Sequence[NameCheck], term_checks: Sequence[TermCheck] | None,
    terms_error: str | None, already_on_tw: int) -> ExportPreview`

Rules the function encodes (spec D6, D7, "How the one Check feeds"):
- Eligible-not-on-TW = `result.written` ∪ catalog numbers in `result.refused`.
- `blocking_names` = checks with `blocks_export` whose `taxon_id` is in `taxon_of.values()`
  (the subset for the export's specimens; a check for any other taxon is ignored).
- A specimen is name-blocked when its `taxon_of` taxon has a blocking check; a refused
  specimen with a blocking name is in both `name_blocked` and `rejected`.
- `ready` = `result.written` minus name-blocked.
- `block_reasons`, in this order, each only when it applies:
  `"1 name blocks the export"` / `"{n} names block the export"` (n = len(blocking_names));
  `"1 value TaxonWorks would reject blocks the export"` / `"{n} values TaxonWorks would reject
  block the export"` (n = len(result.refused));
  `"{n} annotation term(s) block the export"` (n = len(result.annotation_blocked) + failed
  term checks); `"Annotation terms could not be checked: {terms_error} — re-run the Check"`;
  `"Nothing new to export"` when nothing else blocks and `ready` is empty.
- `can_export` = `not block_reasons`.

- [ ] **Step 1: Write the failing tests** (pure; build `ExportResult`, `NameCheck`,
  `TermCheck` by hand like `tests/test_tw_divergence.py` does)

```python
def test_clean_export_is_ready_and_enabled():
    p = build_export_preview(_result(written=("A1", "A2")), taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "match"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=3)
    assert p.ready == ("A1", "A2") and p.can_export and p.block_reasons == ()
    assert p.already_on_tw == 3

def test_name_block_lists_real_reason_and_blocks_all():
    p = build_export_preview(_result(written=("A1", "A2")), taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "ambiguous"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A1", "several matches on TaxonWorks"),)
    assert p.ready == ("A2",) and not p.can_export
    assert p.block_reasons == ("1 name blocks the export",)

def test_error_status_is_never_called_missing():
    p = build_export_preview(_result(written=("A1",)), taxon_of={"A1": 1},
                             name_checks=[_nc(1, "error")], term_checks=[],
                             terms_error=None, already_on_tw=0)
    assert p.name_blocked == (("A1", "lookup failed — re-run the Check"),)

def test_rejected_value_blocks_whole_export():
    r = _result(written=("A2",), refused=(RowProblem("A1", "eventDate", "bad date"),))
    p = build_export_preview(r, taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "match"), _nc(2, "match")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.rejected == (("A1", ("eventDate: bad date",)),)
    assert p.ready == ("A2",) and not p.can_export
    assert p.block_reasons == ("1 value TaxonWorks would reject blocks the export",)

def test_specimen_with_both_problems_is_under_both():
    r = _result(written=(), refused=(RowProblem("A1", "eventDate", "bad date"),))
    p = build_export_preview(r, taxon_of={"A1": 1}, name_checks=[_nc(1, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert [c for c, _ in p.name_blocked] == ["A1"] and [c for c, _ in p.rejected] == ["A1"]

def test_name_of_other_taxon_is_ignored():
    p = build_export_preview(_result(written=("A1",)), taxon_of={"A1": 1},
                             name_checks=[_nc(1, "match"), _nc(9, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.blocking_names == () and p.can_export

def test_terms_not_checked_blocks():                       # Review Focus 3
    p = build_export_preview(_result(written=("A1",), annotation_columns=(object(),)),
                             taxon_of={"A1": 1}, name_checks=[_nc(1, "match")],
                             term_checks=None, terms_error="timeout", already_on_tw=0)
    assert not p.can_export
    assert p.block_reasons == (
        "Annotation terms could not be checked: timeout — re-run the Check",)

def test_failed_term_check_blocks():
    p = build_export_preview(_result(written=("A1",)), taxon_of={"A1": 1},
                             name_checks=[_nc(1, "match")],
                             term_checks=[TermCheck("TW:Tag:x", "x", False, "renamed")],
                             terms_error=None, already_on_tw=0)
    assert p.term_problems == (("x", "renamed"),) and not p.can_export

def test_nothing_new_to_export():                          # Review Focus 4
    p = build_export_preview(_result(written=()), taxon_of={}, name_checks=[],
                             term_checks=[], terms_error=None, already_on_tw=5)
    assert p.block_reasons == ("Nothing new to export",) and not p.can_export

def test_plural_wording():
    p = build_export_preview(_result(written=("A1", "A2")), taxon_of={"A1": 1, "A2": 2},
                             name_checks=[_nc(1, "missing"), _nc(2, "missing")],
                             term_checks=[], terms_error=None, already_on_tw=0)
    assert p.block_reasons == ("2 names block the export",)
```

  Plus a DB test for `eligible_taxon_ids` using the `session` fixture: one eligible specimen
  maps to its current taxon id, one confidential specimen is absent.

- [ ] **Step 2: Run them to see them fail** — `conda run -n collection pytest
  tests/test_tw_export_preview.py -q` → ImportError.
- [ ] **Step 3: Implement** `eligible_taxon_ids` (refactor `taxa_to_export` to share the
  eligibility walk) and `build_export_preview`.
- [ ] **Step 4: Run** the two test files, then the full suite → all pass.
- [ ] **Step 5: Commit** — `TaxonWorks export: pure export preview (headings, block reasons)`.

---

### Task 2: Writing the file and revealing it

**Files:**
- Modify: `app/config.py` (add `taxonworks_export_dir()` beside `printed_pdf_dir()`)
- Modify: `app/services/dwc_export.py` (add `write_export_file`)
- Create: `app/services/file_manager.py`
- Test: `tests/test_tw_export_file.py`

**Interfaces:**
- Produces:
  - `config.taxonworks_export_dir() -> Path` — `_DATA_DIR / "taxonworks_exports"`, created if
    missing, not configurable (spec D10).
  - `dwc_export.write_export_file(tsv: str, *, folder: Path, now: datetime) -> Path` — writes
    `taxonworks_export_YYYYMMDD_HHMM.tsv`; if taken, `…_HHMM_2.tsv`, `_3`, …; opens with
    exclusive-create (`"xb"`) so an existing file is never overwritten; writes
    `tsv.encode("utf-8")`. Raises `ValueError` on an empty `tsv` (never write an empty file).
  - `file_manager.reveal(path: Path) -> None` — best-effort, never raises:
    Windows `["explorer", f"/select,{path}"]`; macOS `["open", "-R", str(path)]`; Linux
    `dbus-send --session --print-reply --dest=org.freedesktop.FileManager1
    /org/freedesktop/FileManager1 org.freedesktop.FileManager1.ShowItems
    array:string:<path.as_uri()> string:` run with a 5 s timeout, and on any failure
    (missing binary, non-zero exit, timeout) `xdg-open <path.parent>`. Blocking — the UI calls
    it via `asyncio.to_thread`. Comment: Windows/macOS untested (Linux-only dev).

- [ ] **Step 1: Write the failing tests** (`tmp_path`; monkeypatch `sys.platform` and
  `subprocess.run`/`Popen` inside `file_manager`)

```python
def test_writes_exact_bytes(tmp_path):
    tsv = "catalogNumber\tx\nA1\ty\n"
    p = write_export_file(tsv, folder=tmp_path, now=datetime(2026, 10, 23, 9, 5))
    assert p.name == "taxonworks_export_20261023_0905.tsv"
    assert p.read_bytes() == tsv.encode("utf-8")

def test_same_minute_gets_suffix_never_overwrites(tmp_path):   # Review Focus 2
    now = datetime(2026, 10, 23, 9, 5)
    a = write_export_file("a\n", folder=tmp_path, now=now)
    b = write_export_file("b\n", folder=tmp_path, now=now)
    assert b.name == "taxonworks_export_20261023_0905_2.tsv"
    assert a.read_text() == "a\n"

def test_refuses_empty(tmp_path):
    with pytest.raises(ValueError):
        write_export_file("", folder=tmp_path, now=datetime(2026, 1, 1))

def test_export_dir_is_fixed_and_created(monkeypatch, tmp_path): ...  # _DATA_DIR patched

def test_reveal_linux_uses_dbus_show_items(...)   # argv contains ShowItems + file:// URI
def test_reveal_linux_falls_back_to_xdg_open(...)  # dbus raises FileNotFoundError → xdg-open parent
def test_reveal_windows_and_mac_argv(...)
def test_reveal_never_raises(...)                  # every subprocess call raises → returns None
```

- [ ] **Step 2: Run** → fail. **Step 3: Implement.** **Step 4: Run** file + full suite → pass.
- [ ] **Step 5: Commit** — `TaxonWorks export: write into data/taxonworks_exports, reveal in file manager`.

---

### Task 3: One full specimen row (Explore's), shared

**Files:**
- Modify: `app/services/explore.py` (add `specimen_rows_by_id`)
- Modify: `app/ui/record_summary.py` (add `explore_row_html`)
- Modify: `app/ui/explore.py` (`_render_specimens` uses `explore_row_html`)
- Modify: `app/ui/tw_divergence_view.py` (`_load_summaries` → `specimen_rows_by_id`,
  `_render_row` → `explore_row_html`)
- Test: `tests/test_explore.py`, `tests/test_tw_divergence_view.py`

**Interfaces:**
- Produces:
  - `explore.specimen_rows_by_id(session, co_ids: Collection[int]) -> dict[int, SpecimenRow]`
    — one batched `query_specimens` call with a `catalog_numbers` facet built from the ids'
    catalog numbers, result filtered to `co_ids` (so a same-numbered specimen of another
    collection never appears — Review Focus 1). Ids whose catalog number is NULL are absent.
  - `record_summary.explore_row_html(r: SpecimenRow) -> str` — exactly the
    `rs.specimen_html(...)` kwargs Explore's `_render_specimens` passes today (place,
    event_date, recorded_by included).

- [ ] **Step 1: Failing tests:**
  `test_specimen_rows_by_id_ignores_same_number_in_other_collection` (two repositories, same
  catalog number, ask for one id → one row, that id);
  `test_explore_row_html_matches_explore` (a `SpecimenRow` → html contains catalog, place,
  collector). Adjust any `test_tw_divergence_view` test that relies on `_co_summary` kwargs.
- [ ] **Step 2: Run** → fail. **Step 3: Implement**; Explore's flat list renders identically
  (same kwargs, now through the helper). **Step 4:** full suite → pass.
- [ ] **Step 5: Commit** — `Shared full specimen row: Explore and the TaxonWorks compare report`.

---

### Task 4: Step 1's Check builds the export plan; Names leave step 1

**Files:**
- Modify: `app/ui/tw_sync_tab.py` — `_on_check_repo`, `_render_compare_results`,
  `_reconcile_for`, `_apply_manual_otu`

**Interfaces:**
- Consumes: `tw_sync.eligible_taxon_ids`, `tw_export_preview.build_export_preview` (Task 1).
- Produces: `state["compare"][repo_id]["export"]` = `{"result": ExportResult, "taxon_of":
  dict[str, int], "term_checks": list[TermCheck] | None, "terms_error": str | None,
  "already_on_tw": int, "local_ids": dict[str, int], "preview": ExportPreview,
  "exported": None}` (`local_ids` = catalog number → co id of the scoped specimens, already
  computed in `_on_check_repo`). A new Check replaces the
  whole entry, so `exported` resets (spec D3 "Export again? Re-run the Check first").
  New hook `on_check_done: list[Callable[[int], None]]` (closure list in `build_tw_sync_tab`)
  called with `repo_id` after a successful or failed Check, so Task 5 can re-render step 2.

Steps:
- [ ] **Step 1:** In `_on_check_repo`, after the name check and before media: in a new
  session, `cos_new = [co for co in _scoped_cos(s, scope_id, repo_id=repo_id) if not
  index.has(co.catalog_number)]` (same rule as today's Export step; keep its
  `/identifiers`-not-`dwc_occurrences` comment), `dwc_export.export_occurrences(s, cos_new)`,
  `tw_sync.eligible_taxon_ids(cos_new)`, `already_on_tw = total - len(cos_new)`. Then the
  term check exactly as `_check_collection` gates it today, in its own `try/except
  tw_svc.TaxonWorksUnreachable` → `terms_error = str(exc)`, `term_checks = None` (spec: the
  Check still completes). Status line: `"Checking {collection} — checking annotation terms…"`.
  Build the preview and store it.
- [ ] **Step 2:** Remove the Names block from `_render_compare_results` (spec D5); step 1 now
  ends after `render_divergence_report`. `_reconcile_for` / `_apply_manual_otu` keep their
  logic but call the step-2 re-render hook instead of `_render_compare_results` (they move to
  step 2 in Task 5; until then, keep the old call so the tree runs).
- [ ] **Step 3:** Call every `on_check_done` callback in a `finally`-equivalent path (after
  success and after the "Check failed." return).
- [ ] **Step 4:** Full suite → pass; `python -c "import app.ui.tw_sync_tab"` → no error.
- [ ] **Step 5: Commit** — `TaxonWorks Check: also builds the export plan and term check`.

---

### Task 5: The Export step, rebuilt

**Files:**
- Create: `app/ui/tw_export_view.py` (renders the step from an `ExportPreview`; keeps
  `tw_sync_tab.py` from growing further — same split as `tw_divergence_view.py`)
- Modify: `app/ui/tw_sync_tab.py` — replace the whole `with ui.tab_panel("export")` body;
  delete `_check_collection`, `_sync_download_enabled`, `_download`, `_render_results`,
  `state["result"/"checks"/"term_checks"]` and their resets in `_on_wc_change`; move the
  Names block (`_render_blocking_names` with `show_ok=False`, OTU-provenance warning,
  Reconcile button, `_render_unvouched`) into step 2; update the module docstring (no
  `ui.download`; one Check).
- Modify docs: `docs/design.md` (Export step layout), `docs/taxonworks.md` §5c (one Check
  feeds the export; names live in step 2; whole export blocked by a rejected value; file in
  `data/taxonworks_exports/`), `docs/app_structure.md` (new modules `tw_export_preview`,
  `file_manager`, `tw_export_view`).
- Test: `tests/test_tw_export_view.py` (pure helpers only, as `test_tw_divergence_view.py`)

**Interfaces:**
- Consumes: Tasks 1–4. `render_export_preview(preview, *, rows: dict[str, SpecimenRow])`
  draws headings; the header/action column stays in the tab (it needs the tab's handlers).
- Pure helpers in `tw_export_view`, tested: `heading_slots(preview) -> tuple[tuple[str, int],
  ...]` giving `("ready", n)`, `("names", n)`, `("rejected", n)` always in that order (spec D6
  variety B), and `exported_line(at: datetime, n: int, filename: str) -> str` =
  `"✓ Exported HH:MM · {n} specimens · {filename}"`.

Behaviour (spec D1–D10; build exactly, styling within the tokens is the builder's):
- **Tab open:** `step_tabs.on_value_change` → value `"export"`: no working collection → the
  header's warning, nothing runs; a Check already running (`state["checking_repo"]`) → show
  "Checking…" and wait for `on_check_done` (Review Focus 5); otherwise start
  `_on_check_repo({"repo_id": state["repo_id"], "collection": state["repo_code"]},
  export_status.set_text)`. Never render a preview from an earlier visit: on tab open, clear
  the preview area first.
- **Header, two columns, neither wraps under the other** (`flex-nowrap`, left `flex-1
  min-w-0`): left = section label "Export to TaxonWorks"; chips (collection; scope label or
  "Whole collection") in `--tp-secondary` + a small "change in step 1" link
  (`step_tabs.set_value("collections")`); "Checked HH:MM · Re-run Check" (link reruns the same
  call); the four "Before uploading in TaxonWorks" notes, `text-xs` muted, item 2 filled from
  `result.preparations_used`. Right, top/right-aligned: before export — "Export spreadsheet
  (.tsv)" (`no-caps color=secondary`, icon `save`) enabled iff `preview.can_export`, each
  `block_reasons` line in red under it, the term hint "Fix them in Controlled Vocabularies →
  Tags & data attributes (Verify), then run Check again." when terms block, then "Open
  TaxonWorks → DwC-A Import". After export — button "Next: upload in TaxonWorks" (opens
  `f"{tw_svc.web_base()}/tasks/dwca_import/index"` in a new tab), `exported_line(...)` with the
  file name as a link that calls `file_manager.reveal` via `asyncio.to_thread` (tooltip: full
  path), then "Export again? Re-run the Check first."
- **Export click:** re-check `preview.can_export` and `exported is None`; `write_export_file(
  result.tsv, folder=config.taxonworks_export_dir(), now=datetime.now())` in
  `asyncio.to_thread`; `OSError` → negative notify, nothing marked exported; success → store
  `exported = (path, time, result.row_count)` and re-render the action column.
- **Under the header:** summary badges via `_status_badge` — `{n} ready to export` (primary),
  `{n} already on TaxonWorks` (grey), `{n} withheld` (grey), `{n} names block the export`
  (negative, only if > 0), `{n} values TaxonWorks would reject` (negative, only if > 0); the
  redacted-collector note (kept as today); the Names block only when something is wrong
  (neutral heading "Names blocking export", each line `"{name} ({rank}) — {NAME_REASON}"`,
  candidates and the "Open TaxonWorks → New taxon name" link for `missing` as today); then the
  three headings with full rows (`specimen_rows_by_id` over the ids from the Task 4 entry's `local_ids`), Ready unbarred, the two red ones
  with the 3 px negative bar and their reason / `rejected` messages under each row; an empty
  heading = green `check_circle` + muted "none".
- Withheld and already-on-TaxonWorks specimens are counts only. Step 3 is untouched.

- [ ] **Step 1:** Failing tests for `heading_slots` and `exported_line`.
- [ ] **Step 2:** Run → fail. **Step 3:** Implement view + tab wiring + docs.
- [ ] **Step 4:** Full suite → pass; import check of `app.ui.main`.
- [ ] **Step 5: UI check — ask the user first** (live-DB rule): either they test themselves
  after restarting, or they approve a Playwright run on a DB copy on a spare port. Check list:
  tab open runs the Check; blocked state shows reasons and a disabled button; clean state
  exports into `data/taxonworks_exports/`, the link reveals the file, the button turns into
  "Next: upload in TaxonWorks"; re-entering the tab re-checks; entering during a running Check
  waits (RF5); light + dark.
- [ ] **Step 6: Commit** — `TaxonWorks Export step: one Check, preview, export top right`.

---

## UI test checklist (built 2026-10-23, not yet driven in a browser)

Restart the app first. Items 9 and 13–23 were added by the review fixes.

1. TaxonWorks tab → step 2 "Export": status shows "Checking JJPC…" progress, then "Checked HH:MM · Re-run Check"; header shows collection chip + scope chip ("Whole collection" if none); action column top right, not wrapped below.
2. "change in step 1" → switches to step 1.
3. Blocked state (collection with a name missing on TW or a refused value): button disabled, hover the button area → tooltip with reasons; red reason lines under it; red badge "n names block the export"; Names block with "Name (rank) — missing on TaxonWorks" and the New taxon name link; heading "Name blocks export (n)" with red bar rows.
4. Clean state: "Export spreadsheet (.tsv)" enabled → click → toast "Saved …"; file appears in `data/taxonworks_exports/`; button becomes "Next: upload in TaxonWorks" (opens DwC-A Import in a new browser tab); click the file name → file manager opens with the file selected; hover → full path.
5. Export twice in the same minute: click Re-run Check, export again → second file gets `_2`.
6. Leave to step 1 and back to step 2 → preview cleared and Check re-runs (exported state gone).
7. Start a Check in step 1 (flow-diagram Check), switch to step 2 while running → "Checking…", no "already running" toast, preview appears when it ends.
8. Disconnect network / wrong token → Re-run Check → "Check failed —" + Re-run Check, button disabled.
9. On step 2 with an enabled button, save a specimen in Records, return → step 2 says "Records or settings changed since the Check —", button disabled.
10. Change working collection or taxon scope in step 1 → step 2 cleared.
11. Step 1 report no longer shows a Names block; Reconcile (if TW provenance untrusted) appears in step 2 and re-renders step 2 after running.
12. Toggle dark mode: red lines, chips, amber warning readable.
    working collection). When the Check ends, step 2 shows "Data changed during the Check —
    Re-run Check" and the Export button is disabled (never enabled under the new scope's chips).
14. Same, but during the Check save a specimen in Records (another browser tab of the app or quick
    switch): result is the same "Data changed during the Check" state.
15. With step 2 selected, switch to Explore (or any main tab) and back to TaxonWorks: step 2 clears
    and the Check runs again. With step 1 selected, switching back runs nothing.
16. Start a Check, switch main tabs away and back to TaxonWorks with step 2 selected while it is
    still running: "Checking…", no "already running" toast, preview renders when it ends.
17. Export a collection with exactly 1 ready specimen: line reads "· 1 specimen ·"; a single
    blocking name/value reads "1 name blocks the export" / "1 value TaxonWorks would reject".

18. Export a clean collection (file written). Leave step 2 and return (or Re-run Check): Export is
    disabled with "n specimens already exported in taxonworks_export_….tsv (date time) and not yet
    on TaxonWorks — upload that file"; a small "Export again anyway" appears.
19. Click "Export again anyway" → dialog lists the file(s); Cancel closes it with nothing written;
    "Export anyway" writes a new file (`_2` if same minute) and shows "Next: upload in TaxonWorks".
20. Upload the file in TaxonWorks, then Re-run Check: those specimens count as "already on
    TaxonWorks" and no earlier-file block remains.
21. Put a broken file named like `taxonworks_export_20260101_0000.tsv` (e.g. "foo\tbar") into
    data/taxonworks_exports/ → step 2 shows "Could not read the earlier export …" in red, Export
    disabled, override available.
22. Not-checked name: start Re-run Check, and while it is checking names change a ready specimen's
    determination to a taxon used by no other scoped specimen (Records save also triggers the
    "Data changed" path — use Batch tools / Taxonomy edit, which don't call the refresher) → after
    the Check, that specimen is under "Name blocks export" with "not checked — re-run the Check", the
    badge counts it, Export disabled.
23. Two blocking problems on one specimen (e.g. two bad fields): badge says "2 values TaxonWorks
    would reject", same as the red reason.
