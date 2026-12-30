# Permits & projects (#180)

A permit or project is a named set of specimens: "what did I collect under this permit, how
full are its limits". Only the title is required. All of it is local:
nothing goes to TaxonWorks.

| Part | Where |
|---|---|
| Rules: who belongs, limits, saving | `app/services/permits.py` |
| Area: reading files and WKT, distance to the border | `app/services/permit_area.py` |
| Area: regions by name, drawn polygons | `app/services/regions.py`, `app/ui/area_field.py` |
| Export of its records | the Export page, see `export.md` |
| Field in the forms, check panel | `app/ui/permit_field.py`, `app/ui/permit_findings.py` |
| Tab, form | `app/ui/permits_tab.py`, `app/ui/permit_form.py` |
| Tables (`permit*`, migrations 0078, 0079, 0088, 0089) | `app/models/`, the migrations |

## Permit or project

`permit.kind` says which (0079). Both have a title, time frame, people, area, taxa, remarks,
documents and the two modes below, and one calculation (`permits.judge`).

| | Permit | Project |
|---|---|---|
| Only here | reference number, issued by, kind of permit (free text), limits | none |
| Suggested mode | find automatically | add manually |
| Says if it is valid | active, not yet valid, expired; nothing without a time frame | no |
| Check panel | "Covered by: …", "… 13 of 20" | "Part of: …" |

- **New** asks first and preselects nothing; then the form shows only what fits. The list, the
  field in the forms keeps the two in separate groups, valid permits first.
- **A project cannot hold what only a permit has** (service, and for the texts a CHECK). Turning
  a permit into a project names what would be removed and asks.
- **Entries from before 0079 have no kind.** The app does not guess it from the old free text:
  they stand first in the list under "Permit or project?", and their page asks. Two triggers
  make sure every new entry has a kind and none loses it.
- "New" asks what it is with large buttons. Once chosen they make room for the form: its heading
  says what it is, and "Change" brings them back (`permit_form.choice_heading`, loans too).
- Loans are a third section of the tab, with tables of their own: `docs/loans.md` (#186).

## Two modes

The switch "Find collection objects by these filters" in the card Filters of the form:

- **On** (`auto`): time frame, people, area and taxa decide. A condition that
  is not set is not checked; with no condition at all nothing is found.
- **Off** (`manual`): only added specimens count. Time frame and people are
  information (when and who may export); a specimen that does not fit the area or the taxa is
  marked, not refused.

**Matches are computed, never stored.** Correct a coordinate or an identification and the
permit is right at once. Stored are only the user's decisions, *added* and *excluded*, and
those win over the conditions.

The page of a permit, project or loan begins with the same card, "Add records" (search field, "Add from Explore"), over the
full width; Filters (a loan: Details) are below. In the form a taxon row says **Include** (blue) or **Exclude** (red) in
front, and a click switches it; what is excluded has no limit, and a taxon stands in the list once.

**Use filter set from Explore** (user, 2026-12-28; `permit.explore_filter`, 0089): the filter that is set in Explore at that moment is
stored and asked anew each time, so what is entered later is found as well. It replaces people, area and taxa, which stay stored and hold again when it is removed. **The time frame of a permit holds beside
it** (user, 2026-12-28): collected outside means not covered, and an unclear date is "to check"; the limits count, too. A project shows no time
frame then and has none. Only collection objects are found. A fixed list (catalog numbers, a set) is refused at once:
that is "Add from Explore". If it names something that no longer exists it finds nothing, the page says so, and an export is
refused. A merge, or a new name of a person, takes the filter along, and what it names cannot be deleted (`stored_filters.py`; the
favorites of Explore follow as well). While digitizing it cannot be asked for an object not saved yet, so it suggests nothing there. **Loans have no filters:** a loan is
what really left the house; they have the same "Add from Explore".

**Covered or not, and how it got there, are two things** (user, 2026-12-28). The groups and the dots on the map say only the first:
*covered*, *to check*, *not covered* (added by the user, and a filter clearly does not fit: the row says which one) and *excluded*; a
project says "matches the filters". Each row says the second: "Found by the filters" or "Added by you". Adding settles what
is to check ("Count it" does just that), so such a record is covered and keeps the doubt as a quiet note; it never makes a clear no
covered. Not covered ones belong to it and are exported, but **no limit counts them**. They can be removed one by one,
from the map, or all at once. Without filters there is only "Added by you".

## To check

`permits.judge` is the only place that decides, also for a specimen still being typed.
Its answer is yes, no, or **to check with the reason**. Unclear specimens are never silently
counted and never silently left out. One condition that is clearly not met means no, however
unclear the others are.

| Condition | To check when |
|---|---|
| Time frame | no date; a range or an incomplete date (`2024`) lies only partly within |
| People | no collector is recorded. Otherwise any collector of the event is enough |
| Area | no coordinates; the uncertainty circle crosses the border; no uncertainty is given |
| Taxa | no identification; `cf.` `aff.` `nr.` `?`; identified too coarsely; a gap in the lineage |

- **No uncertainty given:** inside the area, or up to 10 km outside
  (`NO_UNCERTAINTY_REACH_M`), a specimen is to check; further away it is taken as outside.
  Without this bound every specimen of the world without an uncertainty would be listed.
- **Taxa** count with everything in them and with their synonyms (`taxa.expand_taxon_scope`).
  "Not found below it" is no proof that a name is outside, because a lineage may have gaps;
  proof is a different name at the same rank, or another nomenclatural code
  (`TaxonTree.place`). `sp.`, `agg.` and the like are no doubt about the taxon.
- `cf.` outside the permit's taxa is to check only within the same genus.

## Where specimens are put to a permit

Besides the permit's own page: the field **permits / projects** in Digitize, in a Mounting
session (for all its rows) and in Records; not Batch tools (user, 2026-12-28). The
field is hidden until there is a permit. In Digitize it can be locked for the next specimens
like the collection field; a change of mode opens the lock. All of them write a decision
*added* through `permits.decide` / `set_added`; the create paths do so in
`specimens.finalize_specimen`.

The check panel says while typing what the specimens belong to, what is to check, and how full
their limits are with them (`permits.Checker`). What is only not entered yet is not reported there: the
form already says it is missing. The specimen's page in Records lists its permits.

Many added at once, by "Add from Explore", change nothing that is decided: what the user excluded stays so, and what is covered is not marked as added (`permits.new_of`).
"Add from Explore" on the page adds all records filtered in Explore, as shown there (field occurrences only if switched on), after
asking with the numbers; loans have it too, for collection objects only. The page itself has one search field (`app/ui/record_search.py`, finding: `app/services/record_find.py`),
the same as in loans: every word must be found in the record (number, name or host, place, date,
person), in the whole database, not only in the 1000 changed last as in Records. A click adds. Enter
adds only what is certain: an exact catalog number (typed or scanned), or several pasted ones.

## Field occurrences

A permit or project also holds field occurrences (`permit_field_occurrence`, 0088), but only those
the user adds. Its conditions do not look for them, and limits and totals do not count them: they are about
what was taken. The page lists them in a group of their own. A loan
cannot hold any: nothing is there to be lent.

## Limits

A limit counts **individuals** (`individualCount`), covered and added ones. What may or may
not count is shown apart, "12 of 20 +2?": the specimens to check, and counted ones whose
identification does not say whether they fall under this limit. Reached, exceeded and
"exceeded if all to check count" are warnings; saving is never blocked. A number without a
taxon limits all specimens together.

## Area

Four ways in (`app/ui/area_field.py`), one result: a polygon, stored as WKT in WGS 84 with its
name, and where it comes from (`area_source`). The form then shows the outline and the specimens.
It is a copy: when the source changes later, the permit does not.

**Search a region** (#188, `app/services/regions.py`), on Enter only, never while typing
(Nominatim's policy). Two sources that complete each other (measured 2026-12-26):

| | OpenStreetMap (Nominatim) | geoBoundaries |
|---|---|---|
| Has | nearly everything with a name: municipalities, islands, reserves | administrative regions, four levels |
| At the coast | with the sea (Region of Crete 17,613 km²) | land only (Crete 8,325 km²) |
| Says | nothing about its age | source, year, licence |
| Search by name | yes | no: a country's file is loaded once into `data/boundaries/`, when the user asks |

geoBoundaries' levels are shown as "Level 1", not named: they are not the same thing in every
country (Germany's 16 states, five groups of regions in Italy). Level 4 and below are not loaded;
Italy alone has 7,901, and OpenStreetMap has them. TaxonWorks plans to move to geoBoundaries too
(their issue #3627).

**Draw on the map:** polygons are added or cut out, with Undo. Corners of a border that was found
are not moved by hand: it can have tens of thousands, and what is not touched must stay exact.
A line that crosses itself is refused.

**File or WKT:** GeoPackage, Shapefile (.zip), GeoJSON, KML or pasted WKT. A file
that does not say its coordinate system is refused, and so is one with polygons in several
layers: a guess could move the area. The distance to the border is measured in a projection
centred on the specimen, so it is right everywhere.

## Decided against

A report of its own (dropped 2026-12-27: an export is always the table of chosen columns), limits per species, a project listing its permits, export to TaxonWorks.

## Documents

A permit, project or loan holds any number of scans, each of which can be named (`title` on
`permit_document` / `loan_document`, migration 0095; empty: the file name). The page lists them in a
card (permit, project) or under Details (loan); a saved copy is called like the name.
