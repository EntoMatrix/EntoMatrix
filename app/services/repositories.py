"""Repository (institution / collection) CRUD + label lookup (#56).

A collection is identified by its **name** (``collection_full_name``, UNIQUE —
migration 0072): a private collection often has no code at all. ``collection_code`` is
optional and unique where present. What its catalog numbers begin with is the prefix of its
namespace; the identifier label resolves it → ``collection_full_name`` via ``name_map``.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import CatalogNumber, CollectionObject, Loan, Namespace, Repository
from app.models.base import _utcnow
from app.services import catalog_numbers, stored_filters


def list_repositories(session: Session) -> list[Repository]:
    """All collections — coded ones first by code, then the codeless ones by name."""
    return (
        session.query(Repository)
        .order_by(Repository.collection_code.is_(None),
                  Repository.collection_code, Repository.collection_full_name)
        .all()
    )


def display_label(repo: Repository) -> str:
    """The one human rendering of a collection: ``JJPC — Jakob Jilg collection`` with a
    code, ``Frank Lange collection`` without. Never a bare code — the name is the
    collection's identity and is always present."""
    code = (repo.collection_code or "").strip()
    name = (repo.collection_full_name or "").strip()
    if code and name and code != name:
        return f"{code} — {name}"
    return name or code


def _clean_identity(session: Session, collection_code: str | None,
                    collection_full_name: str | None, *,
                    exclude_id: int | None = None) -> tuple[str | None, str]:
    """Normalise + vet a collection's (code, name), raising a friendly ValueError where
    the DB would otherwise answer with a raw IntegrityError: the name is required and
    unique; the code is optional and unique where present."""
    code = (collection_code or "").strip() or None
    name = (collection_full_name or "").strip()
    if not name:
        raise ValueError("A collection needs a name.")
    q = session.query(Repository).filter(Repository.collection_full_name == name)
    if exclude_id is not None:
        q = q.filter(Repository.id != exclude_id)
    if q.first() is not None:
        raise ValueError(f"A collection named {name!r} already exists.")
    if code is not None:
        q = session.query(Repository).filter(Repository.collection_code == code)
        if exclude_id is not None:
            q = q.filter(Repository.id != exclude_id)
        other = q.first()
        if other is not None:
            raise ValueError(
                f"The collection code {code!r} is already used by "
                f"{other.collection_full_name!r}.")
        # "pmc" beside "PMC" is a typing mistake; TaxonWorks refuses it too (namespace.rb @ 897f385). One that is there
        # already does not keep its collection from being edited.
        before = session.get(Repository, exclude_id).collection_code if exclude_id is not None else None
        if code != before:
            for taken, whose in session.query(Repository.collection_code, Repository.collection_full_name).filter(
                    Repository.collection_code.is_not(None), Repository.id.is_not(exclude_id)):
                if taken.casefold() == code.casefold():
                    raise ValueError(f"The collection code {code!r} differs only in upper and lower case from {taken!r} "
                                     f"of {whose!r}.")
    return code, name


def _clean_prefix(prefix: str | None) -> str | None:
    """A trailing space is kept: it may be the separator ("NHMW 1234")."""
    return (prefix or "").lstrip() or None


def catalog_number_settings(session: Session, name: str | None) -> tuple[str, bool]:
    """(prefix, "" if none; whether the numbers are counted up) of the collection ``name``."""
    row = session.query(Repository.namespace_id, Repository.catalog_number_incremental) \
        .filter(Repository.collection_full_name == name).first()
    return (catalog_numbers.prefix(session, row[0]), bool(row[1])) if row else ("", False)


def reserved_before(session: Session, name: str | None) -> frozenset[str]:
    """``catalog_numbers.reserved_before`` of the collection ``name``."""
    return catalog_numbers.reserved_before(session, session.query(Repository.namespace_id).filter(
        Repository.collection_full_name == name).scalar())


def prefix_as_default(session: Session, repo_id: int) -> str | None:
    """The prefix a collection gets when it becomes the own one, because it has none; else None."""
    r = session.get(Repository, repo_id)
    return f"{r.collection_code}-" if r is not None and not catalog_numbers.prefix(session, r.namespace_id) else None


def _namespace_of(session: Session, r: Repository) -> Namespace:
    """Read anew: a trigger gives the own collection its prefix (migration 0093)."""
    return session.get(Namespace, catalog_numbers.namespace_id(session, r.id), populate_existing=True)


def _check_own_prefix(prefix: str | None) -> None:
    """The identifiers that are reserved for labels are made of it and a number, which are told apart again on the label."""
    if not prefix:
        raise ValueError("Your own collection needs a catalog number prefix, e.g. “JJPC-”: its reserved identifiers begin "
                         "with it.")
    if prefix[-1].isdigit():
        raise ValueError(f"The prefix of your own collection cannot end with a digit: behind “{prefix}”, nobody can tell "
                         "where the number begins. Add a separator, e.g. a hyphen.")


def _set_prefix(session: Session, r: Repository, prefix: str | None) -> None:
    """For new numbers only, those there are stay. Collections that share a namespace share its prefix."""
    namespace, prefix = _namespace_of(session, r), _clean_prefix(prefix)
    if prefix != namespace.catalog_number_prefix:
        if session.query(Repository.id).filter_by(namespace_id=namespace.id, is_default=1).first():
            _check_own_prefix(prefix)
        namespace.catalog_number_prefix = prefix
        namespace.updated_at = _utcnow()


def same_prefix(session: Session, prefix: str, repo_id: int | None, joins: int | None = None) -> list[str]:
    """Other collections whose numbers begin alike, but in a namespace of their own: both can have the same number.
    ``joins``: the namespace a new collection is to have."""
    prefix = (_clean_prefix(prefix) or "").casefold()
    mine = catalog_numbers.namespace_id(session, repo_id) if repo_id is not None else joins
    return [r.collection_full_name for r in list_repositories(session)
            if prefix and r.id != repo_id and r.namespace_id != mine
            and catalog_numbers.prefix(session, r.namespace_id).casefold() == prefix]


def create_repository(
    session: Session,
    *,
    collection_full_name: str,
    collection_code: str | None = None,
    institution_code: str | None = None,
    institution_full_name: str | None = None,
    taxonworks_institution_id: int | None = None,
    taxonworks_collection_id: int | None = None,
    person_id: int | None = None,
    catalog_number_prefix: str | None = None,
    catalog_number_incremental: bool = False,
    namespace_id: int | None = None,
) -> Repository:
    """``namespace_id``: to take its numbers from a series that is there; else it gets a namespace of its own."""
    code, name = _clean_identity(session, collection_code, collection_full_name)
    now = _utcnow()                                     # the same for both: ``delete_repository`` goes by it
    if namespace_id is None:
        own = Namespace(name=catalog_numbers.name_of_new(session, code, name), created_at=now, updated_at=now)
        session.add(own)
        session.flush()
        namespace_id = own.id
    elif (space := session.get(Namespace, namespace_id)) is None:
        raise ValueError("The namespace is no longer there. Choose another one.")
    elif session.query(Repository.id).filter_by(namespace_id=namespace_id, is_default=1).first():
        raise ValueError("The numbers of your own collection come from its reserved identifiers. Another collection cannot "
                         "take its numbers from there.")
    elif (fixed := catalog_numbers.fixed_prefix(session, namespace_id)) is not None \
            and fixed != (_clean_prefix(catalog_number_prefix) or ""):
        raise ValueError(f"The collections of the namespace “{space.name}” have " +
                         (f"the prefix “{fixed.strip()}”" if fixed else "no prefix") + ", so this one has to have the same.")
    r = Repository(
        namespace_id=namespace_id,
        collection_code=code,
        collection_full_name=name,
        institution_code=(institution_code or "").strip() or None,
        institution_full_name=(institution_full_name or "").strip() or None,
        taxonworks_institution_id=taxonworks_institution_id,
        taxonworks_collection_id=taxonworks_collection_id,
        person_id=person_id,
        catalog_number_incremental=int(catalog_number_incremental),
        created_at=now,
        updated_at=now,
    )
    session.add(r)
    session.flush()
    _set_prefix(session, r, catalog_number_prefix)
    session.flush()
    return r


def update_repository(
    session: Session,
    repo_id: int,
    *,
    collection_full_name: str,
    collection_code: str | None = None,
    institution_code: str | None = None,
    institution_full_name: str | None = None,
    taxonworks_institution_id: int | None = None,
    taxonworks_collection_id: int | None = None,
    person_id: int | None = None,
    catalog_number_prefix: str | None = None,
    catalog_number_incremental: bool = False,
) -> Repository:
    r = session.get(Repository, repo_id)
    if r is None:
        raise ValueError(f"Repository {repo_id} not found")
    code, name = _clean_identity(session, collection_code, collection_full_name,
                                 exclude_id=repo_id)
    if code is None and r.is_default:
        raise ValueError(
            "Your own collection needs a collectionCode.")
    r.collection_code = code
    r.collection_full_name = name
    r.institution_code = (institution_code or "").strip() or None
    r.institution_full_name = (institution_full_name or "").strip() or None
    r.taxonworks_institution_id = taxonworks_institution_id
    r.taxonworks_collection_id = taxonworks_collection_id
    r.person_id = person_id
    _set_prefix(session, r, catalog_number_prefix)
    r.catalog_number_incremental = int(catalog_number_incremental)
    r.updated_at = _utcnow()
    session.flush()
    return r


def delete_repository(session: Session, repo_id: int) -> None:
    """Delete a collection. Blocked while any specimen still belongs to it (#72).

    The ``collection_object.repository_id`` FK is ON DELETE RESTRICT, so the DB
    blocks this anyway; the count check turns the raw IntegrityError into a friendly
    message (mirrors persons.delete_person / vocab.Vocabulary.delete).
    """
    r = session.get(Repository, repo_id)
    if r is None:
        return
    n = (
        session.query(CollectionObject)
        .filter(CollectionObject.repository_id == repo_id)
        .count()
    )
    if n:
        raise ValueError(
            f"Cannot delete collection {display_label(r)!r}: {n} collection object(s) still "
            f"belong to it. Reassign them to another collection first."
        )
    if n := session.query(Loan).filter(Loan.repository_id == repo_id).count():
        raise ValueError(f"Cannot delete collection {display_label(r)!r}: {n} loan(s) name it.")
    if n := session.query(CatalogNumber).filter(CatalogNumber.repository_id == repo_id).count():
        raise ValueError(f"Cannot delete collection {display_label(r)!r}: it has given {n} catalog number(s), "
                         f"which stay used.")
    stored_filters.before_delete(session, "repository", r.id, display_label(r))
    namespace, made = session.get(Namespace, catalog_numbers.namespace_id(session, r.id)), r.created_at
    called = {r.collection_code, r.collection_full_name, f"{r.collection_full_name} (numbers)"}
    session.delete(r)
    session.flush()
    # The namespace made with it goes, too; that of an older collection was made later (0091) and has its name. One that was
    # there before, holds numbers or has another collection stays.
    if (namespace.created_at == made or namespace.created_at > made and namespace.name in called) \
            and not session.query(CatalogNumber.id).filter_by(namespace_id=namespace.id).first() \
            and not session.query(Repository.id).filter_by(namespace_id=namespace.id).first():
        session.delete(namespace)
        session.flush()


def id_by_name(session: Session, name: str | None) -> int | None:
    """The id of the collection with exactly this name, None if there is none."""
    return session.query(Repository.id).filter(
        Repository.collection_full_name == name).scalar()


def get_or_create_by_name(session: Session, name: str) -> Repository:
    """The collection named ``name``, creating a name-only row if there is none.

    The save-time seam for the collection picker's ``✚ add`` (mirrors person / vocab
    ``commit(session)``): a foreign collection is identified by its name, and its codes
    — if it has any — are added later in Controlled Vocabularies. Nothing is guessed:
    a new row gets no code. A blank name is refused loudly.
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("A collection name is required.")
    r = (
        session.query(Repository)
        .filter(Repository.collection_full_name == name)
        .one_or_none()
    )
    if r is None:
        r = create_repository(session, collection_full_name=name)
    return r


def count_without_catalog_number(session: Session, repo_id: int) -> int:
    """How many specimens of this collection have no catalog number."""
    return (
        session.query(CollectionObject)
        .filter(CollectionObject.repository_id == repo_id,
                CollectionObject.catalog_number.is_(None))
        .count()
    )


def get_default(session: Session) -> Repository | None:
    """The repository flagged as the user's default/home collection, or None (#83).

    The default lives on the vocab (``repository.is_default``), not as a code string in
    config.json — so digitize derives both the catalog-number prefix and ``repository_id``
    from one chosen row, and there is no string to silently stub a placeholder from.
    """
    return (
        session.query(Repository)
        .filter(Repository.is_default == 1)
        .one_or_none()
    )


def set_default(session: Session, repo_id: int) -> None:
    """Make ``repo_id`` the sole default collection. Clears the old default first so the
    partial-unique ``one default`` index never trips mid-statement."""
    r = session.get(Repository, repo_id)
    if r is None:
        raise ValueError(f"Repository {repo_id} not found")
    # Both are DB-enforced too (ck_repository_default_has_code and
    # trg_repository_default_requires_catalog_numbers); these say why.
    if not r.collection_code:
        raise ValueError(
            f"{r.collection_full_name!r} has no collection code, so it cannot be the "
            "default collection.")
    n = count_without_catalog_number(session, repo_id)
    if n:
        raise ValueError(
            f"{display_label(r)!r} holds {n} collection object(s) without a catalog number, so "
            "it cannot be the default collection — every collection object in your own "
            "collection must have one.")
    namespace = _namespace_of(session, r)
    if namespace.catalog_number_prefix:
        _check_own_prefix(namespace.catalog_number_prefix)
    elif sharing := [n for (n,) in session.query(Repository.collection_full_name).filter(
            Repository.namespace_id == namespace.id, Repository.id != repo_id)]:
        raise ValueError(f"Its numbers need a prefix, which would then also be that of {' and '.join(sharing)}, because they "
                         "share a namespace. Enter it at the collection first.")
    now = _utcnow()
    session.query(Repository).filter(Repository.is_default == 1).update(
        {"is_default": 0, "updated_at": now})
    session.query(Repository).filter(Repository.id == repo_id).update(
        {"is_default": 1, "updated_at": now})
    session.flush()
    session.refresh(namespace)              # without a prefix it got one from the code, by a trigger


def name_map(session: Session) -> dict[str, str]:
    """``{code or prefix: collection_full_name}`` for the label resolver: whose identifier it is, by its beginning. The
    prefix of the own collection counts most; one that two others have names nobody."""
    names: dict[str, str] = {}
    found = session.query(Repository, Namespace.catalog_number_prefix).join(
        Namespace, Namespace.id == Repository.namespace_id).order_by(Repository.is_default).all()
    begins = [p for r, p in found if p and not r.is_default]
    for r, p in found:
        if r.collection_code:
            names[r.collection_code] = r.collection_full_name
    for r, p in found:
        if p and (r.is_default or begins.count(p) == 1):
            names[p] = r.collection_full_name
    return names
