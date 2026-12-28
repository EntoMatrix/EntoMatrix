"""Registry of single-name controlled vocabularies.

Each entry is a ``Vocabulary`` (see app/services/vocab.py) plus the display
metadata the Controlled Vocabularies tab needs to render an edit/merge section.
Add a future single-name vocabulary by: creating its model + migration, then
appending one entry here — it appears in the tab and gets a reusable dropdown
field automatically.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from app.models.catalog_number import CatalogNumber, Namespace
from app.models.preparation import Preparation
from app.models.disposition import Disposition
from app.models.repository import Repository
from app.models.habitat import Habitat
from app.models.sampling_protocol import SamplingProtocol
from app.models.geography import (
    Country, StateProvince, County, Island, AdministrativeRegion,
)
from app.services import catalog_numbers
from app.services.vocab import Vocabulary


@dataclass(frozen=True)
class VocabSpec:
    key: str            # stable id (used for refresh wiring)
    vocab: Vocabulary
    title: str          # section heading in the Controlled Vocabularies tab
    help: str           # one-line description under the heading
    add_label: str      # the "Add …" button label
    field_label: str    # the data-entry field label in forms
    tw_help: str = ""   # added to it while TaxonWorks is set up (#182)
    # More columns of the list, (key, heading), and their texts: ``details(session)`` → {id: {key: text}}. They cannot be
    # edited here; the window for one entry shows them, too.
    columns: tuple[tuple[str, str], ...] = ()
    details: Callable | None = None
    supports_default: bool = False   # show a "set as autofill default" affordance (#83-style)


preparation_vocab = Vocabulary(Preparation, ref_table="preparation",
                               noun="preparation", has_default=True)
disposition_vocab = Vocabulary(Disposition, ref_table="disposition", noun="disposition")
habitat_vocab = Vocabulary(Habitat, ref_table="habitat", noun="habitat")
sampling_protocol_vocab = Vocabulary(
    SamplingProtocol, ref_table="sampling_protocol", noun="sampling protocol")



class _NamespaceVocabulary(Vocabulary):
    """Merging two namespaces is how collections come to share one."""

    def merge_preview(self, session, keep_id: int, absorb_id: int):
        self._shared_prefix(session, keep_id, absorb_id)
        found = super().merge_preview(session, keep_id, absorb_id)
        with_collection = session.query(Repository.namespace_id).filter(
            Repository.namespace_id.in_((keep_id, absorb_id))).distinct().count()
        return replace(found, warning="Only merge these if their collections take their numbers from one series. "
                       "Afterwards a number can exist only once in all of them together.") if with_collection == 2 else found

    @staticmethod
    def _shared_prefix(session, keep_id: int, absorb_id: int) -> str | None:
        """The prefix afterwards. Raises if the two cannot be merged: a number both have would be there twice."""
        numbers = [{n for (n,) in session.query(CatalogNumber.number).filter_by(namespace_id=i)} for i in (keep_id, absorb_id)]
        if both := sorted(numbers[0] & numbers[1]):
            raise ValueError(f"{len(both)} number{'s are' if len(both) > 1 else ' is'} in both: {', '.join(both[:3])}"
                             f"{' …' if len(both) > 3 else ''}. A number can be in a namespace only once.")
        # The own collection takes its numbers from its code, whatever the namespace says.
        prefixes = dict(session.query(Namespace.id, Namespace.catalog_number_prefix).join(
            Repository, Repository.namespace_id == Namespace.id).filter(
            Repository.is_default == 0, Namespace.id.in_((keep_id, absorb_id))).all())
        if len(set(prefixes.values())) > 1:
            said = " and ".join(f"“{p.strip()}”" if p else "none" for p in sorted(prefixes.values(), key=lambda p: (not p, p)))
            raise ValueError(f"Their collections have different prefixes: {said}. Collections that share a namespace share "
                             "its prefix, so give them the same one first, or none, under Collections / Institutions.")
        return next(iter(prefixes.values())) if prefixes else session.get(Namespace, keep_id).catalog_number_prefix

    def merge(self, session, keep_id: int, absorb_id: int) -> None:
        prefix = self._shared_prefix(session, keep_id, absorb_id)
        session.get(Namespace, keep_id).catalog_number_prefix = prefix
        super().merge(session, keep_id, absorb_id)


namespace_vocab = _NamespaceVocabulary(Namespace, ref_table="namespace", noun="namespace")

NAMESPACE = VocabSpec(
    key="namespace",
    vocab=namespace_vocab,
    title="Namespaces",
    help="Series of catalog numbers. Each collection has one of its own, made with it; its prefix is set at the collection. Merge two only if their collections take their numbers from one series. "
         "A number is in its namespace only once, and stays there when the collection object moves or is deleted.",
    tw_help=" Name it like the namespace in TaxonWorks.",
    add_label="Add namespace",
    field_label="Namespace",
    columns=(("collections", "Collections"), ("prefix", "Number prefix")),
    details=catalog_numbers.overview,
)

PREPARATION = VocabSpec(
    key="preparations",
    vocab=preparation_vocab,
    title="Preparations",
    help="Values used in the collection object preparations field (e.g. pinned, in ethanol). "
         "Flag one (★) to auto-fill it on new collection objects.",
    add_label="Add preparation",
    field_label="preparations",
    supports_default=True,
)

DISPOSITION = VocabSpec(
    key="disposition",
    vocab=disposition_vocab,
    title="Dispositions",
    help="Holding status of a collection object (e.g. in collection, on loan, loaned to Jeffrey).",
    add_label="Add disposition",
    field_label="disposition",
)

HABITAT = VocabSpec(
    key="habitat",
    vocab=habitat_vocab,
    title="Habitats",
    help="Values used in the collecting-event habitat field (e.g. broadleaf forest edge).",
    add_label="Add habitat",
    field_label="habitat",
)

SAMPLING_PROTOCOL = VocabSpec(
    key="sampling_protocol",
    vocab=sampling_protocol_vocab,
    title="Sampling protocols",
    help="Collecting methods used in the samplingProtocol field (e.g. beating, pitfall trap).",
    add_label="Add sampling protocol",
    field_label="samplingProtocol",
)

# ── Geography facets (administrative hierarchy) ───────────────────────────────
# Single-name vocabularies on collecting_event so locality values are consistent
# enough for the faceted Explore search + mergeable (Deutschland → Germany). #40.
# country + state_province are keyed by (name, iso_code), not name: 40 ISO 3166-2
# subdivision names are shared across countries (Limburg = BE-VLI + NL-LI). Migration 0056.
country_vocab = Vocabulary(Country, ref_table="country", noun="country",
                           code_attr="iso_code")
state_province_vocab = Vocabulary(StateProvince, ref_table="state_province",
                                  noun="state / province", code_attr="iso_code")
county_vocab = Vocabulary(County, ref_table="county", noun="county")
island_vocab = Vocabulary(Island, ref_table="island", noun="island")
administrative_region_vocab = Vocabulary(
    AdministrativeRegion, ref_table="administrative_region", noun="administrative region")

COUNTRY = VocabSpec(
    key="country", vocab=country_vocab, title="Countries",
    help="Country names (English). Merge variants like Deutschland → Germany.",
    add_label="Add country", field_label="country",
)
STATE_PROVINCE = VocabSpec(
    key="state_province", vocab=state_province_vocab, title="States / provinces",
    help="State / province (English), e.g. Bavaria — the Bundesland level.",
    add_label="Add state / province", field_label="stateProvince",
)
ADMINISTRATIVE_REGION = VocabSpec(
    key="administrative_region", vocab=administrative_region_vocab, title="Administrative regions",
    help="Sub-state region between state and county, e.g. Oberbayern (Regierungsbezirk). Local field, no DwC term.",
    add_label="Add administrative region", field_label="administrative region",
)
COUNTY = VocabSpec(
    key="county", vocab=county_vocab, title="Counties",
    help="County / district (local name), e.g. Landkreis Berchtesgadener Land.",
    add_label="Add county", field_label="county",
)
ISLAND = VocabSpec(
    key="island", vocab=island_vocab, title="Islands",
    help="Island names (local).",
    add_label="Add island", field_label="island",
)

# Ordered list consumed by the Controlled Vocabularies tab.
VOCAB_REGISTRY: list[VocabSpec] = [
    NAMESPACE, PREPARATION, DISPOSITION, HABITAT, SAMPLING_PROTOCOL,
    COUNTRY, STATE_PROVINCE, ADMINISTRATIVE_REGION, COUNTY, ISLAND,
]
