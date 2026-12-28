"""Controlled Vocabularies tab — manage people and other reference lists."""
from __future__ import annotations

from nicegui import ui

from app.models import Namespace
from app.services import catalog_numbers
import app.services.labels as lbl_svc
import app.services.persons as persons_svc
import app.services.repositories as repo_svc
import app.services.taxonworks as tw_svc
from app.services.persons import USED_AS_CONTACT
from app.services.vocabularies import NAMESPACE, VOCAB_REGISTRY
from app.ui import step_keys
from app.ui.confirm_dialog import confirm
from app.ui.form_section import field_grid, form_section, text_field
from app.ui.person_field import build_person_field
from app.ui.tw_only import tw_only
from app.ui.tw_vocab_section import build_annotation_terms_section, build_relationships_section
from app.ui.vocab_windows import (ROW_DELETE, ROW_EDIT, ROW_MERGE, build_entry_window,
                                  build_merge_window, delete_entry, vocab_list)


def build_controlled_vocab_tab(session_factory, *, on_person_changed=None) -> None:
    """Render the Controlled Vocabularies tab into the current container."""

    # ── Section tabs ─────────────────────────────────────────────────────────
    # One card per tab rather than a single long scroll: these lists (people, countries,
    # states) grow without bound. Always on — unlike the Digitize stepper, which is a
    # layout preference, this is the only layout.
    #
    # NiceGUI's own tabs; ←/→ press Prev/Next (step_keys).
    _sections: list[tuple[str, str]] = (
        [("people", "People"), ("repository", "Collections / Institutions"),
         (NAMESPACE.key, NAMESPACE.title),                       # beside the collections, which their numbers belong to
         ("annotations", "Tags & data attributes"),
         ("relationships", "Biological relationships")]
        + [(spec.key, spec.title) for spec in VOCAB_REGISTRY if spec is not NAMESPACE]
    )
    _keys = [k for k, _ in _sections]

    # Labelled, not bare chevrons: Quasar renders its own ‹ › arrows *inside* the bar to
    # scroll the tab strip when it overflows. Two unlabelled arrow pairs side by side read
    # as one control with two meanings.
    with ui.row().classes("w-full items-center gap-2 mb-2 flex-nowrap"):
        prev_btn = ui.button("Prev", icon="chevron_left") \
            .props("flat dense no-caps").tooltip("Previous section (wraps around)")
        with ui.tabs().props("dense inline-label outside-arrows mobile-arrows") \
                .classes("flex-1 min-w-0") as section_tabs:
            for _key, _title in _sections:
                ui.tab(_key, label=_title)
        next_btn = ui.button("Next", icon="chevron_right") \
            .props("flat dense no-caps icon-right").tooltip("Next section (wraps around)")

    def _cycle(step: int) -> None:
        """Wrap around, so the sections form a ring the user can circle through."""
        cur = section_tabs.value or _keys[0]
        idx = (_keys.index(cur) + step) % len(_keys)
        section_tabs.set_value(_keys[idx])

    prev_btn.on_click(lambda: _cycle(-1))
    next_btn.on_click(lambda: _cycle(+1))
    step_keys.mark("vocabularies", section_tabs, prev_btn, next_btn)

    with ui.tab_panels(section_tabs, value=_keys[0]).classes("w-full").props("keep-alive"):
        with ui.tab_panel("people").classes("p-0"):
            _build_people_section(session_factory, on_person_changed or (lambda: None))
        with ui.tab_panel("repository").classes("p-0"):
            _build_repository_section(session_factory)
        with ui.tab_panel("annotations").classes("p-0"):
            build_annotation_terms_section(session_factory)
        with ui.tab_panel("relationships").classes("p-0"):
            build_relationships_section(session_factory)
        # A new single-name vocabulary appears here by itself (services/vocabularies.py).
        for spec in VOCAB_REGISTRY:
            with ui.tab_panel(spec.key).classes("p-0"):
                _build_vocab_section(session_factory, spec)


def _hint(text: str):
    return ui.label(text).classes("text-xs").style("color:var(--tp-base-soft)")


def _with_details(spec, label: str, more: dict) -> str:
    """An entry where one is picked: what it is called, and whose it is."""
    said = [more[key] for key, _ in spec.columns if more[key] and more[key] != label]
    return f"{label} ({', '.join(said)})" if said else label


def _collections(more: dict) -> list[str]:
    return [c for c in more["collections"].split(catalog_numbers.SEPARATOR) if c]


# ── People ───────────────────────────────────────────────────────────────────

# The two flags of a person exclude each other (ck_person_consent_xor_confidential), so the
# form shows them as one choice and the list as one symbol: green open padlock = agreed
# (the Open Access mark), amber closed one = confidential, none = not asked.
_EXPORT = {"": "Not asked", "consent": "Agreed to be named", "conf": "Confidential"}
_EXPORT_HINT = {
    "": "Nobody has asked this person yet.",
    "consent": "Asked, and agreed to be published with their name.",
    "conf": "What this person collected is not exported, or without the name: see Settings, Privacy.",
}
_EXPORT_CELL = """
    <q-td :props="props" class="text-center">
      <q-icon v-if="props.value === 'consent'" name="lock_open" size="18px" style="color:var(--tp-success)">
        <q-tooltip>Agreed to be named: exported with the name</q-tooltip></q-icon>
      <q-icon v-else-if="props.value === 'conf'" name="lock" size="18px" style="color:var(--tp-warning)">
        <q-tooltip>Confidential: what this person collected is not exported, or without the name</q-tooltip></q-icon>
    </q-td>"""


def _build_people_section(session_factory, on_changed) -> None:
    def load_rows() -> list[dict]:
        with session_factory() as s:
            return [{"id": str(p.id), "full": p.full_name, "abbr": p.abbreviated_name or "",
                     "orcid": p.orcid or "",
                     "privacy": "consent" if p.consent_approved else "conf" if p.confidential else ""}
                    for p in persons_svc.list_persons(s)]

    def after() -> None:
        refresh()
        on_changed()

    def form() -> dict:
        _, body = form_section("Person", "person")
        with body:
            full = text_field("Full name *")
            with field_grid("ce-g32"):
                orcid = text_field("ORCID", placeholder="https://orcid.org/0000-0000-0000-0000")
                abbr = text_field("Abbreviated name", placeholder="J. Doe")
        _, body = form_section("Export", "privacy_tip")
        with body:
            export = ui.toggle(_EXPORT, value="").props("no-caps").style("justify-self:start")
            hint = _hint("")
            export.on_value_change(lambda e: hint.set_text(_EXPORT_HINT[e.value]))

        def show(row: dict | None) -> None:
            row = row or {}
            for field, key in ((full, "full"), (abbr, "abbr"), (orcid, "orcid")):
                field.value = row.get(key, "")
            export.value = row.get("privacy", "")
            hint.set_text(_EXPORT_HINT[export.value])

        return {"name": full, "show": show, "values": lambda: dict(
            full_name=full.value, abbreviated_name=abbr.value or None, orcid=orcid.value or None,
            confidential=export.value == "conf", consent_approved=export.value == "consent")}

    def save(s, person_id, values) -> None:
        if person_id is None:
            persons_svc.create_person(s, **values)
        else:
            persons_svc.update_person(s, person_id, **values)

    def sides(absorb_id: int) -> tuple:
        """Nobody is ever pre-selected: two people can share a name, and a merge deletes one
        of them for good."""
        with session_factory() as s:
            labels = {p.id: " · ".join(filter(None, (p.full_name, p.abbreviated_name, p.orcid)))
                      for p in persons_svc.list_persons(s)}
        return labels, {i: label for i, label in labels.items() if i != absorb_id}, None

    with ui.card().classes("w-full shadow-sm"):
        open_entry = build_entry_window(session_factory, "person", build=form, save=save, after=after)
        open_merge = build_merge_window(session_factory, "persons", sides=sides, after=after,
                                        preview=persons_svc.merge_preview, merge=persons_svc.merge_persons)
        table, refresh = vocab_list(
            "People", "Names used in identifiedBy and recordedBy fields.", "Add person",
            load_rows=load_rows, actions=ROW_EDIT + ROW_MERGE + ROW_DELETE, on_add=lambda: open_entry(),
            columns=[
                {"name": "full", "label": "Full name", "field": "full", "align": "left", "sortable": True},
                {"name": "abbr", "label": "Abbreviated name", "field": "abbr", "align": "left"},
                {"name": "orcid", "label": "ORCID", "field": "orcid", "align": "left"},
                {"name": "privacy", "label": "Export", "field": "privacy", "align": "center",
                 "search": False}])
        table.add_slot("body-cell-privacy", _EXPORT_CELL)
        table.on("edit", lambda e: open_entry(e.args))
        table.on("merge", lambda e: open_merge(e.args))
        table.on("delete", lambda e: delete(e.args))
        delete = delete_entry(session_factory, persons_svc.delete_person, after)


# ── Collections / institutions ───────────────────────────────────────────────

async def label_fit_ok(name: str | None, code: str | None) -> bool:
    """True to go on saving a collection. A name its identifier labels cannot fit is
    allowed (the name is a record, not a label) but only after the user has seen that
    those labels will be refused until it is shortened (labels._id_layout)."""
    problem = lbl_svc.identifier_name_problem((name or "").strip(), (code or "").strip() or None)
    if problem is None:
        return True
    problem = problem.split(" — shorten it")[0]     # the hint points at this very dialog
    return await confirm(
        title="Too long for identifier labels",
        body=(f"{problem[0].upper()}{problem[1:]}.\n\nYou can save it anyway, but identifier "
              "labels for this collection will be refused until the name is shortened."),
        action_label="Save anyway", action_color="warning")


def _whole_number(field) -> int | None:
    text = (field.value or "").strip()
    if text and not text.isdigit():
        raise ValueError(f"{field.props['label']} must be a number")
    return int(text) if text else None


def _build_repository_section(session_factory) -> None:
    """Collections / institutions (#56): the source of the collection name on identifier
    labels, of the default collection and of the codes in the export."""
    def load_rows() -> list[dict]:
        with session_factory() as s:
            people = {p.id: p.full_name for p in persons_svc.list_persons(s)}
            spaces = catalog_numbers.overview(s)
            names = {n.id: n.name for n in s.query(Namespace)}
            own_name = next((r.collection_full_name for r in repo_svc.list_repositories(s) if r.is_default), None)
            return [{"id": str(r.id), "namespace": names[r.namespace_id], "own_name": own_name,
                     "sharing": [c for c in _collections(spaces[r.namespace_id]) if c != r.collection_full_name],
                     "ccode": r.collection_code or "", "cname": r.collection_full_name,
                     "prefix": s.get(Namespace, r.namespace_id).catalog_number_prefix or "",
                     "begins": catalog_numbers.prefix(s, r.namespace_id, r.id),
                     "incr": "yes" if r.catalog_number_incremental else "", "own": bool(r.is_default),
                     "icode": r.institution_code or "", "iname": r.institution_full_name or "",
                     "person": people.get(r.person_id, ""),
                     "tw_inst": str(r.taxonworks_institution_id or ""),
                     "tw_coll": str(r.taxonworks_collection_id or "")}
                    for r in repo_svc.list_repositories(s)]

    def form() -> dict:
        _, body = form_section("Collection", "museum")
        with body:
            with field_grid("ce-g32"):
                name = text_field("Collection name *", placeholder="John Doe Personal Collection")
                code = text_field("collectionCode", placeholder="optional")
            person = build_person_field(session_factory, "Contact / owner", used_in=USED_AS_CONTACT,
                                        classes="w-full")
        _, body = form_section("Namespace for catalog numbers", "tag")
        with body:
            choose = ui.select({0: ""}, value=0, label="Namespace").props("outlined dense").classes("w-full")
            space = _hint("")
            prefix = text_field("Catalog number prefix", placeholder="e.g. MHC- (with its separator)") \
                .tooltip("Every new catalog number of this collection begins with it. It stands in front of "
                         "the field, you type only the number behind it. Existing numbers are not changed.")
            also = _hint("")
            incremental = ui.checkbox("Incremental catalog numbers") \
                .tooltip("Its numbers are counted up. Digitizing this collection then offers “+1”: "
                         "add previous number +1. Leave it off for identifiers that are not "
                         "consecutive or not numerical.")
            own = _hint("Your own collection takes its numbers from the reserved identifiers, so it "
                        "needs no prefix here.")
        _, body = form_section("Institution", "account_balance")
        with body, field_grid("ce-g32"):
            inst_name = text_field("Institution full name")
            inst_code = text_field("institutionCode")
        with ui.element("div") as tw_box:
            _, body = form_section("TaxonWorks", "cloud_sync")
            with body, field_grid("ce-g11"):
                tw_inst = text_field("TW institution id")
                tw_coll = text_field("TW collection id")
        tw_only(tw_box)

        shown: dict = {"id": None, "typed": None}         # typed: the prefix before one of a namespace took its place

        def say_who_else() -> None:
            """Both can then have the same number, which is no mistake but good to know."""
            with session_factory() as s:
                others = repo_svc.same_prefix(s, prefix.value, shown["id"], choose.value or None) if prefix.visible else []
            also.set_visibility(bool(others))
            also.set_text(f"{' and '.join(others)} also use{'s' * (len(others) == 1)} {(prefix.value or '').strip()}. "
                          f"Each of them can have a {(prefix.value or '').strip()}1.")

        prefix.on_value_change(lambda _: say_who_else())

        def namespaces_to_choose() -> None:
            """For a new collection: one of its own, or one that is there, said with whose it is."""
            with session_factory() as s:
                new = catalog_numbers.name_of_new(s, code.value, name.value)
                more = catalog_numbers.overview(s)
                own = repo_svc.get_default(s)               # its numbers come from the reserved identifiers
                there = {n.id: n.name for n in s.query(Namespace).order_by(Namespace.name)
                         if own is None or n.id != own.namespace_id}
            choose.set_options({0: f"New: {new}" if new else "New, called like the collection",
                                **{i: _with_details(NAMESPACE, n, more[i]) for i, n in there.items()}},
                               value=choose.value if choose.value in there else 0)

        def namespace_chosen() -> None:
            sharing, fixed, comes = [], None, None
            with session_factory() as s:
                if choose.value:
                    sharing = _collections(catalog_numbers.overview(s)[choose.value])
                    fixed = catalog_numbers.fixed_prefix(s, choose.value)
                    comes = s.get(Namespace, choose.value).catalog_number_prefix if fixed is None else fixed
            if comes is not None:
                if shown["typed"] is None:
                    shown["typed"] = prefix.value or ""
                prefix.value = comes
            elif shown["typed"] is not None:
                prefix.value, shown["typed"] = shown["typed"], None
            prefix.set_enabled(fixed is None)
            space.set_visibility(bool(choose.value))
            space.set_text(f"Shared with {' and '.join(sharing)}" + (", also the prefix" if fixed else "")
                           + ". Only for collections that take their numbers from one series: a number can exist only once "
                           "in all of them together." if sharing else
                           "No collection has it yet. Numbers that are in it already stay used.")
            say_who_else()

        for field in (name, code):
            field.on_value_change(lambda _: namespaces_to_choose() if shown["id"] is None else None)
        choose.on_value_change(lambda _: namespace_chosen() if shown["id"] is None else None)

        def show(row: dict | None) -> None:
            row = row or {}
            shown["id"] = int(row["id"]) if row.get("id") else None
            for field, key in ((name, "cname"), (code, "ccode"), (prefix, "prefix"), (inst_code, "icode"),
                               (inst_name, "iname"), (tw_inst, "tw_inst"), (tw_coll, "tw_coll")):
                field.value = row.get(key, "")
            incremental.value = bool(row.get("incr"))
            person["set_value"](row.get("person") or None)
            is_own = bool(row.get("own"))
            prefix.set_visibility(not is_own)
            incremental.set_visibility(not is_own)
            own.set_visibility(is_own)
            sharing = row.get("sharing") or []
            choose.set_visibility(not row)
            shown["typed"] = None
            prefix.set_enabled(True)
            choose.value = 0
            if row:
                space.set_visibility(True)
                space.set_text(f"Namespace: {row['namespace']}" + (
                    f", shared with {' and '.join(sharing)}." if sharing else ""))
                # The own collection has its code instead.
                if not is_own and row["prefix"] and (same := [c for c in sharing if c != row["own_name"]]):
                    space.set_text(f"{space.text} The prefix is also that of {' and '.join(same)}.")
            else:
                namespaces_to_choose()
                space.set_visibility(False)
            say_who_else()

        return {"name": name, "show": show, "values": lambda: dict(
            collection_full_name=name.value, collection_code=code.value or None,
            institution_code=inst_code.value or None, institution_full_name=inst_name.value or None,
            catalog_number_prefix=prefix.value, catalog_number_incremental=incremental.value,
            person=person, tw=(tw_inst, tw_coll), namespace_id=choose.value or None)}

    def save(s, repo_id, values) -> None:
        tw_inst, tw_coll = values.pop("tw")
        values |= {"person_id": values.pop("person")["commit"](s),
                   "taxonworks_institution_id": _whole_number(tw_inst),
                   "taxonworks_collection_id": _whole_number(tw_coll)}
        if repo_id is None:
            repo_svc.create_repository(s, **values)
        else:
            values.pop("namespace_id")                  # its numbers are in it: merging is the way to share one
            repo_svc.update_repository(s, repo_id, **values)

    async def fits_the_label(values: dict) -> bool:
        return await label_fit_ok(values["collection_full_name"], values["collection_code"])

    with ui.card().classes("w-full shadow-sm"):
        open_entry = build_entry_window(session_factory, "collection", build=form, save=save,
                                        before_save=fits_the_label, after=lambda: refresh())
        table, refresh = vocab_list(
            "Collections / Institutions",
            "A collection needs only a name; codes are optional (many private collections have none). "
            "Your own collection needs a collectionCode: it begins the catalog numbers.",
            "Add collection", load_rows=load_rows, actions=ROW_EDIT + ROW_DELETE, on_add=lambda: open_entry(),
            columns=[
                {"name": "cname", "label": "Collection name", "field": "cname", "align": "left", "sortable": True},
                {"name": "ccode", "label": "collectionCode", "field": "ccode", "align": "left", "sortable": True},
                {"name": "prefix", "label": "Number prefix", "field": "begins", "align": "left"},
                {"name": "namespace", "label": "Namespace", "field": "namespace", "align": "left"},
                {"name": "incr", "label": "Incremental", "field": "incr", "align": "left"},
                {"name": "person", "label": "Contact / owner", "field": "person", "align": "left"},
                {"name": "icode", "label": "institutionCode", "field": "icode", "align": "left"},
                {"name": "iname", "label": "Institution full name", "field": "iname", "align": "left"},
                *([{"name": "tw_inst", "label": "TW institution id", "field": "tw_inst", "align": "right"},
                   {"name": "tw_coll", "label": "TW collection id", "field": "tw_coll", "align": "right"}]
                  if tw_svc.is_configured() else [])])
        table.on("edit", lambda e: open_entry(e.args))
        table.on("delete", lambda e: delete(e.args))
        delete = delete_entry(session_factory, repo_svc.delete_repository, lambda: refresh())


# ── The vocabularies with one name column ────────────────────────────────────

# A star flags the value filled into new specimens (only where the vocabulary has one).
_ROW_STAR = """<q-btn flat dense round size="xs" :icon="props.row.is_default ? 'star' : 'star_border'"
    :color="props.row.is_default ? 'amber' : 'grey-5'" @click="$parent.$emit('set_default', props.row)">
    <q-tooltip>{{ props.row.is_default ? 'Filled into new collection objects (click to clear)'
                                       : 'Fill into new collection objects' }}</q-tooltip></q-btn>"""


def _build_vocab_section(session_factory, spec) -> None:
    """The fields that offer these values refresh on their own timer (vocab_field)."""
    vocab = spec.vocab
    # The name alone does not identify a country or state: two "Limburg" differ only by code.
    code_attr = vocab.code_attr

    def load_rows() -> list[dict]:
        with session_factory() as s:
            details = spec.details(s) if spec.details else {}
            return [{"id": str(o.id), "name": vocab.display(o), **details.get(o.id, {}),
                     "code": (getattr(o, code_attr) or "") if code_attr else "",
                     "is_default": bool(getattr(o, "is_default", 0))} for o in vocab.list(s)]

    def form() -> dict:
        _, body = form_section(vocab.noun, "edit")
        with body, field_grid("ce-name" if code_attr else "ce-g1"):
            name = text_field("Name *")
            code = text_field("ISO code", placeholder="DE-BY").tooltip(
                "ISO 3166-1 for a country (DE), ISO 3166-2 for a state / province (DE-BY). "
                "Blank if unknown.") if code_attr else None
        about = _hint("")

        def show(row: dict | None) -> None:
            name.value = row["name"] if row else ""
            if code:
                code.value = row["code"] if row else ""
            about.set_text(" · ".join(f"{label}: {row[key]}" for key, label in spec.columns if row and row[key]))
            about.set_visibility(bool(about.text))

        return {"name": name, "show": show,
                "values": lambda: {"name": name.value, **({"code": code.value} if code else {})}}

    def save(s, entry_id, values) -> None:
        if entry_id is None:
            vocab.create(s, **values)
        else:
            vocab.update(s, entry_id, **values)

    def sides(absorb_id: int) -> tuple:
        """Pre-selected in ONE case only: the absorbed row has no code and exactly one other
        row has its name and DOES have a code, folding "Austria (no code)" into "Austria (AT)".
        Never the reverse (that would arm the deletion of the coded row), and never between two
        coded rows: those are different places that share a name (Limburg BE-VLI / NL-LI)."""
        with session_factory() as s:
            rows = vocab.list(s)
            labels = {o.id: vocab.merge_label(o) for o in rows}
            if spec.details:                    # what one must not mix up: whose entry it is
                for i, more in spec.details(s).items():
                    labels[i] = _with_details(spec, labels[i], more)
            names = {o.id: vocab.display(o) for o in rows}
            codes = {o.id: getattr(o, code_attr) if code_attr else None for o in rows}
        others = {i: label for i, label in labels.items() if i != absorb_id}
        default = None
        if code_attr and absorb_id in names and not codes[absorb_id]:
            same = [i for i in others if names[i] == names[absorb_id]]
            if len(same) == 1 and codes[same[0]]:
                default = same[0]
        return labels, others, default

    def set_default(row: dict) -> None:
        try:
            with session_factory() as s, s.begin():
                current = vocab.get_default(s)
                chosen = int(row["id"])
                vocab.set_default(s, None if current and current.id == chosen else chosen)
        except Exception as exc:
            ui.notify(f"Not changed: {exc}", type="negative")
            return
        refresh()
        ui.notify("Value for new collection objects updated.", type="positive")

    with ui.card().classes("w-full shadow-sm"):
        open_entry = build_entry_window(session_factory, vocab.noun, build=form, save=save,
                                        after=lambda: refresh(), width="w-[420px]")
        open_merge = build_merge_window(session_factory, spec.title.lower(), sides=sides,
                                        after=lambda: refresh(), preview=vocab.merge_preview, merge=vocab.merge)
        table, refresh = vocab_list(
            spec.title, spec.help + (spec.tw_help if tw_svc.is_configured() else ""), spec.add_label, load_rows=load_rows, on_add=lambda: open_entry(),
            actions=(_ROW_STAR if spec.supports_default else "") + ROW_EDIT + ROW_MERGE + ROW_DELETE,
            columns=[{"name": "name", "label": "Name", "field": "name", "align": "left", "sortable": True},
                     *({"name": key, "label": label, "field": key, "align": "left"} for key, label in spec.columns),
                     *([{"name": "code", "label": "ISO code", "field": "code", "align": "left",
                         "sortable": True}] if code_attr else [])])
        table.on("edit", lambda e: open_entry(e.args))
        table.on("merge", lambda e: open_merge(e.args))
        table.on("delete", lambda e: delete(e.args))
        table.on("set_default", lambda e: set_default(e.args))
        delete = delete_entry(session_factory, vocab.delete, lambda: refresh())
