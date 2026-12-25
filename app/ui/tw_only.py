"""Parts of a form that only make sense with TaxonWorks (#182)."""
import app.services.taxonworks as tw_svc


def tw_only(*elements) -> None:
    """Hide them while TaxonWorks is switched off. They are still built, so a stored id or
    link goes through a save unchanged."""
    for element in elements:
        element.classes("tw-only").set_visibility(tw_svc.is_configured())
