# TaxonWorks compare report — one grouped specimen list (design)

Date: 2026-10-22 · Branch: `feature/tw-compare-gui` · Refs #149 · Out of scope: #178

## Intent and why

The TaxonWorks tab's **Collections** step runs a Check per collection and then shows its
results as a stack of separate fold-outs: "Diverged (n)", "Not yet uploaded", the media
panel, "Annotations", "Biological associations" (To add / Only on TaxonWorks / Host differs /
Can't compare / Confirmed with notes / tags on matched associations), leaked, duplicates,
lagging projection, orphans, moved, namespace mismatch, blocking names, unvouched OTU ids.

In live use this misled the user: the Curculionoidea check said **"Diverged (1)"** while four
specimens looked "missing". In fact all 7 specimens are on TaxonWorks; the "4" were
*associations* missing on TaxonWorks (JJPC-00021, -00042, -00545, -00546), reported in a
different fold-out, and the one "diverged" specimen (JJPC-00102, `sex`: local empty vs TW
"Adult") was the only one counted. A specimen whose associations, tags/data attributes or
media differ is just as diverged as one whose DwC field differs.

Goal: after a Check the user sees **one list of the specimens that need attention on
TaxonWorks**, grouped by kind of problem, each specimen shown as the app's normal specimen
row and loudly marked, with exactly what differs and a link to fix it on TaxonWorks.

## Decisions (the user's)

1. **"Diverged" = anything differs** for a specimen that is on TaxonWorks: a compared DwC
   field, an association (missing on TW / only on TW / host differs), a tag or data attribute
   (on the specimen, its collecting event, or one of its associations), or media missing on
   TW. The flow diagram's Diverged count and "Synced" count follow this definition (a
   specimen is Synced only when nothing at all differs). For the live Curculionoidea data
   this reads **5 diverged, 2 synced** (JJPC-00103 and JJPC-00547 synced).
2. **Layout B — grouped by kind of problem** (chosen from three mockups: per-specimen list,
   grouped, grid). One heading per kind with a count; under it the specimens. A specimen with
   two kinds of problem appears under both headings; summary counts count it **once**.
3. Each specimen is rendered with **the shared specimen row** (`record_summary.specimen_html`,
   the Records/Explore row) plus a red left bar and, under it, a red line per difference
   saying exactly what differs ("sex — here: (empty) · TaxonWorks: Adult";
   "collected from → *Picea abies*"), plus **Open in TaxonWorks** (`tw_compare.edit_url`).
4. **Visual style is the app's own**: theme tokens from `main.py` (light `:root` + `.dark`),
   the tab's fixed icon set (`_ICON_DIVERGED` = `sync_problem`, `_ICON_SYNCED` =
   `check_circle`, …) and Quasar colours `negative` / `positive` / `warning`, section-label
   headings. Must read well in light **and** dark mode. No invented colours or icons.
5. **Headings, most urgent first:**
   1. **Duplicate catalog numbers on TaxonWorks** — always reported (possible on TW because
      identifier uniqueness is per namespace). Keeps today's per-record links.
   2. **Leaked** — one heading for what is today "On TaxonWorks but confidential here" and
      "On TaxonWorks but no longer eligible"; the reason is shown per row; privacy rows sort
      first and carry the padlock the specimen row already renders. Also shows that row's
      field diffs (as today, so one trip to TW fixes both).
   3. **Field differs** — today's `diverged`.
   4. **Associations** — missing on TaxonWorks / only on TaxonWorks / host differs (each
      line says which).
   5. **Tags and data attributes** — specimen, event or association target; missing on TW /
      only on TW / value differs / on TW under an unlinked term.
   6. **Media** — local files missing on TW. Keeps today's per-specimen actions (stage the
      files for upload, link to TaxonWorks' upload page) and the missing-on-disk warning.
   7. **Not fully checked** — **red**, like its diagram box (*my call*, to match the box the
      user asked to be red), with "re-run the Check" in the heading; the reason on each line. Holds only
      per-specimen gaps (see decision 10): TaxonWorks has the catalog number but returned
      no field values (today's `on_tw_not_compared` — *not* explained as "lag": the
      projection's lag behaviour is an open question, CLAUDE.md §9, so the line states only
      the fact), and comparisons impossible from our side (association "Can't compare":
      relationship not linked/verified, other side has no current identification, or
      demoted because another association on the specimen could not be compared).
   Kinds with nothing to report collapse into **one quiet line** (e.g. "Tags / data
   attributes · Media — no differences"). Synced specimens are counted, not listed.
6. **Not shown any more:** "Not yet uploaded" (the flow diagram still counts it; exporting is
   the Export step's job).
7. **Moved to #178, not shown until it lands:** orphans ("On TaxonWorks, not in the local
   database"), "Held in another local collection" (`moved`) and "Filed under another
   TaxonWorks namespace" (`collection_mismatch`). All three rest on the implicit
   namespace-short-name == collection-code guess. The service keeps computing them
   (nothing deleted from `tw_compare`); only the report stops rendering them.
8. **Names are not specimens:** "Names blocking export", "Stored OTU ids that could not be
   vouched for" and **Reconcile OTU ids by name** move into one small **Names** block below
   the specimen list, shown only when something is wrong there. The Reconcile button appears
   only together with its amber OTU-provenance warning.
9. **Header (Collections step):** same content, condensed spacing (the user: "a lot of space
   between lines"). The **flow diagram stays** as it is ("splendid"), apart from the count
   definition in 1 and the one extra box in 11. No other change to the drawing.
10. **A failed sub-check is not a per-specimen state.** When a whole kind could not be
    checked (an association, annotation or media compare raised — e.g. TaxonWorks did not
    answer; today `associations_error`, or a `None` annotation/media result after a notify),
    the report shows **one red message at the top** naming the kind and the cause ("Associations
    could not be checked: TaxonWorks did not answer — run Check again"). It is not repeated
    per specimen, and **no specimen can count as Synced** while any kind failed: those
    specimens with no difference in the kinds that did run count as Not fully checked, and
    the message says why.
11. **Each uploaded specimen counts in exactly one diagram box**, by urgency:
    **Leaked > Diverged > Not fully checked > Synced**, so the boxes under Uploaded always add
    up to Uploaded and every count matches the list. "Diverged" covers any specimen on
    TaxonWorks, eligible or not (a leaked specimen is counted once, as Leaked). In the
    **list** a specimen still appears under **every** heading that applies (a leaked
    specimen with a missing association is under Leaked and under Associations).
    **Not fully checked** is a new diagram box under Uploaded, drawn only when its count is
    non-zero, so the diagram is otherwise unchanged. (The user, 2026-10-22: "don't change the
    flow diagram", then: add the box, "but it should be red and suggest to re-run".) It is
    **red** (the Diverged colour) and suggests re-running: its tooltip reads "Some
    comparisons could not be made — re-run the Check (see 'Not fully checked' below for
    why)", and clicking it re-runs the Check like the pending "▶ Check now" box
    (`col="check"`) — *my call*; the specimens themselves are listed under the report's
    "Not fully checked" heading.
    How the existing Leaked box (today privacy-only, `leaked_privacy`) relates to the merged
    Leaked heading is the builder's call, as long as the boxes under Uploaded partition it.
    *Resolved (final review):* the box counts every leaked specimen, both causes
    (`report.count("leaked")`), matching the heading; badge and heading name the
    confidential subset.

## Non-goals / anti-goals

- No new TaxonWorks requests: everything comes from what the Check already fetches
  (occurrence compare, annotation compare, association compare, media compare).
- No write to TaxonWorks, no fixing; the report stays diagnostic (TW importer is CREATE-ONLY).
- No change to export eligibility (`dwc_export.export_decision` stays the single owner).
- Anti-goal: a report that reads as complete while silently omitting something. Every
  "not compared" fact that exists today (unverified terms, ambiguous catalog numbers, an
  association compare error, media not checked) must still be stated, as a muted line.
- Anti-goal: a false "synced". If a sub-compare failed (e.g. `associations_error`), the
  specimen cannot be called synced on that ground — say the kind was not checked and do not
  count those specimens as synced.

## Constraints

- **Logic in a service, UI thin** (CLAUDE.md §6): the per-specimen merge (which specimens
  diverge, under which kinds, with which lines; synced = on TW with no problem in any
  kind) is a pure, tested function in `app/services/` taking the four results. The UI only
  renders it. Heavily tested (CLAUDE.md: "heavily test the sync diff").
- **Scope**: the optional taxon restriction applies. The occurrence compare is scoped today;
  the builder must make sure the annotation / association / media findings are restricted to
  the same specimen set before merging (they currently run over the collection's specimens
  on TW).
- Identity is the catalog number (`/identifiers` index joined on `cached`) — rows are keyed
  by local `collection_object_id` where available, never by catalog number in a browse
  surface (CLAUDE.md §4).
- Shared row renderer, never a copy (`specimen_html`); headings via `section-label`.
- Expansions default closed elsewhere in this tab; here the headings are **open** (the list
  is the point of the report). Builder's call whether very long groups collapse.

## What exists today (for the builder)

- UI: `app/ui/tw_sync_tab.py` — `_render_compare_results` (≈1575–1860), `_render_media_results`,
  `_render_annotation_results`, `_render_association_results`, `_render_blocking_names`,
  `_render_unvouched`, Reconcile button (≈1645), flow rows (`_render_flow_rows`, counts
  assembled ≈1095–1115 from `cached["result"]`).
- Results: `tw_compare.CompareResult` (synced, not_on_tw, diverged, duplicates, leaked →
  `leaked_privacy`/`leaked_curation`, on_tw_not_compared, moved, orphaned,
  collection_mismatch, excluded_by_scope), `tw_annotation_compare.AnnotationCompareResult`
  (findings with target/kind/category), `tw_association_compare.AssociationCompareResult`
  (to_add, only_on_tw, host_differs, cant_compare, confirmed_with_notes,
  annotation_findings), `tw_media_compare.MediaCompareResult` (gaps per specimen).
- Mockup of the chosen layout (built from the real row renderer and tokens): kept with the
  brainstorm, generator script reproduced it from live data read-only.

## Left to the builder

- Exact wording of headings and lines, within the decisions above.
- **Calls made by the designer (Claude), not the user** — the user may overrule:
  - "Confirmed with notes" associations (possible homonym) are **synced** on that ground —
    compared and matched — and stay visible under their own muted heading.
  - A tag/data attribute under a term not verified on this server is **one report-level
    muted note** (today's `unverified_terms`), not a per-specimen gap — otherwise one
    unverified term would make the whole collection "not fully checked" for good.
  - Duplicate catalog numbers count as **Diverged** (red heading at the top). They are
    excluded from the three sub-compares (`specimens_on_tw`), so they are never Synced.
  - A media file missing on disk stays a Media line on its specimen (diverged), as today.
- Whether the flow diagram's Diverged box click-through (Explore hand-off) uses the new
  diverged set — it should, so the number and the list agree.
- Docs: `docs/design.md` (report layout), `docs/taxonworks.md` §5c (definition of
  diverged/synced), `docs/app_structure.md` if a new service module is added.
