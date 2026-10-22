# TaxonWorks Export step — one Check, a preview, download on top (design)

Date: 2026-10-23 · Branch: `feature/tw-compare-gui` (continues
`2026-10-22-tw-compare-gui-design.md`) · Refs #149 · Mockup: generated from live data with
the app's own row renderer and tokens (states: names block / a value blocks / just downloaded)

## Intent and why

The TaxonWorks tab has three steps: 1 · Collections (Check + report), 2 · Export, 3 · What
cannot be exported. Step 2 has its own "Check collection" button that repeats most of step 1's
Check:
- both read TaxonWorks' catalog-number index;
- both check names against TaxonWorks.

The user found the Export step "a bit weird":
- **Two comparisons.** Step 2 runs a second one.
- **Header is plain text.** It doesn't show that the working collection and taxon scope are
  filled in from step 1.
- **Download button is buried.** It sits below the results, so you have to scroll to it.

Goals:
- **One comparison, in step 1.** Step 2 reads its result.
- **The Export step is a preview, with the download at the top.**
- **Name problems live where they block something:** in step 2, next to the download.

## Decisions (the user's)

1. **One Check, owned by step 1.** The Export step has no Check button of its own. **Opening
   the Export tab always runs step 1's Check**, the same function, shows its progress in the
   Export step, then the preview.
   - A result is never reused across visits to the tab. Specimens may have been edited in
     other tabs, or the file uploaded, since the last Check. The TaxonWorks importer is
     CREATE-ONLY, so a stale file uploaded twice makes duplicates the API cannot delete.
   - This also covers switching the working collection.
2. **Header shows the inputs as chips.** The working collection and the taxon scope are chips,
   in the app's accent colour (`--tp-secondary`), so they read as "filled in from step 1",
   not as plain text.
   - "Whole collection" is a chip too, when no scope is set.
   - A small "change in step 1" link switches to step 1.
3. **Header: two columns, the action pinned top right** (the user: "top right", no
   scrolling). Neither column wraps under the other.
   - **Left, top to bottom:**
     - the section label;
     - the chips;
     - "Checked HH:MM · Re-run Check";
     - the four **"Before uploading in TaxonWorks"** notes, small and muted, with the
       preparation list filled in by the Check.
   - **Right, the action column, top-aligned and right-aligned:**
     - **Before exporting:** the **"Export spreadsheet (.tsv)"** button. Never "download":
       this is a local app (the user, 2026-10-23). Under it, when blocked, the reason in red,
       e.g. "25 names block the export" or "1 value TaxonWorks would reject blocks the
       export". Under that, "Open TaxonWorks → DwC-A Import".
     - **After exporting**, in the same spot, the next step takes over:
       - the button becomes **"Next: upload in TaxonWorks"**, which opens the DwC-A Import
         page;
       - under it, one quiet line: "✓ Exported HH:MM · n specimens · <file name>", where the
         file name is a link (decision 10);
       - under that: "Export again? Re-run the Check first."

       Exporting again is only possible after a fresh Check, so the same file cannot be
       uploaded twice.
4. **Summary badges** under the header, in the style of the Collections report: ready to
   export · already on TaxonWorks · withheld · names missing · values TaxonWorks would reject.
5. **The Names block moves from step 1 to step 2.** Step 1 shows no names block any more. It
   covers:
   - "Names blocking export", with what to add in TaxonWorks;
   - the stored-OTU-id problems ("could not be vouched for");
   - the **Reconcile OTU ids by name** button, shown only with its amber OTU-provenance
     warning.

   It sits under the summary badges, before the preview, and only when something is wrong
   there. Step 1 becomes purely "what differs between here and TaxonWorks".
6. **The preview shows only specimens that are eligible and not yet on TaxonWorks**, in the
   Collections-report layout (variety B: every heading keeps its slot; a heading with nothing
   is one line with a green check and "none"):
   - **Ready to export (n):** only specimens that really go into the file, i.e. no blocking
     name and no rejected value. No red bar.
   - **Name blocks export (n):** red, neutral wording. Each line gives the **real reason** for
     the specimen's current name: "missing on TaxonWorks" / "several matches on TaxonWorks" /
     "rank differs on TaxonWorks" / "lookup failed — re-run the Check". These map from
     `NameCheck.status` (`missing` / `ambiguous` / `rank_mismatch` / `error`). Never call a
     name "missing" unless it is (CLAUDE.md §5c).
     - The names themselves, one line each with the same reason, are in the Names block above.
   - **Value TaxonWorks would reject (n):** red. Under each row, the existing
     `dwc_export._validate_row` message verbatim.
   - **Both kinds block the whole download** (the user, 2026-10-23: a rejected value "would
     also block from exporting"). This changes today's behaviour, which left refused rows out
     and exported the rest. Fix them first; never upload a partial file.
   - A specimen with both a blocking name and a rejected value is listed under both headings.
   - Which names block stays as today: the names of **every** eligible specimen not yet on
     TaxonWorks.
   - **Withheld and already-on-TaxonWorks specimens are counts only** (summary badges), not
     listed.
   - **Specimen rows are the full Explore rows**: name, det., place, host, date, collector,
     badges, built by `explore.query_specimens` (one batched query over a catalog-number
     facet), the same data Explore shows. The Collections report (step 1) switches to the
     same full rows, so both steps look alike.
7. **A blocking annotation term** (not linked or not verified on TaxonWorks) is about a term,
   not a specimen. It shows as **one red line beside the disabled Download button**, with the
   existing "Fix them in Controlled Vocabularies → Tags & data attributes (Verify), then run
   Check again" hint. It is not part of the specimen list.
8. **Kept:** the redacted-collector note, below the badges, when it applies. The "Before
   uploading" notes moved into the header (decision 3).
9. **Step 3 ("What cannot be exported")** is unchanged.
10. **The app writes the file itself; nothing is downloaded.** "Export spreadsheet" saves the
    `.tsv` into a **fixed folder, `data/taxonworks_exports/`**, created if missing.
    - Not configurable (the user: "can be fixed").
    - Same pattern as `data/printed_labels/`, minus the setting.
    - It keeps every exported file, an archive of what was exported when.
    - The file name stays `taxonworks_export_YYYYMMDD_HHMM.tsv`. A second export in the same
      minute must not overwrite the first: refuse, or add a suffix.

    **The file name is a link that reveals the file in the system's file manager, with the
    file selected.** It must work on every platform (CLAUDE.md §3):
    - Windows: `explorer /select,<path>`.
    - macOS: `open -R <path>`.
    - Linux: the freedesktop D-Bus call `org.freedesktop.FileManager1.ShowItems`, which
      Dolphin, Nautilus, Nemo, Caja and recent Thunar support. If that fails, fall back to
      opening the folder (`xdg-open`).
    - Best-effort and never raising, in the same shape as `tw_media_compare.open_folder`. The
      path is also shown as the link's tooltip, so the user can navigate by hand.
    - Windows and macOS are untested here (Linux-only dev); say so in the code.

## How the one Check feeds the Export step

- **Step 1's Check builds the export plan too.** `_on_check_repo` additionally computes what
  step 2's own check computes today, so step 2 needs no requests of its own:
  - `dwc_export.export_occurrences` for the scoped, **eligible** specimens **not** on
    TaxonWorks. "Not on TaxonWorks" uses the identifier index the Check already fetched, by
    the same rule as today's Export step. This part is local work only.
  - The annotation term check (`annotation_export.check_terms`) on the plan's annotation
    columns. This is the one extra TaxonWorks request.

  The Check stores both with the compare result (`state["compare"][repo_id]`).
- **Names:** step 1's Check already runs `tw_sync.check_names` over every taxon of the scoped
  specimens. The Export step uses the subset for the taxa of the eligible specimens not yet
  on TaxonWorks. No second name check.
  - A problem name used only by specimens already on TaxonWorks is not shown anywhere any
    more. That is intended: it blocks nothing.
- **Not every failure blocks the step-1 report.**
  - **Term check fails** (TaxonWorks did not answer): the Check still completes. The Export
    step treats the terms as **not checked**: download disabled, reason stated, "re-run the
    Check".
  - **Names fail:** today's behaviour stays. The whole Check fails loudly.
- **A "Re-run Check" link in the Export header** reruns step 1's Check. It is for the user
  who just added a missing name in TaxonWorks or fixed a value in Records.

## Non-goals / anti-goals

- No second comparison, no second index fetch, no second name check.
- No change to export eligibility (`export_decision`), to the file format, or to the refusal
  rules. When nothing blocks, the emitted `.tsv` is byte-for-byte what today's Export step
  would produce for the same specimens.
- **Anti-goal: an enabled Download for a file that should be blocked.** That covers:
  - names not passing;
  - a rejected value;
  - terms blocked or not checked;
  - a result from an earlier visit;
  - a file already downloaded.

  The button's state must come from the same data the preview shows.
- Anti-goal: the preview and the file disagreeing about which specimens are in it.
- No browser download for the export (`ui.download` is not used for it any more).

## Constraints

- **Logic in services, UI thin** (CLAUDE.md §6).
  - Which specimens fall under which preview heading is a **pure, tested function**, by
    analogy with `tw_divergence`: e.g. a small `export_preview` builder over the export result,
    the name checks and the term checks.
  - Whether the Download is enabled, and why not, comes from that function too.
- **Shared specimen row** (`record_summary.specimen_html` via `record_sheet._co_summary`).
  Same heading and row styling as the Collections report: tokens, existing icons and Quasar
  colours. Readable in light and dark mode.
- `export_decision` stays the single owner of eligibility. `check_names` stays the name
  pre-flight. `tw_divergence` stays the owner of compare state.

## Left to the builder

- Exact chip styling, within the app's tokens; the exact badge texts.
- Where the progress line sits while an auto-started Check runs.
- How the subset of name checks for the export is selected (by taxon id of the export's
  specimens).
- Docs: `docs/design.md` (Export step layout), `docs/taxonworks.md` §5c (one Check feeds the
  export; names live in step 2), `docs/app_structure.md` if a new service module is added.
