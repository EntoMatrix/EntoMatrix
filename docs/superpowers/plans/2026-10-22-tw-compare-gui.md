# TaxonWorks Compare Report Rework — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After a Check, the TaxonWorks tab's Collections step shows one grouped list of the specimens that need attention on TaxonWorks, and the flow diagram's counts use the new definition of "diverged".

**Architecture:** A new pure service, `app/services/tw_divergence.py`, merges the four results the Check already produces (occurrence, annotation, association and media compare) into one per-specimen report: a state per specimen and a list of problems. A new UI module, `app/ui/tw_divergence_view.py`, renders that report. `tw_sync_tab.py` stores the report on the Check, reads its counts for the diagram, table and click-throughs, and drops the old per-section fold-outs.

**Tech Stack:** Python 3.12, NiceGUI/Quasar, SQLAlchemy, pytest (conda env `collection`).

**Spec:** `docs/superpowers/specs/2026-10-22-tw-compare-gui-design.md` — read it first; decisions are numbered there (D1–D11).

## Global Constraints

- **Data safety:** never open `data/collection.db`, never run `run.py` or the app, no real network. Tests use the existing temp-DB fixtures (`tests/conftest.py`) and plain dataclass inputs.
- **No new TaxonWorks requests.** The report is built only from results the Check already fetches.
- **Logic in services, UI thin** (CLAUDE.md §6). `tw_divergence.build_divergence_report` is the **single owner** of "which state is a specimen in, and which problems does it have". The diagram, the table, the click-throughs and the list all read it.
- **Shared row renderer, never a copy:** `record_summary.specimen_html`, fed by `record_sheet._co_summary` (same as `app/ui/recent_events.py`).
- **Visual style:** only the tab's existing icons (`_ICON_DIVERGED`, `_ICON_SYNCED`, `_ICON_DUPLICATE`, `_ICON_PRIVACY`, `_ICON_PENDING`, …), Quasar colours `negative`/`positive`/`warning`/`grey`, theme tokens (`var(--tp-…)`), and `section-label` headings. It must read correctly in light **and** dark mode.
- **Never skip silently** (CLAUDE.md §2): every fact the old report stated as "not compared" stays stated, as a muted line.
- Run the full suite before each commit: `conda run -n collection python -m pytest -q` (baseline 1393 passed, 34 skipped).
- Commit trailer: `Co-Authored-By: <the implementing model> <noreply@anthropic.com>`.

## Review Focus

1. **A sub-check fails** (association, annotation or media compare raises `TaxonWorksUnreachable`). Expect: one red message naming the kind; no specimen in `synced`. Pinned in Task 1 (`test_failed_kind_blocks_synced`).
2. **A taxon scope is active.** Sub-compares run over the whole collection; findings for out-of-scope specimens must not appear or be counted. Pinned in Task 1 (`test_out_of_scope_findings_dropped`).
3. **A specimen with problems of two kinds**, for example leaked plus a missing association. Expect: it is listed under both headings but counted once. Pinned in Task 1 (`test_leaked_with_association_counts_once_listed_twice`).
4. **A duplicate catalog number** (excluded from the sub-compares). Expect: Diverged, never Synced, with one link per TaxonWorks record. Pinned in Task 1 (`test_duplicate_is_diverged_with_one_link_per_record`).
5. **The diagram and table stay consistent:** Synced + Diverged + Not fully checked = Uploaded, and each click-through opens exactly the counted catalog numbers. Pinned in Task 1 (`test_states_partition_on_tw_population`) and Task 2.

---

### Task 1: The divergence report service

**Files:**
- Modify: `app/services/tw_compare.py` (add `split_field_diff` next to `_diff_one`)
- Create: `app/services/tw_divergence.py`
- Test: `tests/test_tw_divergence.py`

**Interfaces:**
- Consumes: `tw_compare.CompareResult` / `DivergedRow` / `LeakedRow` / `DuplicateGroup` / `edit_url`; `tw_annotation_compare.AnnotationCompareResult` / `AnnotationFinding`; `tw_association_compare.AssociationCompareResult` / `AssociationRow` / `AssociationAnnotationFinding`; `tw_media_compare.MediaCompareResult` / `SpecimenMediaGap`.
- Produces:
  - `tw_compare.split_field_diff(diff: str) -> tuple[str, str, str] | None`. Parses `_diff_one`'s exact format `"{field}: local='{x}' vs TW='{y}'"` into `(field, x, y)`; returns `None` if the string doesn't match. It lives beside `_diff_one`, so the format has one owner.
  - In `tw_divergence`:
    ```python
    STATES = ("leaked", "diverged", "not_fully_checked", "synced")
    KINDS = ("duplicate", "leaked", "field", "association", "annotation", "media",
             "not_checked", "confirmed_note")          # heading order (D5)
    RED_KINDS = frozenset({"duplicate", "field", "association", "annotation", "media"})
    KIND_LABEL = {"association": "Associations", "annotation": "Tags and data attributes",
                  "media": "Media"}                      # for failed sub-checks (D10)

    @dataclass(frozen=True)
    class Problem:
        kind: str                 # one of KINDS
        text: str
        tw_url: str | None = None # deep link for this problem, when it has its own record
        privacy: bool = False     # leaked: confidential (True) vs no longer eligible

    @dataclass(frozen=True)
    class SpecimenDivergence:
        catalog_number: str
        collection_object_id: int
        tw_object_id: int | None  # None only for a duplicate (several records)
        state: str                # one of STATES
        problems: tuple[Problem, ...]

    @dataclass(frozen=True)
    class DivergenceReport:
        specimens: tuple[SpecimenDivergence, ...]   # every in-scope specimen on TW, by catalog number
        failed: tuple[tuple[str, str], ...]          # (KIND_LABEL value, cause), D10
        notes: tuple[str, ...]                       # report-level muted lines
        media_gaps: dict[str, SpecimenMediaGap]      # catalog number -> gap (for "Prepare files")
        def catalog_numbers(self, state: str) -> tuple[str, ...]: ...
        def count(self, state: str) -> int: ...
        def under(self, kind: str) -> tuple[SpecimenDivergence, ...]:
            """Specimens with ≥1 problem of `kind`; for "leaked", privacy rows first."""

    def build_divergence_report(
        *, local_ids: Mapping[str, int],      # in-scope catalog number -> collection_object_id
        tw_ids: Mapping[str, int],             # catalog number -> TW collection object id (single-entry only)
        compare: CompareResult,
        annotations: AnnotationCompareResult | None,
        associations: AssociationCompareResult | None,
        media: MediaCompareResult | None,
        failed: Mapping[str, str],             # "association" | "annotation" | "media" -> cause
    ) -> DivergenceReport
    ```

**Rules the function implements** (the spec's decisions, made exact):
- **Population:** catalog numbers in `compare.synced`, `compare.diverged`, `compare.on_tw_not_compared`, `compare.leaked` and `compare.duplicates`. These are all already taxon-scoped. Sub-compare findings whose catalog number isn't in the population are dropped (scope).
- **State, first match wins** (D11): in `compare.leaked` → `leaked`; any problem in `RED_KINDS` → `diverged`; any `not_checked` problem, or `failed` non-empty → `not_fully_checked`; otherwise → `synced`.
- **Problem texts (exact):**
  - **duplicate:** one problem per record, `f"TaxonWorks record {tid} ({code or 'no namespace'})"`, `tw_url=edit_url(tid)`.
  - **leaked:** `"; ".join(row.reasons)`, `privacy=row.privacy`. The row's `field_diffs` also become `field` problems.
  - **field:** with `split_field_diff`, `f"{field} — here: {x or '(empty)'} · TaxonWorks: {y or '(empty)'}"`. If it doesn't parse, use the raw string.
  - **association:**
    - `to_add` → `f"missing on TaxonWorks: {relationship} → {host}"`
    - `only_on_tw` → `f"only on TaxonWorks: {relationship} → {host}"`
    - `host_differs` → `f"host differs: {relationship} → here {host}, TaxonWorks {tw_host}"`, plus `f" ({reason})"` when there is a reason
  - **annotation:** from `annotations.findings` and `associations.annotation_findings`, as `f"{where} {noun} {name}: {category}{values}"`.
    - `where` is `"specimen"`, `"event"`, or `f"association {association}"`.
    - `noun` is `"tag"` / `"data attribute"`.
    - `category` maps `missing_on_tw` → `"missing on TaxonWorks"`, `only_on_tw` → `"only on TaxonWorks"`, `value_differs` → `"value differs"`, `unlinked_on_tw` → `"on TaxonWorks under a term not linked here"`.
    - `values` is `" — here: {local} · TaxonWorks: {tw}"`, leaving out whichever side is empty.
  - **media:**
    - a gap with uploadable files → `f"{n} file(s) not on TaxonWorks: {names}"`
    - each `missing_on_disk` file → `f"recorded but missing on disk: {name}"`
    - `name` = `original_filename or f"file {media_id}"`
  - **not_checked:**
    - `on_tw_not_compared` → `"fields not compared — TaxonWorks returned no field values"`
    - `cant_compare` → `f"association not compared: {relationship} → {host} — {reason}"`
  - **confirmed_note:** `f"confirmed: {relationship} → {host} — {'; '.join(notes)}"`. This is never red and doesn't block `synced`.
- **`notes`:** carry over these "not compared" facts from the old report (copy the wording from today's `_render_association_results` / `_render_annotation_results` / `_render_media_results`):
  - unverified terms: one line, the union of both term lists
  - `media.tw_only_count`
  - `associations.not_on_tw_count` / `numberless_count` / `taxon_subject_count`, each when non-zero
- `failed` → `tuple((KIND_LABEL[k], cause) for k, cause in failed.items())`, in KINDS order.

- [ ] **Step 1: Write the failing tests** in `tests/test_tw_divergence.py`. Build the inputs as dataclasses directly; no DB is needed. Name a helper `_cmp(**kw)` that returns a `CompareResult` with empty defaults.
  - `test_split_field_diff`: `split_field_diff("sex: local='' vs TW='Adult'") == ("sex", "", "Adult")` and `split_field_diff("odd") is None`.
  - `test_curculionoidea_example`: the live data from the spec.
    - Inputs: synced 00021, 00042, 00103, 00545, 00546, 00547; diverged 00102 (`sex: local='' vs TW='Adult'`); association `to_add` on 00021, 00042, 00545, 00546.
    - Expected counts: `count("diverged") == 5`, `count("synced") == 2`, `catalog_numbers("synced") == ("JJPC-00103", "JJPC-00547")`.
    - Expected text: the 00102 problem text equals `"sex — here: (empty) · TaxonWorks: Adult"`.
  - `test_states_partition_on_tw_population`: the four state counts add up to the population size, and no catalog number is in two states.
  - `test_failed_kind_blocks_synced`: `failed={"association": "TaxonWorks did not answer"}` → `count("synced") == 0`; the specimens without red problems are `not_fully_checked`; `report.failed == (("Associations", "TaxonWorks did not answer"),)`.
  - `test_out_of_scope_findings_dropped`: an annotation finding and a media gap for a catalog number not in the population → absent from `specimens`, counts unchanged.
  - `test_leaked_with_association_counts_once_listed_twice`: a leaked specimen (`privacy=True`) with a `to_add` row → state `leaked`; it appears in `under("leaked")` and in `under("association")`; `count("leaked") == 1`, `count("diverged") == 0`.
  - `test_duplicate_is_diverged_with_one_link_per_record`: an eligible duplicate (also in `compare.synced`) with two records → state `diverged`, two `duplicate` problems, each with `tw_url == edit_url(tid)`.
  - `test_not_compared_and_cant_compare_are_not_fully_checked`: `on_tw_not_compared` → state `not_fully_checked` with the exact text; a `cant_compare` row likewise.
  - `test_confirmed_note_stays_synced`: a `confirmed_with_notes` row on a synced specimen → state `synced`, and the `confirmed_note` problem is present.
  - `test_leaked_privacy_first`: `under("leaked")` lists the privacy rows before the curation rows.
  - `test_notes_carry_not_compared_facts`: unverified terms from both results (deduplicated) and `tw_only_count=3` appear in `notes`.
- [ ] **Step 2: Run them and check they fail:** `conda run -n collection python -m pytest tests/test_tw_divergence.py -q` → ImportError.
- [ ] **Step 3: Implement** `split_field_diff` and `tw_divergence.py` as specified. The module docstring states the definition of diverged (D1), the state precedence (D11), and that this is the single owner.
- [ ] **Step 4: Run the tests and check they pass**, then run the full suite.
- [ ] **Step 5: Commit:** `TaxonWorks compare: one per-specimen divergence report (service)`.

---

### Task 2: Flow diagram, table and click-throughs read the report

**Files:**
- Modify: `app/ui/tw_sync_tab.py`: `flow_diagram_svg` (≈326), the `_on_check_repo` result storage (≈1960–2010), the report rows (≈1095–1120), `_CLICKABLE_COLS` / `_STATUS_COL_ICON` / `_on_open_col` (≈1124–1210), table columns (≈1243–1275), `_render_flow_rows` (≈1340)
- Test: `tests/test_tw_sync_flow_diagram.py`

**Interfaces:**
- Consumes: `tw_divergence.build_divergence_report`, `DivergenceReport.count` / `catalog_numbers` (Task 1).
- Produces:
  - `state["compare"][repo_id]` gains `"report": DivergenceReport`, `"annotations_error": str | None` and `"media_error": str | None`. Task 3 renders from these.
  - `flow_diagram_svg(..., not_fully_checked: int = 0)` (keyword-only, after `leaked`).

- [ ] **Step 1: Write the failing tests** in `tests/test_tw_sync_flow_diagram.py`:
  - `test_not_fully_checked_box_only_when_nonzero`:
    - `flow_diagram_svg(1, 10, 0, 10, 0, 5, 3, not_fully_checked=2)` is well-formed, has 8 `<rect`, and contains `"Not fully checked 2"`, `"Uploaded 10"`, `"re-run the Check"`, and a second `#dc2626` fill.
    - Existing diagram tests pass unchanged (the drawing is otherwise the same).
    - The same call with `not_fully_checked=0` draws 7 rects, and the "✓ Synced" rule is unchanged.
  - `test_all_synced_label_needs_no_unchecked`: `synced=5, diverged=0, not_fully_checked=1` → no `"✓ Synced"`.
- [ ] **Step 2: Run them and check they fail.**
- [ ] **Step 3: Implement.**
  - **Diagram — no other change to the drawing (the user: "don't change the flow diagram"):** Uploaded = synced + diverged + not_fully_checked. The Uploaded column draws Synced, Diverged, and (only when > 0) "Not fully checked", in colour `_FLOW_C_DIVERGED` (**red**), `col="check"` (clicking re-runs the Check, as the pending "▶ Check now" box does), tooltip `"Some comparisons could not be made — re-run the Check (see 'Not fully checked' below for why)"`. `all_synced` also requires `not_fully_checked == 0`. Update the docstring diagram.
  - **Check wiring:** in `_on_check_repo`:
    - Keep the annotation and media `TaxonWorksUnreachable` messages in `annotations_error` / `media_error` (drop their `ui.notify`).
    - Build `local_ids` from the scoped `cos` already loaded there.
    - Build `tw_ids` = `{cat: entries[0].tw_object_id for cat in local_ids if len(entries := index.get(cat)) == 1}`.
    - Call `build_divergence_report` with `failed` holding the non-None errors (keys `"association"`, `"annotation"`, `"media"`), and store `"report"`.
  - **Counts:** the rows read `report.count("synced"|"diverged"|"not_fully_checked")`. Add a `not_fully_checked` row key (`pending` when no Check has run). Add a table column "Not fully checked", with icon `_ICON_DIVERGED` and colour `negative`, and add it to `_CLICKABLE_COLS`.
  - **Click-throughs:** the diagram's Not fully checked box re-runs the Check (`col="check"` → `_on_check_repo`). In the table, `synced` / `diverged` / `not_fully_checked` open `report.catalog_numbers(state)`, with labels `"— matches TaxonWorks"`, `"— diverged"`, `"— not fully checked"`. `leaked` keeps `leaked_privacy` (the diagram's Leaked box stays privacy-only; that's the builder's call per D11, and it keeps the earlier live-review decision).
  - Pass `not_fully_checked` into `flow_diagram_svg`.
- [ ] **Step 4: Run the tests, then the full suite.**
- [ ] **Step 5: Commit:** `TaxonWorks compare: diagram, table and click-throughs count by the divergence report`.

---

### Task 3: The grouped report view, Names block and condensed header

**Files:**
- Create: `app/ui/tw_divergence_view.py`
- Modify: `app/ui/tw_sync_tab.py`: `_render_compare_results` (≈1575–1860), `_render_media_results` / `_render_annotation_results` / `_render_association_results` (remove them; their logic moves or is replaced), the Collections header (≈891–1000)
- Modify docs: `docs/design.md` (report layout), `docs/taxonworks.md` §5c (definition of diverged/synced/not fully checked, D1/D10/D11), `docs/app_structure.md` (the two new modules), `CLAUDE.md` §5c one line: "`tw_divergence.build_divergence_report` is the single owner of a checked specimen's state."
- Test: `tests/test_tw_divergence_view.py`

**Interfaces:**
- Consumes: `DivergenceReport`, `KINDS`, `RED_KINDS` (Task 1); `state["compare"][repo_id]` keys (Task 2); `record_sheet._co_summary`, `record_summary.specimen_html`, `record_summary.CSS`; `tw_media_compare.stage_for_upload` / `open_folder`.
- Produces:
  - `render_divergence_report(report: DivergenceReport, *, session_factory, on_open_catalog_numbers: Callable[[list[str], str], None], label: str) -> None`
  - `quiet_line(report: DivergenceReport) -> str`, which is pure and tested (Step 1).
  - `heading_text(kind: str, n: int) -> str`, which is pure and tested. Headings:
    - `"Duplicate catalog numbers on TaxonWorks ({n})"`
    - `"Leaked ({n})"`
    - `"Field differs ({n})"`
    - `"Associations ({n})"`
    - `"Tags and data attributes ({n})"`
    - `"Media ({n})"`
    - `"Not fully checked ({n}) — re-run the Check"`
    - `"Confirmed with notes ({n})"`

- [ ] **Step 1: Write the failing test** `tests/test_tw_divergence_view.py::test_heading_text` with the exact strings above, plus `test_quiet_line_lists_empty_red_kinds`. `quiet_line(report) -> str` names every red kind with zero specimens, for example `"Tags and data attributes · Media — no differences"`, and returns `""` when none is empty.
- [ ] **Step 2: Run it and check it fails.**
- [ ] **Step 3: Implement the view** (layout B, per the mockup in the spec):
  - A summary row: `_status_badge`-style icon + badge for each non-zero state (diverged `negative`, not fully checked `negative` with the text "— re-run Check", synced `positive`).
  - Then **one red line per `report.failed` entry**: `f"{label} could not be checked: {cause} — run Check again."`, with icon `_ICON_DIVERGED`, colour `negative`.
  - Then, for each kind in `KINDS` with specimens, a `section-label` heading (red with `_ICON_DIVERGED` for red kinds, leaked and `not_checked`; muted with `_ICON_PENDING` for `confirmed_note` only).
  - Under each heading, each specimen is rendered as `rs.specimen_html(**_co_summary(...))`, minus the `co_id` key, inside a row with a 3px left border.
    - The border is `var(--q-negative)` on red headings (including Not fully checked) and `var(--tp-base-border)` on the muted Confirmed-with-notes one.
    - The row has an "Open in TaxonWorks" link (`tw_compare.edit_url(tw_object_id)`; for duplicates, the per-problem links).
    - Under the row, one line per problem of that kind, in `.text-xs`, red or muted to match.
    - Leaked rows with `privacy` get the `_ICON_PRIVACY` icon.
  - Under **Media**, each specimen keeps the **"Prepare files"** button. Move today's `_prepare` closure (`asyncio.to_thread(stage_for_upload, gap)`, `open_folder`, the skipped-file warning) into this module unchanged, and take the gap from `report.media_gaps`.
  - After the headings: `quiet_line(report)`, muted; then each `report.notes` line, muted.
  - Load all `_co_summary` dicts in **one** session for the whole report.
  - **In `tw_sync_tab._render_compare_results`:** replace everything from the status badges down to the end of the specimen sections with `render_divergence_report(data["report"], ...)`. Drop the "Not yet uploaded", orphan, moved, collection-mismatch and "orphans not compared" blocks (D6/D7, #178). The `tw_compare` service is not changed.
  - **Names block** (D8), below the report, rendered only when something is wrong:
    - `section-label` "Names"
    - `_render_blocking_names(checks)`, but drop its "No names block the export." line from this step
    - the amber OTU-provenance warning, and the **Reconcile** button only when that warning shows (`not trusted`)
    - `_render_unvouched(repo_id)`
  - **Header** (D9): put the Collections card's header block in `ui.column().classes("gap-1")`, change `mt-2` / `mt-3` there to `mt-1`, and cut the scope help text to: "Only specimens currently determined within this taxon (and its descendants) are in scope — e.g. Curculionoidea only. Leave empty for the whole collection. Applies to the export file and to the report above." The flow diagram is otherwise unchanged.
  - Update the docs listed under Files.
- [ ] **Step 4: Run the tests, then the full suite.** Then grep that no caller of the removed `_render_*_results` functions remains.
- [ ] **Step 5: Commit:** `TaxonWorks compare: one grouped specimen list; Names block; condensed header`.

---

### Task 4: Live check in the real UI (controller only, stop point)

- [ ] **Step 1: Ask the user** before any DB-related action (CLAUDE.md §8). With their yes, run the app from this branch on a spare port against **a copy** of the DB (never 8080, never the live file), and run Check for JJPC with the Curculionoidea scope.
- [ ] **Step 2: Verify with Playwright screenshots, light and dark:**
  - the diagram reads 5 diverged, 2 synced, and Uploaded 7
  - JJPC-00102 is under "Field differs" with `sex — here: (empty) · TaxonWorks: Adult`
  - 00021, 00042, 00545 and 00546 are under "Associations"
  - each count's click-through opens the same catalog numbers
  - the header is condensed
- [ ] **Step 3: Clean up:** stop the server and verify with `ss -ltnp | grep <port>`; delete the copy.
