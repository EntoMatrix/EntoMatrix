"""Catalog numbers in their namespaces (user, 2026-12-28; docs/data_model.md "Catalog numbers").

``collection_object.catalog_number`` is the number an object goes by. ``catalog_number`` rows are all numbers it has had.
For an export the one from the namespace of its collection is catalogNumber, the others are otherCatalogNumbers.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CatalogNumber, CollectionObject, LabelCode, Namespace, Repository
from app.models.base import _utcnow

SEPARATOR = " | "


def namespace_id(session: Session, repository_id: int) -> int:
    # Read anew: a trigger sets it, so the object in the session may not know it yet.
    return session.scalar(select(Repository.namespace_id).where(Repository.id == repository_id))


def prefix(session: Session, namespace: int | None, repository_id: int | None = None) -> str:
    """What every new number begins with, "" if nothing. In the own collection: its code, from which the identifiers are
    reserved; another collection that shares its namespace has a prefix of its own. Without ``repository_id``: of whichever
    collection has the namespace; "" if the own one shares it, for then its numbers may begin either way."""
    there = session.query(Repository).filter_by(namespace_id=namespace).all() if namespace is not None else []
    asked = [r for r in there if r.id == repository_id] or there
    if len(asked) == 1 and asked[0].is_default:
        return f"{asked[0].collection_code}-"
    if any(r.is_default for r in asked):
        return ""
    return session.scalar(select(Namespace.catalog_number_prefix).where(Namespace.id == namespace)) or ""


def without_prefix(prefix: str, typed: str | None) -> str:
    """What was typed behind the prefix. Pasted with it, in whatever case, it does not get it twice. Not
    cut: behind "20", a number may well begin with 20 itself; behind "NHM", "NHMW 5" is not the prefix."""
    typed = (typed or "").strip()
    if not prefix or prefix[-1].isdigit() or (prefix[-1].isalpha() and typed[len(prefix):][:1].isalpha()):
        return typed
    if (typed.casefold() + " ").startswith(prefix.casefold()):                  # " ": one that is only the prefix "NHMW "
        typed = typed[len(prefix):]
    return "" if typed.casefold() == prefix.strip().casefold() else typed.strip()


def full(prefix: str, typed: str | None) -> str:
    """The number; "" if there is nothing behind the prefix."""
    rest = without_prefix(prefix, typed)
    return prefix + rest if rest else ""


def prefix_missing(session: Session, namespace: int, number: str) -> str | None:
    """Why a new number cannot be written like that, None if it can (trg_catalog_number_prefix). The own collection's come
    from its reserved identifiers."""
    if session.query(Repository.id).filter_by(namespace_id=namespace, is_default=1).first():
        return None
    row = session.get(Namespace, namespace)
    begins = row.catalog_number_prefix if row is not None else None
    if not begins or (number.startswith(begins) and number[len(begins):].strip()):
        return None
    return f"{number} does not begin with {begins.strip()}, as every number of {row.name} does" if not number.startswith(begins) \
        else f"{number} is only the prefix of the numbers of {row.name}"


def collections_of(session: Session) -> dict[str, str]:
    """Name of a namespace → the collections whose numbers are in it ("A | B"). Not one that is called like its only
    collection, nor one without any."""
    found: dict[str, list[str]] = {}
    for name, collection in session.query(Namespace.name, Repository.collection_full_name).join(
            Repository, Repository.namespace_id == Namespace.id).order_by(Repository.collection_full_name):
        found.setdefault(name, []).append(collection)
    return {name: SEPARATOR.join(names) for name, names in found.items() if names != [name]}


def name_of_new(session: Session, code: str | None, collection: str | None) -> str:
    """What the namespace of a new collection is called: like its code, else its name. One that is there already is never
    taken over unasked (user, 2026-12-28), so "(numbers)" is added then."""
    code, collection = (code or "").strip(), (collection or "").strip()
    taken = {n for (n,) in session.query(Namespace.name)}
    name, i = code or collection, 1
    while name in taken:
        name, i = f"{collection} (numbers{f' {i}' if i > 1 else ''})", i + 1
    return name


def fixed_prefix(session: Session, namespace: int) -> str | None:
    """The prefix a collection has to take over if it joins this namespace, "" if none; None: nobody else goes by it."""
    if not session.query(Repository.id).filter_by(namespace_id=namespace, is_default=0).first():
        return None
    return session.get(Namespace, namespace).catalog_number_prefix or ""


def overview(session: Session) -> dict[int, dict[str, str]]:
    """Of every namespace: the ``collections`` whose numbers are in it ("A | B", "" if none) and the ``prefix`` of new ones
    (two, if the own collection shares it with another)."""
    found = {n.id: ([], [n.catalog_number_prefix] if n.catalog_number_prefix else []) for n in session.query(Namespace)}
    for r in session.query(Repository).order_by(Repository.collection_full_name):
        collections, prefixes = found[r.namespace_id]
        collections.append(r.collection_full_name)
        begins = prefix(session, r.namespace_id, r.id)
        if r.is_default and len(collections) == 1 and session.query(Repository.id).filter_by(namespace_id=r.namespace_id).count() == 1:
            prefixes.clear()                                                    # its own code alone counts
        if begins and begins not in prefixes:
            prefixes.append(begins)
    return {i: {"collections": SEPARATOR.join(c), "prefix": SEPARATOR.join(p)} for i, (c, p) in found.items()}


def of(session: Session, co_id: int) -> list[CatalogNumber]:
    """All numbers of an object, the first given first."""
    return session.query(CatalogNumber).filter_by(collection_object_id=co_id).order_by(CatalogNumber.id).all()


def having(condition):
    """SQL: collection objects one of whose numbers, in whatever namespace, meets ``condition`` on ``CatalogNumber.number``."""
    return CollectionObject.id.in_(select(CatalogNumber.collection_object_id).where(
        CatalogNumber.collection_object_id.is_not(None), condition))


def exported(co: CollectionObject) -> tuple[str | None, str | None]:
    """(catalogNumber, otherCatalogNumbers) of the object where it is now."""
    now = goes_by(co)
    here = now if now is not None and now.namespace_id == co.repository.namespace_id else None
    others = [r.number for r in co.catalog_numbers if r is not here] + [t for t in [co.other_catalog_numbers] if t]
    return here.number if here else None, SEPARATOR.join(others) or None


def goes_by(co: CollectionObject) -> CatalogNumber | None:
    """The row of the number the object goes by."""
    same = [r for r in co.catalog_numbers if r.number == co.catalog_number]
    return next((r for r in same if r.namespace_id == co.repository.namespace_id), same[0] if same else None)


def number_there(co: CollectionObject) -> dict[int, str]:
    """Namespace → the number the object goes by, or would go by, in a collection with that namespace. Not that of its
    collection if it goes by another one, which happens when namespaces are merged: then the form offers to choose."""
    now = goes_by(co)
    there = {r.namespace_id: r.number for r in reversed(co.catalog_numbers) if r.namespace_id != co.repository.namespace_id}
    if now is not None:
        there[now.namespace_id] = now.number
    return there


def first_given(co: CollectionObject) -> CatalogNumber | None:
    """The first number given in the app. The occurrenceID is made from it, so it stays when the object moves on."""
    return next((r for r in co.catalog_numbers if r.repository_id is not None), None)


def why_not(session: Session, repository_id: int, number: str, exclude_id: int | None = None) -> str | None:
    """Why this collection cannot give ``number`` to (another) object, None if it can."""
    with session.no_autoflush:
        used = session.query(CatalogNumber).filter_by(
            namespace_id=namespace_id(session, repository_id), number=number).first()
        if used is not None and (exclude_id is None or used.collection_object_id != exclude_id):
            if used.collection_object_id is None:
                return f"{number} belonged to a collection object that was deleted"
            there = session.get(CollectionObject, used.collection_object_id).repository
            if there.id != repository_id:
                return f"{number} belongs to a collection object in {there.collection_full_name}"
            return f"{number} already exists in this collection"
        # Another object that goes by the same number of another namespace: the table allows it only once.
        if session.query(CollectionObject.id).filter(
                CollectionObject.repository_id == repository_id, CollectionObject.catalog_number == number,
                CollectionObject.id.is_not(exclude_id)).first():
            return f"{number} already exists in this collection"
        # Printed perhaps, for an object of the own collection: whoever shares its namespace cannot use it up.
        own = session.query(Repository).filter_by(is_default=1, namespace_id=namespace_id(session, repository_id)).first()
        if used is None and own is not None and own.id != repository_id \
                and session.query(LabelCode.id).filter_by(code=number, status="reserved").first():
            return f"{number} is a reserved identifier of {own.collection_full_name}"
    return None


def number_in(session: Session, co: CollectionObject, repository_id: int, new: str | None = None) -> str | None:
    """The number the object goes by in a collection, maybe the one it is in: ``new``, else, if it moves, the one it has
    from there, else the one it has. Raises if the number cannot be used."""
    stays = repository_id == co.repository_id
    there = [r.number for r in of(session, co.id) if r.namespace_id == namespace_id(session, repository_id)]
    if new and there and new not in there or new and co.catalog_number in there and new != co.catalog_number:
        has = co.catalog_number if co.catalog_number in there else " and ".join(there)
        raise ValueError(f"It has the number {has} in this collection already. A catalog number is never exchanged.")
    if new and new != co.catalog_number and new not in there \
            and (why := prefix_missing(session, namespace_id(session, repository_id), new)):
        raise ValueError(f"{why}.")
    number = new or (there[0] if there and not stays and co.catalog_number not in there else co.catalog_number)
    if number and (number != co.catalog_number or not stays) and (why := why_not(session, repository_id, number, co.id)):
        raise ValueError(f"{why}. A catalog number is never used twice.")
    return number


def place(session: Session, co: CollectionObject, repository_id: int, new: str | None = None) -> None:
    """Put the object into the collection, under the right number. The caller flushes."""
    number = number_in(session, co, repository_id, new)
    co.repository_id, co.catalog_number = repository_id, number
    rows = of(session, co.id) if number else []
    if rows and all(r.repository_id is None for r in rows):         # entered by hand, now the first one given
        for r in rows:
            if r.number == number and r.namespace_id == namespace_id(session, repository_id):
                r.repository_id = repository_id


def why_not_other(session: Session, namespace: int, number: str, *, co_id: int | None = None,
                  repository_id: int | None = None) -> str | None:
    """Why ``number`` cannot be entered by hand as another number, None if it can. ``co_id``: the object, None for a new one;
    ``repository_id``: the collection it is in, or is about to be put into."""
    with session.no_autoflush:
        if used := session.query(CatalogNumber).filter_by(namespace_id=namespace, number=number).first():
            name = session.get(Namespace, namespace).name
            holder = session.get(CollectionObject, used.collection_object_id or 0)
            if holder is None:
                who = "by a collection object that was deleted"
            elif holder.id == co_id:
                who = "by this collection object"
            else:
                who = f"by collection object #{holder.id}"
                if holder.catalog_number not in (number, None):
                    who += f", {holder.catalog_number}"
            return f"{number} is used in the namespace {name} already, {who}"
        if repository_id is not None and namespace == namespace_id(session, repository_id) and not (co_id and any(
                r.namespace_id == namespace for r in of(session, co_id))):
            # It would be its catalogNumber in every export, while the app goes on calling it something else.
            return f"{number} is a number of the collection it is in. Enter it as catalogNumber"
        return prefix_missing(session, namespace, number)


def add_other(session: Session, co_id: int, namespace: int, number: str) -> CatalogNumber:
    """A number the object had elsewhere. Which one it goes by does not change."""
    number = number.strip()
    if why := why_not_other(session, namespace, number, co_id=co_id,
                            repository_id=session.get(CollectionObject, co_id).repository_id):
        raise ValueError(f"{why}.")
    row = CatalogNumber(namespace_id=namespace, number=number, collection_object_id=co_id,
                        created_at=_utcnow(), updated_at=_utcnow())
    session.add(row)
    session.flush()
    return row


def remove_other(session: Session, row_id: int) -> None:
    """Only one that was entered by hand and that the object does not go by."""
    row = session.get(CatalogNumber, row_id)
    if row is None:
        return
    co = session.get(CollectionObject, row.collection_object_id) if row.collection_object_id else None
    if row.repository_id is not None or (co is not None and co.catalog_number == row.number):
        raise ValueError(f"{row.number} was given in the app and stays used.")
    session.delete(row)
    session.flush()
