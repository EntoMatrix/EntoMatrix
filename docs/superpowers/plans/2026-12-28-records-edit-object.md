# Records: editing by card – Implementation Plan

**Goal:** each card of a record's overview is edited in a window of its own; numbers show whose they are and always have their prefix.

**Architecture:** the overview (`record_sheet`) stays the page. The long form in `records_tab` is taken apart into one window per
card in the new `app/ui/record_windows.py`, each with Cancel, Save and one transaction. The prefix moves to `namespace`
(migration 0092); `services/catalog_numbers.py` stays the only owner of the rules, forms only ask it.

**Spec:** `docs/superpowers/specs/2026-12-28-records-edit-object-design.md`

## Global constraints

- UI from shared parts, colours only `var(--tp-…)`, light and dark looked at. Post-commit cleanup outside the try.
- An existing number is never changed, by nothing. Native `ADD COLUMN` / `DROP COLUMN`, no table rebuild.
- "+1" and its rules (`docs/design.md`) keep working. A value from the server never replaces what is being typed (#187).

## Review focus

1. A number pasted with its prefix, also in other case: once, not twice. The prefix alone: no number.
2. Another collection chosen after typing: what was typed stays, the prefix changes, the check follows.
3. An event chosen for an object whose host other objects share, or that is gone by the time of Save.
4. A window with changes: Cancel, Esc and leaving the page ask; one without does not.
5. Two collections with one namespace and different prefixes before the migration: no prefix, nothing guessed, the app starts.

## Tasks

- [ ] **1 Folded bar.** `form_section.collapsed_section`: the bar toggles, hover `--tp-hover`. Test in `test_form_sections.py`: bar, arrow, Tab+Enter/Space.
- [ ] **2 Prefix in the namespace.** Migration 0092: `namespace.catalog_number_prefix` (CHECK not blank), copied if all collections of the
  namespace agree, column dropped from `repository`; trigger `trg_catalog_number_prefix`: a new number begins with it and is more than it.
  `catalog_numbers`: `prefix(s, ns_id)` (own collection: code and "-"), `full(prefix, typed)`, `why_not` says a missing prefix,
  `why_not_other(s, co_id, namespace_name, number)`, `collections_of(s) -> {namespace name: "A | B"}`. `repositories`: settings read
  from the namespace; a code equal but for case is refused; `same_prefix(s, prefix, repo_id) -> [names]`. Same case rule for namespaces
  (get_or_create already finds them so). Tests: `test_catalog_number_prefix.py`, `test_catalog_numbers.py`, import refusal in `test_bulk_import*.py`.
- [ ] **3 The number field.** `app/ui/number_field.py`: `build_number_field(label, …)` with the prefix as fixed text of its own element,
  `full()`, `set_prefix()`, `set_note()`. Used by Digitize "other collection", Records, "Other catalog numbers". Controlled Vocabularies: note on a prefix others use.
- [ ] **4 Windows for a collection object.** `record_windows.py`: `edit_object`, `edit_identifications`, `change_event`, `edit_associations`.
  `events.relink_event(s, co_id, ev_id)` beside `copy_and_relink_event`, both by one helper that moves the hosts. The overview: buttons,
  empty cards. "Edit event" leads back. The old form goes.
- [ ] **5 Removing an association asks.** `biological.remove_biological_association(s, id, keep_occurrence=False)`: media move to the occurrence.
- [ ] **6 Field occurrences the same way**, a host without "change". Then docs, text tool, whole suite, code review.
