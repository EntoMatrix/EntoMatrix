# Field occurrences (`field_occurrence`, HumanObservation)

**Status:** built. The model in 2026-07 (migrations 0059–0063, the host of a specimen), those
without a specimen in 2026-12 (#193, migration 0086, §6). Until 0.1.1 the pages said "field observation".

Related: [[project_media_extid_rearing_done]] (life-stage records, which this does **not**
yet fold in), CLAUDE.md §5/§5b (TaxonWorks FieldOccurrence constraints).

---

## 1. Why

A `collection_object` is a **physically held specimen**: it has a `catalog_number` (NOT
NULL, immutable, = a physical pinned label) and collection membership (`repository_id`).
That invariant is load-bearing across Records, Explore, counts, labels, and TW sync.

But we also need to record things we did **not** collect a specimen for:

- a **host plant** a beetle was collected on (the associated organism, #6);
- a **beetle observed but not collected** (a field sighting);
- (later, maybe) the wild immature stage of a reared specimen.

These are **observations**, not held specimens. Forcing them into `collection_object`
would either fabricate catalog numbers (polluting the specimen space and the sync join
key) or weaken the invariant and require `basisOfRecord`-filtering every specimen surface.

TaxonWorks solves this with a **separate class**: `CollectionObject` (held) vs
`FieldOccurrence` (observed, exported as DwC `HumanObservation`). We mirror that split.

## 2. Scope (decided)

- `field_occurrence` is the **general home for any HumanObservation**, not a host-plant
  feature. Same table serves host plants and standalone beetle sightings.
- Two ways in: as the host of a specimen (via its biological association, #6) and as an
  observation of its own (#193, §6).
- **Life-stage records are NOT folded in now.** A wild larva *is* conceptually a
  field_occurrence (HumanObservation, same taxon, shared locality, own eventDate, linked to
  the specimen), so `life_stage_record` is a natural future convergence — but folding it in
  means migrating existing data, so it stays as-is for now. Noted, not done.

## 3. The model

### `field_occurrence` (new STRICT table)

Parallel to `collection_object`, stripped of the "physically held" columns.

| Column | Notes |
|---|---|
| `id` | PK |
| `occurrence_id` (TEXT, UNIQUE, NOT NULL) | **The stable identity** — a generated UUID, DwC `occurrenceID`. This is the key resolution to the catalog-number problem: observations are keyed by `occurrenceID`, held specimens by `catalogNumber`; the specimen invariant is untouched. Used for export and diffing. |
| `collecting_event_id` FK → `collecting_event` (NOT NULL, ON DELETE RESTRICT) | An observation shares the where/when model with specimens; `recordedBy` lives on the event, exactly as for specimens. |
| `dwc:basisOfRecord` (TEXT, NOT NULL, CHECK ∈ {HumanObservation, MachineObservation}, default HumanObservation) | **Always `HumanObservation`** (decided 2026-12-27): the app writes it (`field_occurrence.BASIS_OF_RECORD`), the form only shows it. The CHECK still allows `MachineObservation`. |
| `dwc:individualCount` (INTEGER, NOT NULL, default 1, CHECK ≥ 0) | mirrors `collection_object` |
| `dwc:lifeStage` (TEXT, nullable) | |
| `dwc:occurrenceRemarks` (TEXT, nullable) | |
| `confidential` (INTEGER, NOT NULL, default 0, CHECK ∈ (0,1)) | same privacy semantics as `collection_object` (drop from export) |

The sex is on the **identification** (`taxon_determination."dwc:sex"`), as for a specimen since
0025. It was a column here until 0086, which moves it and stops if one would be lost.

**Dropped vs `collection_object`** (all "physically held" concepts): `catalog_number`,
`repository_id`, `preparation_id`, `disposition_id`, `otherCatalogNumbers`. None apply to
something we do not hold.

### Determination — reuse `taxon_determination` via an exclusive arc

Rather than a second determination table, make `taxon_determination`'s subject an
exclusive arc:

> subject = (`collection_object_id` XOR `field_occurrence_id`), enforced by a named CHECK.

This is the elegant part: a field occurrence gets the **entire** determination machinery
for free — `taxon_id`, `is_current`, `identifiedBy`, `verbatimIdentification`, and crucially
**`identification_qualifier`** (the closed CHECK set from #3). So the host-plant qualifier
the user wants exposed is *already there* — no new column. `render_identification()` applies
unchanged.

- **`identifiedBy` defaults to the event's `recordedBy`** at save time (you observed and
  identified it in the field). Not stored redundantly beyond the normal determination FK.
- **At host-plant input, only the qualifier is exposed.** basisOfRecord (HumanObservation),
  identifiedBy (=recordedBy), and the shared event are all automatic/hidden.

### Association linkage — extend `biological_association`'s object arc

Today the object arc is (`object_collection_object_id` XOR `object_taxon_id`). Add
`object_field_occurrence_id` so the arc becomes **exactly one of three**. A host is then a
`field_occurrence` linked to the beetle (`subject_collection_object_id`) by a
`biological_relationship` (default *collected from*). A standalone sighting is just a
`field_occurrence` with no association.

> Keeping `object_taxon_id` too means a lightweight "collected on *Salix* (no observation
> record)" is still expressible; promoting it to a full observation is choosing the
> field_occurrence arc instead.

### External resource identifiers (core — iNaturalist)

A field occurrence very often **originates from an iNaturalist observation**, so its iNat
URL is a defining attribute, not an extra. Extend the `external_identifier` exclusive arc to
include `field_occurrence` (today: `collection_object` XOR `biological_association`) **as part
of the core model, not a later phase**.

**Built exactly like it is for `collection_object`** — no new pattern. The same
`app/services/external_ids.py` and the same `app/ui/external_id_panel.py::build_external_id_button`
(link-icon + count badge → Abort/Save modal, single "Resource identifier (URI)" field), in both
**bound** (Records — writes straight to the DB) and **staged** (Digitize — committed on Save to
the new record's id) modes. The user pastes the observation URI (`value`); `source`/`label` stay
nullable (a source can be derived from the URI later; no iNat auto-detection, per #49). The only
delta from the specimen is the attachment target (`field_occurrence_id` on the arc).

### Media

Extend the `media_attachment` exclusive arc to include `field_occurrence` too, so a host /
sighting can carry its own photo directly (rather than on the linked association). Natural for
observations (iNat records are photo-first); can trail the core table by one migration if
schedule demands, but belongs to the same model.

## 4. Export (Phase 3 contract; not built)

- Each `field_occurrence` → one DwC **HumanObservation** record, keyed by its
  `occurrenceID`, taking `eventDate`/locality from the shared event, `scientificName` +
  `identificationQualifier` from its determination, `recordedBy` from the event,
  `identifiedBy` from the determination.
- When it is an association **object**, the beetle and the host are linked by a **derived**
  `dwc:associatedOccurrences` / resourceRelationship between the two `occurrenceID`s — no
  stored resource-relationship table (the FK *is* the relationship), exactly the pattern
  `life_stage_facets()` already uses.
- **TW sync stays out of the DwC path.** TW's DwC importer has no HumanObservation →
  FieldOccurrence route (CLAUDE.md §5b); pushing field occurrences to TW is a **future
  internal-API integration**, independent of this model. `occurrenceID` is the stable key it
  will diff on.

## 5. Migration plan (Alembic, from 0059)

Each table rebuild must **re-declare every STRICT/CHECK/UNIQUE/FK action** (migration
discipline; the `biological_association` exclusive-arc CHECKs are unnamed from mig 0007 and
have bitten a rebuild before — see CLAUDE.md §8).

1. **Create `field_occurrence`** (STRICT, all constraints above).
2. **Rebuild `taxon_determination`** → subject exclusive arc (`collection_object_id`
   nullable, add `field_occurrence_id`, add the XOR CHECK). Backfill: existing rows all set
   `collection_object_id`, `field_occurrence_id` NULL.
3. **Rebuild `biological_association`** → add `object_field_occurrence_id`, widen the object
   CHECK to exactly-one-of-three. Re-declare the subject arc CHECK verbatim.
4. **Rebuild `external_identifier`** → add `field_occurrence_id`, widen the exclusive arc to
   exactly-one-of (`collection_object`, `biological_association`, `field_occurrence`). **Core**
   — the iNaturalist URL is a defining attribute of an observation.
5. **Rebuild `media_attachment`** → add `field_occurrence_id` to its exclusive arc (may trail
   step 4 by one migration, but same model).

`tests/test_schema_integrity.py` must be updated to assert the new arcs and that nothing was
dropped.

## 6. On the pages (#193)

**One form, one list.** Everywhere an observation is edited, its own fields come from
`observation_form.build_observation_form` and its identifications from the list a specimen has
(`build_identification_list(fo_id=…)`, without type status: a type is a specimen).
`build_observation_editor` joins both with links and media for a saved one; Records and the
window of a host (`field_occurrence_editor.py`) use it.

- **Association panels** (Digitize, Records, Mounting, Import & Assign) still ask only for host
  taxon and qualifier; the pencil opens the rest.
- **Digitize → Field occurrence**: the observation takes the place of the specimen card, the
  identifications and the event are the same cards. No catalog number, labels, permits or
  associations. Saved by `field_occurrence.save_observation_entry` in one transaction.
  **Or import from iNaturalist** (`inaturalist_import.py`), below the fields: one link fills in the name,
  eventDate, coordinates with their uncertainty and recordedBy, and is attached. Only empty fields; a
  different value there is said below the link. The observer (the name given
  on iNaturalist, else the user name) goes into recordedBy also when not in People: marked "✚ add" in the field and created by the save (#199). Hidden places: no coordinates. A linked event is not touched. Place names are left to
  "Detect location". The same link again fills what is empty. While a card still holds something of one
  import, another link asks and then empties the
  whole form: single fields are not taken back, for more hangs on them than was filled in (the
  country found from the coordinates, a name already added).
- **Records → Observations**: search, sheet, edit, delete. The sheet of an event lists its
  observations and has **Add field occurrences** (`add_observations.py`): what they share is
  entered once, then links to iNaturalist or names are collected and saved together.
- **Explore**: a switch, off at first and remembered. All observations are then among the
  results, hosts marked "host of …". What only a specimen has (collection, catalog number,
  disposition) never matches an observation, not even as "missing"; the NOT of it does.
  Batch tools always takes the specimens alone, and a link
  from another page switches it off, for it counted specimens.

**Rules**

- **A host belongs to its specimen.** When its association is removed, the app asks whether it goes too (user, 2026-12-28).
  Kept (`biological.remove_biological_association(keep_occurrence=True)`), it is a field occurrence of its own from then on,
  with the media and links of the association, which show it. Not asked when another association names it: it stays. With the
  whole specimen it always goes. It cannot be deleted by itself, and it follows
  when the specimen gets another event or its own copy (`events.relink_event`), unless another specimen names it too. It does not count as one of those who share
  an event (`events.count_sightings_at_event`); every other observation does.
- **lifeStage starts empty**, unlike a specimen's "adult": nobody has looked.
- **iNaturalist** (`services/inaturalist.py`): `GET /v1/observations/<ids>` on a click, up to 200
  in one request, no login. It only proposes; nothing is stored before the user saves. At an
  existing event, distance and time are shown, orange when the distance is more than both uncertainties allow, or the day is not one of the
  event's; they never stop a save. A name is taken over only when its rank agrees and exactly one accepted name of
  the database fits it, code included; otherwise the user picks one. An observation that is
  linked already is refused.
- **Its photos and sounds** (`inat_files.py`; user, 2026-12-27) are shown with tick boxes and attached to the
  observation. Ticked at first: what has an open licence, and everything of the user's own (the photographer is the
  default recordedBy). "All rights reserved" of others stays unticked, and it says why. Photographer (`media.creator`),
  licence and the photo's page (`media.source`) are kept; nobody is added to People, only a person who is there already
  with just that name becomes the rightsHolder. What is ticked is fetched at once into a temporary folder,
  so Save waits for it but needs no internet itself, and what is not saved leaves nothing behind.

## 7. Open questions

- Associations of an observation itself (a beetle that was only seen, on its host plant): the
  subject of `biological_association` is a specimen or a taxon today.

- The exact DwC term set TW's FieldOccurrence internal API wants (deferred until that
  integration is scoped).
- Whether standalone observations reserve their own `occurrenceID` prefix/scheme or a bare
  UUID (bare UUID is the current lean — no human-facing code, since there is no label).
- Folding `life_stage_record` in (deferred; §2).
