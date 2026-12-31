# Controlled vocabularies, geography identity and geocoding

> Moved verbatim out of `CLAUDE.md` on 2026-10-07 to keep the always-loaded file compact.
> This file is now the **one home** for the detail below; `CLAUDE.md` keeps only the binding
> rule and a link here. `§n` references are `CLAUDE.md` section numbers: §2 principles and §8
> conventions are in `CLAUDE.md`; §4 → `data_model.md`, `vocabularies_geography.md`,
> `taxonomy.md`; §5 / §5b / §5c → `taxonworks.md`; §6 → `app_structure.md`.

### Controlled vocabularies (single-name; the generic pattern, decided)

Some fields are **controlled vocabularies referenced by FK**, not free text, so they can be
**edited and merged like persons** (rename once, re-point everywhere; fold a typo into the
canonical value). Current single-name vocabularies (more may follow — built once, reused):

| Field | Column | Table | Migration | Note |
|-------|--------|-------|-----------|------|
| preparations | `collection_object.preparation_id` | `preparation` | 0039 | was `dwc:preparations` TEXT |
| disposition | `collection_object.disposition_id` | `disposition` | 0048 | was `dwc:disposition` TEXT + a **closed** CHECK; opened up (#76) so holdings like "loaned to Jeffrey" are recordable. **Seeded** with the former six values. DwC `[Not mapped]` by TW |
| habitat | `collecting_event.habitat_id` | `habitat` | 0040 | was `dwc:habitat` TEXT |
| samplingProtocol | `collecting_event.sampling_protocol_id` | `sampling_protocol` | 0040 | was a hardcoded UI list; table **seeded** with the curated set |
| country | `collecting_event.country_id` | `country` | 0041, **0056/0057** | English name (OSM `name:en`); **`iso_code`** = ISO 3166-1 (`DE`). `dwc:countryCode` is **derived from it at export/label time**, not stored (0057) |
| stateProvince | `collecting_event.state_province_id` | `state_province` | 0041, **0055/0056** | English name (OSM `name:en`); **`iso_code`** = ISO 3166-2 (`DE-BY`) |
| administrative region | `collecting_event.administrative_region_id` | `administrative_region` | 0041 | Regierungsbezirk tier; **no DwC term** (local field); local name |
| county | `collecting_event.county_id` | `county` | 0041 | local name (Landkreis) |
| island | `collecting_event.island_id` | `island` | 0041 | local name |

**Which fields qualify:** *open, user-coined* vocabularies where consistency tooling (merge)
helps. **Closed standard vocabularies stay fixed CHECK-constrained lists, NOT editable tables**
— `sex`, `basisOfRecord`, `identificationQualifier`, `license` (editability would create
`Male`/`male` duplicates or values TW rejects). **`disposition` was on this closed list but
moved to an editable vocab (#76, migration 0048):** it is genuinely user-coined (the user needs
arbitrary holdings like "loaned to Jeffrey"), and DwC `disposition` is `[Not mapped]` by TW, so
freeform values never reach TaxonWorks — the duplicate/reject risk that keeps the others closed
doesn't apply.

**A geography vocab row is identified by `(name, iso_code)`, never by name (decided 2026-07-10;
migration 0056).** A subdivision *name* does not identify a subdivision: of the 5,420 ISO 3166-2
subdivisions, **40 names are shared across different countries** (checked against Wikidata `P300`)
— `Limburg` = `BE-VLI` + `NL-LI`, `Punjab` = `IN-PB` + `PK-PB`, `Central Province` = six countries.
Under `UNIQUE(name)` a Dutch-Limburg specimen either silently reused the Belgian row or, with the
short-lived fill-once ISO stamp, **refused to save**. Both are wrong.

The rule, applied identically to `country` (ISO 3166-1) and `state_province` (ISO 3166-2):

> **exact match on `(name, iso_code)` → reuse; anything else → create a new row.**

**No existing row is ever mutated to carry a code it did not have, and no save is ever refused.**
A hand-typed `Limburg` must not be silently declared Dutch by a later geocode; it stays an uncoded
row, and the user folds it with the **merge tool** if the two really are the same place. Duplicates
are the *expected*, cheap outcome — merge exists precisely for this.

**Two asymmetric inputs refine "anything else → create" — the strict rule applies only where the
name is actually ambiguous:**

- **Name, no code.** A CSV `country` column with no `countryCode` said "Austria"; the strict
  `(name, code)` rule answered with a *second*, uncoded Austria beside the geocoded `Austria (AT)`
  — a duplicate on every import, for a name nothing was ambiguous about. So an uncoded input
  **reuses the single row bearing that name when there is exactly one** (whether that row is coded
  or not); it creates its own row only when two or more rows already share the name (`Limburg`
  BE-VLI / NL-LI), where "which one?" is a real question and guessing would be the silent wrong
  value. Nothing is mutated either way. (`Vocabulary.get_or_create`.)
- **Code, no name.** A `countryCode` on a row whose `country` column is blank must not be dropped.
  ISO 3166-1 alpha-2 is unambiguous, so the country name is **derived from the code** (pycountry —
  `events._country_name_from_iso`) and then resolved by `(name, code)`, materialising a properly
  named, coded row rather than a nameless one (`country.name` is NOT NULL — a code-only row is not
  representable). **Country only:** ISO 3166-2 subdivision names are never derived, because the 40
  shared names are the reason the strict identity exists in the first place.

`UNIQUE(name)` is replaced by a unique index on **`(name, IFNULL(iso_code, ''))`**. The `IFNULL` is
load-bearing: SQLite treats `NULL != NULL`, so a plain `UNIQUE(name, iso_code)` would let every
hand-typed save create yet another uncoded duplicate. Result: exactly one uncoded row per name,
plus one row per distinct code. `Vocabulary(code_attr=…)` implements the match; `display_label()`
renders `Limburg (NL-LI)` where a bare name would be ambiguous. Existing rows keep `iso_code =
NULL` and are **not** back-filled — 40 names are ambiguous, so a name→code backfill would be a guess.

**The label's "Country, State:" prefix collapses exactly one side (decided 2026-07-10).** An
18x7 mm label has no room for `Germany, Baden-Württemberg`, but `DE, BW` is a cipher — so **one
of the two always stays written out**, and the *longer* name gives way
(`label_text.format_geo_prefix`, used by both the PDF and the previews):

| country / state | prints | why |
|---|---|---|
| Germany / Bavaria | `Germany, Bavaria:` | both short |
| Germany / Baden-Württemberg | `Germany, BW:` | the state is longer → its subdivision suffix |
| Greece / Peloponnese Region | `GR, Peloponnese Region:` | `GR-J` → suffix `J` is useless → the **country** collapses |
| Sri Lanka / Central Province | `LK, Central Province:` | `LK-2` → a bare digit is useless |
| France / Corsica Region | `FR, Corsica Region:` | `FR-2A` → a letter-digit code is not an abbreviation |
| Germany / Baden-Württemberg (uncoded row) | `DE, Baden-Württemberg:` | no state code to collapse to |

The state collapses to the **suffix** (`BY`), unambiguous precisely because the country stands
beside it — but only when that suffix reads as an abbreviation: **≥2 characters, all letters**.
Measured against all 5,351 ISO 3166-2 codes, that refuses 18 mixed letter-digit codes (`FR-2A`,
`NP-P2`, `CZ-20A`, `GR-A1`, `NL-BQ1`) on top of the 353 single-character and ~49% numeric ones. A row with **no ISO code**
cannot collapse: its name stays and the label grows rather than losing the locality. With no state,
the old long-country rule (`format_country`) still applies, so a lone `United Kingdom` prints `GB`.

**A state given without a code** (`events._uncoded_state`) never becomes its namesake in another country, also when the
country is given by name alone. An import, which says nothing about a code, gets the one state of that name in its own
country; the form says which row was picked, so an empty code there means the row without one.

**`dwc:countryCode` is not stored (0057).** Once the country row carries `iso_code`, an event
column holding the same fact is a second source that drifts — nothing tied them, so `country =
Germany` with `countryCode = FR` saved happily. Same rule, same reason as `dwc:taxonomicStatus`
(0030): **derive it at export, never store it.** `label_text.format_country()` reads
`country_obj.iso_code`; the DwC-CSV importer's `countryCode` now *resolves the country row* by
`(name, code)` instead of populating a column. The migration first folds each event's code onto
its country row (only where the events agree on one code) so nothing is lost.

Below the first-order subdivision **there is no ISO code**, so `county` / `island` /
`administrative_region` keep `UNIQUE(name)` and remain wrong in the same way, with no honest fix.
`municipality` is free text and stays so — *decided*: a vocab there would invite merging
`Biberbach` into `Biberach`, two real Bavarian places, and the geocoder's `Municipality of Tripoli`
vs `Tripoli` is a naming problem, not a merge problem.

**Geography is the exception that proves the rule (revised, #40):** the administrative levels
*are* controlled vocabs — even though they come from geocoding, the geocoder yields
language/spelling variants (`Deutschland` vs `Germany`) and the faceted Explore search demands
consistency, so they're FK vocabs with merge. `municipality` + `locality` stay free text
(too specific; municipality search is "the map's job"). **Resolution lives in the events
service** (`_resolve_geo_fields` in `events.py` maps the name keys → `*_id` via get_or_create
in `create`/`update_collecting_event`), so the event form keeps its geocode-input widgets +
boundary-warning UI **unchanged** — only the service + the model-read sites resolve by FK.
Language policy: country + stateProvince in English (`name:en`), the rest local.

**Detect location: offline maps first, Nominatim as the fallback (user, 2026-12-31).** `app/services/locate.py` decides
who answers; Settings → General can switch the maps off (`AppConfig.location_source`).

- **The maps** are SQLite files, one per continent, made by `github.com/EntoMatrix/entomatrix-maps` from Overture and
  OpenStreetMap and attached to its releases. What is state, county or municipality in each country is decided there
  (`levels.py`, `docs/countries.md`), not by `_LEVELS` here, which belongs to Nominatim. A wrong area or name is
  repaired there and published as a new release.
- `app/services/offline_maps.py` downloads them to `data/maps`, checks the sha256 of `maps.json`, refuses a higher
  `format` than it knows, and reads them with a copy of the repository's `lookup.py` (change it there first). A failed
  or cancelled download leaves the present map as it is. A lookup takes 0.1 to 0.5 s.
- **Nominatim is asked only if no downloaded map covers the point.** An island without a country does not count as
  covered: its country can be in the file next to it. **A gap in a covered place stays empty**, so that one record
  never mixes the names of two sources. A map that cannot be read is an error and asks nobody else.
- Some states have no ISO 3166-2 code there (Puerto Rico, Hong Kong, Singapore). Such a state never takes the code or the row of
  its namesake in another country (`vocab_field.set_value(uncoded=True)`, `events._resolve_geo_fields`).
- The names can differ from Nominatim's, which then makes a second vocabulary row; fold it with the merge tool.
- Not concerned: the address search on the map (Photon) and the area search for permits (`regions.py`).

**Nominatim: centre point only (decided 2026-12-24; `app/services/geocoding.py`,
#40).** A lookup fills country, stateProvince, county, municipality and island, and
never touches `locality`, which is the user's own field. (The map's place *search* box uses Photon.)

- **Three requests**, spaced to Nominatim's limit of 1 per second (~3 s in all): `jsonv2` in the
  local language (ISO tags, island), `geocodejson` in English (country, state) and `geocodejson` in
  the local language (`admin.levelN`). Only the button triggers a lookup, never a pin drag, which is
  what earned 429s before.
- **`zoom=14`, not a street zoom.** There Nominatim looks up the area *containing* the point.
  Measured on Uffing am Staffelsee's own polygon: 14 of 14 points ~80 m inside / outside the
  boundary were right.
- **The state is the lowest-level `ISO3166-2-lvlN` tag**, never a fixed level (`DE-BY` L4, `GR-M`
  L5, `PT-11` L6; IT also codes its provinces at L6). Its **name is read by that level** from
  `geocodejson`, not from the `jsonv2` entry before the tag: `jsonv2` drops a second entry with the
  same label but keeps its tag, so central Tokyo (35.6586, 139.7454) gave `Minato` / `JP-13`.
- **County and municipality levels are per country (`_LEVELS`, 2026-12-29).** What an admin level means
  differs by country, so there is one line per country, taken from the table at
  `wiki.openstreetmap.org/wiki/Tag:boundary=administrative` and checked against real points (one to
  six each). Before, L7 was taken wherever it was not known better, which gave an arrondissement
  in Belgium (Marche-en-Famenne for La Roche-en-Ardenne), a járás in Hungary and a metropolitan zone
  in Romania. **A country that is not in the table gets neither field, and the message says so.**
  Add one only after reading its line in the wiki and checking a few real points, of a city as well.
  *County* is the tier of districts, departments, provinces or cantons below the state; *municipality*
  only a unit that is one (commune, municipio, gemeente), never a subdistrict, ward or quarter.
- **How far the table goes (2026-12-29).** The countries from A to Puerto Rico were checked at a large city
  and two random small places each (GeoNames), and their names compared with GeoNames' second level.
  **Still to be checked: the countries from Qatar to Zimbabwe outside Europe**, with Palestine, Palau and
  Paraguay: Nominatim refused this computer (HTTP 629) after about 700 requests in 20 minutes, one per second, and some 350 before.
  The script then went on asking for some minutes, which it must not: stop at the first refusal of any kind.
  Measure in small portions on different days. Left out because the wiki and the points do not agree,
  or the level was not in the answers: Angola, Australia (its local government areas are not
  supplied), Azerbaijan, Bahrain, Bermuda, Bhutan, Botswana, both Congos, Central African Republic, Djibouti,
  Egypt, Eritrea, Greenland, Guyana, Isle of Man, Kuwait, Maldives, United Arab Emirates and small islands.
  Known wrong in the data: Niamey lies in the département Kollo.
- **Special cases.** Ireland (the municipal districts are parts of a county council) and Turkey (below the ilçe there are
  only quarters and villages) have no municipality level, so it stays empty there. In Great Britain it is the district (L8), as
  `New Forest`; the civil parish (L10: Woodley, Truro) is not used.
- **A town that is its own county or state** (Reading, Augsburg, Vienna) is one area, and appears once,
  at that level. `jsonv2` labels the area itself: `town: Reading` without a `county`, but
  `county: Cornwall`. A state labelled `city` or `town` is the municipality, before any level below it, which
  holds its quarters (Yerevan). A county labelled so is it where the municipality's own level is empty, and
  only in countries that have municipalities: elsewhere districts are labelled as towns, too (Lilongwe, a
  quarter of Phnom Penh). The county stays filled, because it is both. The name alone does
  not do: `city: Antalya, province: Antalya` and `city: New York, state: New York` are a province and a
  state (measured). Still empty for that reason: Derby, Leicester, Cardiff, Glasgow (labelled `county`),
  and points in Bremen where Nominatim leaves out L6.
- **The state can be the municipality** (Slovenia, Latvia, Montenegro, North Macedonia, Malta: their
  ISO 3166-2 units are the municipalities). Then both fields name it, each in its language.
- **Admin. region is not looked up.** Nominatim leaves out the German Regierungsbezirk, and L5 is
  something else everywhere: okres (CZ), municipality (BG), `East Midlands` (GB).
- **Known gap:** usually the island (Crete, Elba and Hiddensee gave none). It stays empty and the message
  says so. Nominatim's `/details` endpoint is for debugging, not for programs.
- **ortus** (github.com/jobrunner/ortus, looked at 2026-12-29) is no way out: a Go server on an offline
  file of the same OSM areas (3.1 GiB, not published), which needs the same table of levels per country.
  Such a file would help the boundary-crossing check below, though.
- **All looked-up fields are blanked before a lookup**, so the previous point's values cannot
  survive one that fails or finds nothing. A failure says why; a 403/429 is never retried.

**Dead ends (measured, do not retry):**

- **Overpass `is_in`** (used until 2026-12-24) had every field including region and island, but the
  public server answered in 0.2 s, refused (`502 at capacity`) or hung, and then refused all
  connections from this computer after ~60 test requests in half an hour. Its mirrors time out or
  hold regional data only (`overpass.osm.ch`: HTTP 200 with zero rows for Germany).
- **Photon `/reverse`** is a *proximity* search: its city / county / state describe the nearest
  feature (at 47.68,11.12 it says `Seehausen am Staffelsee`; the point is in `Uffing`). Asked again
  2026-12-29: the same answer. At 50.20,5.55 it gives `city: Cielle`, `county: Marche-en-Famenne`,
  `state: Luxembourg` (La Roche-en-Ardenne, Luxembourg, Wallonia). It names no admin levels and no ISO
  codes, so `_LEVELS` can neither be used nor checked with it. Not a fallback, either.

**Language policy is per tier, and `name:en` is not the default (fixed 2026-07-12).** `_admin_name`
preferred `name:en` for *every* tier, so an Augsburg lookup filed the Regierungsbezirk as **Swabia**
instead of **Schwaben** — a tier with no English exonym any German label would use. Only **country
and stateProvince** are English (`english=True`); admin. region / county / municipality / island are
the **local** name, by policy and not merely because OSM often lacks a `name:en` for them.

**Boundary-crossing check — one combined `is_in` (measured 2026-07-10).** Whether the uncertainty
*circle* crosses a boundary cannot be answered by any single query at the centre. Two dead ends are
already in the history, do not retry them: `relation(around:r)` matches boundary relations by **way
node** proximity, so a small circle inside an admin area returns 0 results even when it visibly
crosses a border (`e4c27bb`); and 8 parallel Photon calls trip 503s, silently dropping points
(`cd2b6c9`, the Basel tripoint lost France). Sampling perimeter points is therefore still required,
and it is a **warning heuristic, not a guarantee** — 4 bearings cannot prove a circle is
boundary-free (`74713ce`).

Overpass takes **several `is_in` in one request**: `is_in(lat,lon)->.pN;
relation(pivot.pN)[boundary=administrative][name]; convert pt ::id=id(), i="N", …; out;` per point.
`convert` stamps the sample index onto each relation so results can be attributed back (absent tags
come back as `""`, not null). Verified at the Basel tripoint: one request, centre + 4 perimeter →
DE / FR / CH all detected; an interior point yields one hierarchy, no false positive. This also
returns the **centre's** full hierarchy, so it subsumes the separate hierarchy lookup.

**Cost: ~9–12 s** (a single `is_in` is ~0.9 s; five is roughly linear), and that shape has returned
504. So it **must not block the form.** Fill from the fast calls first and let this land later —
`is_in` is *areas*, so `relation(pivot.…)` is required (`rel.pN[…]` silently matches nothing).

**REVERTED (2026-07-12). There is currently NO boundary-crossing check at all**, and that is a
deliberate state: no warning is better than a wrong one that rewrites a good value. Both shipped
implementations were unacceptable, in opposite ways — a third design is needed, and it must clear
*both* bars:

| implementation | correct? | affordable? |
|---|---|---|
| **Photon perimeter samples** (original) | **No.** `/reverse` answers *proximity*, not containment, and reports a different admin tier: at a Peloponnese point it names the L4 Decentralized Administration where containment gives the ISO region (`GR-J`, L5). Centre and perimeter could never agree → a **false crossing on every Greek lookup**, and clicking the warning **overwrote a correct `stateProvince`** (#110). It also *missed* real crossings. | Yes — a steady **3.2 s**, on a separate service costing no Overpass slot. |
| **Overpass containment samples** (#110, PR #117) | **Yes.** Same service and same `_resolve_hierarchy` tiers as the centre; verified at the Basel tripoint (DE/CH/FR all detected) and at the Peloponnese point (no false warning). | **No.** It moved the check onto the **same 2-slot Overpass budget** as the hierarchy query: measured **0.9–12 s and wildly variable** (Overpass load-balances; the same query costs 1 s or 24 s), so a single lookup could saturate the IP's whole allowance and every geocode became slow and unpredictable. |

Constraints for the next attempt (all measured; **do not re-derive**): the dead ends in the
paragraphs above (`relation(around:r)`, 8 parallel Photon calls, two parallel Overpass queries)
still stand; four bearings remain a **heuristic, not a guarantee**; and whatever samples the
perimeter must answer *containment* with the **same tier rules as the centre**, or the comparison
is meaningless. The bar the Overpass version failed is **cost**, not correctness — an offline
boundary source (a local admin-polygon layer, cf. the planned GeoPandas habitat join) would clear
both, since it costs no API slot at all.

Two fixes from #110 are worth keeping whenever the check returns, and were lost with it:
**a warning must set only the field it belongs to** (`_apply_snap` wrote the *whole* snapshot, so
picking a *municipality* alternative silently overwrote `stateProvince`), and **an offered state
should carry its ISO 3166-2 code** (containment identifies the state *by* that tag; Photon had
none, so a state picked from a warning was stored uncoded — and `(name, iso_code)` is the vocab's
identity).

The shared mechanism:

- **`app/services/vocab.py` → `Vocabulary`** — generic CRUD + merge for any single-name table
  (`id`, `name` UNIQUE), parameterised by the model. `list` / `options` / `get_or_create` /
  `create` / `update` / `delete` / `merge_preview` / `merge`. Merge and delete-safety
  **re-discover referencing FK columns dynamically** via `PRAGMA foreign_key_list` (same
  mechanism as `merge_persons`), so any FK at the vocab table — present or future — is handled
  with no hardcoded list. `delete` is blocked while referenced (and the FK is `ON DELETE
  RESTRICT` as a DB backstop). **Optional default flag:** a vocab constructed with
  `has_default=True` (its table needs an `is_default` column + partial-unique index) gets
  `get_default` / `get_default_name` / `set_default` — a single flaggable **Tier-1 autofill
  default** (mirrors repository `is_default`, #83). `preparation` uses it (migration 0052);
  the Controlled-Vocab card shows a ★ toggle when `VocabSpec.supports_default`.
- **`app/services/vocabularies.py`** — instances + a `VOCAB_REGISTRY` of `VocabSpec`s (display
  metadata; `supports_default` opts a vocab into the ★ default affordance). **Adding a vocab =
  a model + a migration + one registry entry**; it then appears in the Controlled Vocabularies
  tab and gets a dropdown field automatically.
- **`app/ui/vocab_field.py` → `build_vocab_field`** — the data-entry widget, the *same*
  custom-dropdown UX as the person field (`✚ add <typed>` + existing matches, no free-text
  escape; reuses person_field's CSS/nav). `get_value()` is the name; **`commit(session)`
  resolves name → id (get_or_create) inside the save transaction and returns the FK** (exactly
  like person `commit`). Used in Digitize/Records (shared `specimen_form`), Import & Assign,
  Mounting, and — since the geography levels are vocabs too — the **collecting-event form**
  (`country` / `stateProvince` / `admin. region` / `county` / `island`; `_VocabInput` adapts
  the handle to the `.value` interface the form's field registry drives).
  - **Code-bearing vocabs** (`code_attr`) additionally carry `get_code()` / `set_value(name,
    code)`, and render the ISO code as a **pill** — on existing rows *and* on `✚ add Greece
    GR`, because a geocoded name can be new to the vocab yet already carry a code. The widget
    lists **`vocab.entries()`** (one row per DB row), never `options()` (a `{name: name}` dict
    that silently collapses `Limburg` BE-VLI / NL-LI into one).
  - The event form does **not** use `commit()` for country/state: `events._resolve_geo_fields`
    stays the single owner of `(name, iso_code)` resolution, so every write path (Digitize,
    Records, Import) resolves identically.
- **DwC export** resolves `preparation_id` → `preparation.name` → `dwc:preparations` at export
  time (mirrors `recordedBy`/`identifiedBy`; nothing denormalised on `collection_object`).
- **Controlled Vocabularies tab** renders one card per registry entry (`_build_vocab_section`)
  with edit / merge / delete / add — the generic mirror of the People card. **One section per
  tab** (People, Collections/Institutions, then the registry), always on — these lists grow
  without bound. Code-bearing vocabs show an **`ISO code` column**, editable in the add + edit
  dialogs (the user must be able to supply a code the geocoder never found), and the **merge
  dialog labels rows with `display_label()`** — without the code, the two `Limburg` rows are
  indistinguishable in the very dialog that permanently deletes one. Build detail (why NiceGUI
  tabs and not the Digitize chip bar) → design.md.
- **Person stays separate** (not folded into `Vocabulary`): it carries extra columns
  (`abbreviated_name`, `orcid`) and label-printing logic. `Vocabulary` is for the *single-name*
  case only.
- **Collections/institutions (`repository`) stay separate too** (multi-column, #56): identified
  by `collection_full_name` (UNIQUE; `dwc:collectionCode` is optional — migration 0072, see
  the namespace section), with `institution_full_name` and the two
  TaxonWorks ids (institution=Repository, collection=Namespace). DwC-mapping columns carry the
  `dwc:` prefix; the rest are local. It is the source for the identifier label's full
  collection name (`repositories.name_map`, resolved by the code prefix `JJPC-00304`→`JJPC`)
  and for the **default collection** (`is_default` flag, migration 0050, #83 — the home
  collection that stamps new specimens' `repository_id` + catalog-number prefix; see the
  namespace section). Carries an optional **contact/owner `person_id`** (FK → `person`, ON
  DELETE RESTRICT, nullable — migration 0051, #79; a single person per collection, no roles;
  `merge_persons`/delete re-point/block it via the dynamic PRAGMA FK discovery). Its own
  Controlled-Vocabularies card (not the generic single-name one). Migration 0045.
