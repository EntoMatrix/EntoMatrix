# Records: editing a collection object

Asked for by the user, 2026-12-28. Mockups: `data/mockups/records_edit.png`, `records_edit_namespace.png`,
`records_edit_per_card.png`. **Approved by the user, 2026-12-28**, with "a button at each card" below in place of one long edit page.

## Why

- The card "Collection object" is arranged differently from Digitize, so one has to search in it.
- Where a number of the present collection goes is not visible: the field is in the closed section "Details". The number an
  object goes by is listed nowhere with its namespace (a specimen moved to another collection shows its first number only in the heading).
- The whole event form stands in it, locked in most cases, although the event is not what is edited here.

Not touched: editing an event in Records (liked as it is), Digitize, the rules for numbers (`data_model.md`), the database.

## The card "Collection object"

1. **Object**, the rows of Digitize → other collection: Collection | catalogNumber, individuals | preparations, permits.
   - catalogNumber belongs to the collection beside it. It has one from there: shown, with a lock. None: an open field, "none yet
     from MHC". It follows the collection at once when another one is chosen.
2. **Other catalog numbers**: every other number with its namespace. A lock: given in the app, stays. An ✕: entered by hand.
   "Add catalog number" (user) opens the line Namespace | number. Closed to its heading while there is none.
   - **A namespace is shown with the name of its collection** (user): in the list, when chosen, and at each number. It is found by
     that name too. Several collections: `A | B`. None (an old ledger), or called like its only collection: the namespace alone.
   - **A number is in its namespace only once** (user), whichever collection that is. The database refuses it already
     (`uq_catalog_number`); the form says it while one types, in red below the field, and who has the number: another object, a
     deleted one (never given twice), or this one. It cannot be added or saved. The same check for catalogNumber above.
   - The namespace of the present collection, while it has no number from there: "goes into the field catalogNumber above".
3. **Details**: lifeStage, disposition, basisOfRecord, remarks (and the old text without a namespace, if there is one).

## The card "Collecting Event"

- One field, "Event of this collection object": it shows the present one and is the dropdown to choose another (search by place, date, collector).
- One sentence: place, date and collectors are edited at the event itself, for how many records at once.
- After choosing: what it was before, and "Undo". Written with "Save changes", like everything on the page.
- **Edit event** opens the event's own form, and leads back to the object afterwards.
- **Detach and copy** (as in Digitize), only if others share the event: an event of its own that begins as a copy, opened to edit.
- An event nobody else has stays when its object leaves. The page says so; it can be deleted there or in Overview.
- An associated organism recorded with this object only moves along, as with "Detach and copy" today. One that other objects share stays, and this is said.
- With other unsaved changes, both buttons ask to save or drop them first, as today.

## Approaches for the numbers

1. **The collection's own number beside the collection, others in their own section** (proposed). The same place as in Digitize.
2. One list of all numbers, the present one marked. Shorter, but unlike Digitize, and "which one is the catalogNumber" needs explaining.
3. As now, but with "Details" open. Least work; the number stays far from its collection.

## Field occurrences

- The same there, except for the host of an object, whose event is its object's.

## A button at each card (the user's idea; this is what is built)

Mockup: `data/mockups/records_edit_per_card.png`. Instead of one long edit page, the overview stays and each card opens its own
part in a window with Cancel and Save:

- "Edit" at the top: only the collection object (the card "Collection object" as above; it also covers "In the collection").
- "edit" at Identifications and at Life & ecology. Both cards are then always there, also empty, or nothing could be added.
- "change" at Collecting event, beside "open": the card "Collecting Event" as above.
- Each window saves for itself, in one transaction. "Other changes first" is then hardly needed: only one part is open at a time.
- Field occurrences the same way.

## Prefixes (user: "If a collection has a prefix, it is always at the start of the catalognumber", as in TaxonWorks)

TaxonWorks @ `897f385`: the prefix belongs to the **namespace** (`short_name` or, if given, `verbatim_short_name`, then
`delimiter`). Only the rest is typed and stored as `identifier`; the whole is built from both (`identifier/local.rb`,
`build_cached`, `build_cached_prefix`). `is_virtual` = a namespace without a prefix. Two that write the same on their labels:
different `short_name`, same `verbatim_short_name` (`namespace.rb`). `short_name` is unique without regard to case.

Here:

- The prefix is fixed text in front of the field and cannot be deleted; one types what comes after it. A number pasted with its
  prefix does not get it twice. The prefix alone is no number. Stored is the whole number, as today ("MHC-0457" = TW's `cached`).
- No prefix: the number is taken as typed.
- Everywhere a number is entered: Digitize, Records, "Other catalog numbers", import. An import row whose number lacks the prefix
  is refused with words, never completed.
- The prefix moves from the collection to its namespace, so that "Other catalog numbers" has it too (migration). It is still set at the collection.
- **Unlike TaxonWorks**, a changed prefix is for new numbers only: TaxonWorks rewrites all numbers of the namespace, here a given
  number never changes. Numbers there are already stay as they are, also without the prefix.
- This replaces "it can be edited there (legacy numbers)" in `docs/design.md`, "Catalog number prefix".

Also: a code or namespace that differs from another only in upper and lower case is refused. The same prefix in two collections is
allowed, with a note at the collection. While a new number is typed: "Can't be changed after saving."

## Folded sections open with a click anywhere on their bar (user)

In the shared `form_section.collapsed_section`, so everywhere it is used (Details, taxon editor). The bar has the colour of a row under the mouse;
the arrow stays, for the keyboard.

## Removing an association asks about its field occurrence (user)

Today the host is deleted with it, without a word. Now ✕ asks "Delete the field occurrence as well?": Cancel, Keep it, Delete it
(no Enter: it is a real choice). It says what else hangs on it (media, links, tags). Written with Save, like the removal.

- Keep: a field occurrence of its own, at the same event. The association's media show the plant, so they move to it.
  From then on it counts as one of those who share the event.
- Not asked: an association not saved yet, one without a field occurrence, or a host that another association still names (it stays).
- Deleting a whole collection object still takes its hosts along; its window says so already.
- Changes the rule "A host belongs to its specimen" in `docs/field_occurrence.md` and `CLAUDE.md`.

## Empty cards of the overview (user)

No biological association: the card "Life & ecology" has the button "Add biological association", also below life stages or links, and no
"edit" in its heading. No identification: the card "Identifications" has "Add identification" in the same way. Each opens the
window of its card.
