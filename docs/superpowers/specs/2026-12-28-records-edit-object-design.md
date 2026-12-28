# Records: editing a collection object

Asked for by the user, 2026-12-28. Mockups: `data/mockups/records_edit.png`, `records_edit_namespace.png`. **Not approved yet.**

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

## Open for the user

- The form of a field occurrence has the same event card. Proposal: the same change there, except for the host of an object, whose event is its object's.

## Alternative: a button at each card (the user's idea; not decided)

Mockup: `data/mockups/records_edit_per_card.png`. Instead of one long edit page, the overview stays and each card opens its own
part in a window with Cancel and Save:

- "Edit" at the top: only the collection object (the card "Collection object" as above; it also covers "In the collection").
- "edit" at Identifications and at Life & ecology. Both cards are then always there, also empty, or nothing could be added.
- "change" at Collecting event, beside "open": the card "Collecting Event" as above.
- Each window saves for itself, in one transaction. "Other changes first" is then hardly needed: only one part is open at a time.
- Field occurrences the same way.
