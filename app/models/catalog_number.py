from __future__ import annotations
from typing import Optional
from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base, TimestampMixin


class Namespace(Base, TimestampMixin):
    """A series of catalog numbers, as in TaxonWorks. It says who gave a number, not who holds the object (migration 0091)."""
    __tablename__ = "namespace"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    # What every new number begins with, separator included ("MHC-"); a trigger sees to it (migration 0092).
    catalog_number_prefix: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("length(trim(name)) > 0", name="ck_namespace_name_not_blank"),
        CheckConstraint("catalog_number_prefix IS NULL OR length(trim(catalog_number_prefix)) > 0",
                        name="ck_namespace_catalog_number_prefix_not_blank"),
    )


class CatalogNumber(Base, TimestampMixin):
    """Every number ever given, once per namespace. Triggers on collection_object enter the ones the app gives; only
    ``catalog_numbers.add_other`` enters one by hand. No object: it was deleted, and the number stays used."""
    __tablename__ = "catalog_number"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    namespace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("namespace.id", ondelete="RESTRICT"), nullable=False)
    number: Mapped[str] = mapped_column("dwc:catalogNumber", String, nullable=False, index=True)
    collection_object_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("collection_object.id", ondelete="SET NULL"), nullable=True, index=True)
    # The collection it was given in; none if it was entered by hand as another number of the object.
    repository_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("repository.id", ondelete="RESTRICT"), nullable=True)

    __table_args__ = (
        UniqueConstraint("namespace_id", "dwc:catalogNumber", name="uq_catalog_number"),
        CheckConstraint('length(trim("dwc:catalogNumber")) > 0', name="ck_catalog_number_not_blank"),
    )

    namespace: Mapped["Namespace"] = relationship("Namespace")
    repository: Mapped[Optional["Repository"]] = relationship("Repository")
