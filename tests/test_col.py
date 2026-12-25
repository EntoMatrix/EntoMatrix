"""Names from the Catalogue of Life (#183): answers as the API gives them, no network."""
import asyncio

import httpx
import pytest

from app.services import col, taxa
from app.services.col import ColError, ColName


def _usage(id, name, author, rank, status="accepted", genus="Quercus", **more):
    return {"id": id, "status": status, "label": f"{name} {author or ''}".strip(),
            "name": {"scientificName": name, "authorship": author, "rank": rank, "genus": genus,
                     "code": "botanical"}, **more}


ROBUR = _usage("R", "Quercus robur", "L.", "species")
AUTONYM = _usage("RR", "Quercus robur subsp. robur", None, "subspecies")
ABOVE = [{"name": "Eukaryota", "rank": "domain"}, {"name": "Fagaceae", "authorship": "Dumort.", "rank": "family"},
         {"name": "Quercus", "authorship": "L.", "rank": "genus"}]


@pytest.fixture
def api(monkeypatch):
    """path (without the dataset) → answer; what was asked is in ``api['asked']``."""
    answers = {"asked": []}

    def answer(request):
        path = request.url.path.split("/dataset/3LR")[1]
        answers["asked"].append((path, dict(request.url.params)))
        found = answers.get(path)
        if isinstance(found, Exception):
            raise found
        return httpx.Response(200, json=found) if found is not None else httpx.Response(404, json={})

    monkeypatch.setattr(col, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    return answers


@pytest.mark.parametrize("label, rank, expected", [
    ("Quercus L.", "genus", ("Quercus", "L.")),
    ("Quercus robur L.", "species", ("Quercus robur", "L.")),
    ("Quercus × rosacea Bechst.", "species", ("Quercus × rosacea", "Bechst.")),
    ("Quercus robur subsp. robur", "subspecies", ("Quercus robur subsp. robur", None)),
    ("Carlina vulgaris subsp. spinosa (Velen.) Vandas", "subspecies",
     ("Carlina vulgaris subsp. spinosa", "(Velen.) Vandas")),
    ("Quercus × rosacea subsp. speciosa (Dobrescu & Beldie) Vereecke", "subspecies",
     ("Quercus × rosacea subsp. speciosa", "(Dobrescu & Beldie) Vereecke"))])
def test_split_name(label, rank, expected):
    assert col.split_name(label, rank) == expected


def test_search(api):
    api["/nameusage/suggest"] = [
        {"match": "Quercus pedunculata Hoffm.", "context": "Fagaceae", "usageId": "P", "rank": "species",
         "acceptedName": "Quercus robur subsp. robur", "status": "synonym", "nomCode": "botanical"},
        {"match": "Fagalia Engl.", "context": None, "usageId": "F", "rank": "order",
         "status": "accepted", "nomCode": "botanical"},
        {"match": "Oziotelphusa hippocastanum (Müller, 1887)", "usageId": "Z", "rank": "species",
         "status": "accepted", "nomCode": "zoological"}]
    synonym, order = asyncio.run(col.search("Quercus ped"))
    assert synonym == ColName("P", "Quercus pedunculata", "Hoffm.", "species", "synonym", "Fagaceae",
                              "Quercus robur subsp. robur")
    assert not synonym.is_refused and "rank “order”" in order.refusal
    assert api["asked"][0][1]["q"] == "Quercus ped"


@pytest.mark.parametrize("status", ["ambiguous synonym", "misapplied", "provisionally accepted", "", "new"])
def test_a_status_we_cannot_hold_is_refused(api, status):
    assert ColName("1", "Quercus x", None, "species", status).is_refused
    api["/nameusage/1"] = _usage("1", "Quercus x", None, "species", status)
    api["/taxon/1/classification"] = ABOVE
    with pytest.raises(ColError):
        asyncio.run(col.fields_for("1"))


def test_a_synonym_in_another_genus_keeps_its_own(api, session):
    api["/nameusage/S"] = _usage("S", "Sarothamnus scoparius", "(L.) Wimm.", "species", "synonym",
                                 "Sarothamnus", accepted=_usage("C", "Cytisus scoparius", "(L.) Link",
                                                                "species", genus="Cytisus"))
    api["/taxon/C/classification"] = [{"name": "Fabaceae", "rank": "family"},
                                      {"name": "Cytisus", "authorship": "Desf.", "rank": "genus"}]
    genus = _usage("G", "Sarothamnus", "Wimm.", "genus", "synonym", None)
    api["/nameusage/search"] = {"result": [{"usage": genus}]}
    fields = asyncio.run(col.fields_for("S"))
    taxon = taxa.get_or_create_from_wcvp_data(session, fields)
    accepted = session.get(type(taxon), taxon.accepted_name_usage_id)
    parent = session.get(type(taxon), taxon.parent_name_usage_id)
    assert (taxon.scientific_name, taxon.scientific_name_authorship) == ("Sarothamnus scoparius", "(L.) Wimm.")
    assert (parent.scientific_name, parent.scientific_name_authorship) == ("Sarothamnus", "Wimm.")
    assert accepted.scientific_name == "Cytisus scoparius" and accepted.nomenclatural_code == "ICN"
    api["/nameusage/search"] = {"result": [{"usage": genus}, {"usage": genus}]}         # homonyms
    assert asyncio.run(col.fields_for("S"))["genus_authorship"] is None


def test_a_subspecies_gets_its_species(api, session):
    api["/nameusage/P"] = _usage("P", "Quercus pedunculata", "Hoffm.", "species", "synonym", accepted=AUTONYM)
    api["/taxon/RR/classification"] = ABOVE + [{"name": "Quercus robur", "rank": "species"}]
    taxon = taxa.get_or_create_from_wcvp_data(session, asyncio.run(col.fields_for("P")))
    accepted = session.get(type(taxon), taxon.accepted_name_usage_id)
    species = session.get(type(taxon), accepted.parent_name_usage_id)
    assert (accepted.scientific_name, species.scientific_name) == ("Quercus robur subsp. robur", "Quercus robur")
    assert len([1 for path, _ in api["asked"]]) == 2


def test_a_hybrid_is_refused_and_a_genus_imported(api, session):
    api["/nameusage/H"] = _usage("H", "Quercus × rosacea", "Bechst.", "species")
    api["/taxon/H/classification"] = ABOVE
    api["/nameusage/Q"] = _usage("Q", "Quercus", "L.", "genus", genus=None)
    api["/taxon/Q/classification"] = ABOVE[:2]
    with pytest.raises(ColError, match="hybrid"):          # it would lose its ×
        asyncio.run(col.fields_for("H"))
    genus = taxa.get_or_create_from_wcvp_data(session, asyncio.run(col.fields_for("Q")))
    assert (genus.scientific_name, genus.scientific_name_authorship) == ("Quercus", "L.")


@pytest.mark.parametrize("failure, says", [
    (httpx.ConnectError("x"), "cannot be reached"), (httpx.ReadTimeout("x"), "in time"), (None, "error 404")])
def test_failures_say_what_is_wrong(api, failure, says):
    api["/nameusage/suggest"] = failure
    with pytest.raises(ColError, match=says):
        asyncio.run(col.search("Quercus"))


def test_a_synonyms_genus_gets_its_own_family(api):
    api["/nameusage/A"] = _usage("A", "Agaricus campanella", "Batsch", "species", "synonym", "Agaricus",
                                 accepted=_usage("X", "Xeromphalina campanella", "(Batsch) Kühner & Maire",
                                                 "species", genus="Xeromphalina"))
    api["/taxon/X/classification"] = [{"name": "Mycenaceae", "rank": "family"},
                                      {"name": "Xeromphalina", "rank": "genus"}]
    agaricus = {"usage": _usage("G", "Agaricus", "L.", "genus", genus=None),
                "classification": [{"name": "Agaricaceae", "rank": "family"}]}
    api["/nameusage/search"] = {"result": [agaricus]}
    fields = asyncio.run(col.fields_for("A"))
    assert (fields["family"], fields["accepted"]["family"]) == ("Agaricaceae", "Mycenaceae")
    api["/nameusage/search"] = {"result": [agaricus, agaricus]}
    assert asyncio.run(col.fields_for("A"))["family"] is None


def test_a_hybrid_subspecies_is_refused(api):
    label = "Dactylorhiza incarnata nothosubsp. versicolor (Verm.) P.D.Sell"
    name, author = col.split_name(label, "subspecies")
    assert name == "Dactylorhiza incarnata nothosubsp. versicolor"
    assert "hybrid" in ColName("8", name, author, "subspecies", "accepted").refusal
    assert not ColName("9", "Cyttaria nothofagi", None, "species", "accepted").is_refused
    api["/nameusage/8"] = _usage("8", name, author, "subspecies", genus="Dactylorhiza")
    api["/taxon/8/classification"] = ABOVE
    with pytest.raises(ColError, match="hybrid"):
        asyncio.run(col.fields_for("8"))


@pytest.mark.parametrize("answer", [None, [], {"id": "R", "status": "accepted", "name": {}}, {"name": None}])
def test_an_incomplete_answer_is_said_not_a_crash(api, answer):
    import asyncio
    api["/nameusage/R"] = answer if answer is not None else 5
    api["/nameusage/suggest"] = [{"nomCode": "botanical", "rank": "species"}]
    api["/taxon/R/classification"] = ABOVE
    with pytest.raises(col.ColError, match="cannot be read"):
        asyncio.run(col.fields_for("R"))
    with pytest.raises(col.ColError, match="cannot be read"):
        asyncio.run(col.search("x"))


def test_a_level_without_a_rank_does_not_stop_an_import(api):
    import asyncio
    api["/nameusage/R"] = ROBUR
    api["/taxon/R/classification"] = [{"name": "Somewhere"}, *ABOVE]
    assert asyncio.run(col.fields_for("R"))["family"] == "Fagaceae"
