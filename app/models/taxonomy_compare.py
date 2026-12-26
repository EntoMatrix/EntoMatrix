"""The health checks of the taxonomy (#185): the last comparison with TaxonWorks and what it
found, and the identifications that stay under an older name.

DDL (STRICT): migrations 0081, 0083. Rules: ``app/services/tw_taxonomy_compare.py``,
``app/services/taxonomy_health.py``.
"""
from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, TimestampMixin


class TaxonomyCompare(Base):
    """One row at most: when, with which server, and how many names were compared."""
    __tablename__ = "taxonomy_compare"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    compared_at: Mapped[str] = mapped_column(String, nullable=False)
    host: Mapped[str] = mapped_column(String, nullable=False)
    name_count: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (CheckConstraint("id = 1", name="ck_taxonomy_compare_one_row"),)


class TaxonomyFinding(Base, TimestampMixin):
    """What TaxonWorks says differently about one name. ``signature`` is that statement in
    short: a decision to keep one's own (``kept``) holds as long as it stays the same."""
    __tablename__ = "taxonomy_finding"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    taxon_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("taxon.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    signature: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[str] = mapped_column(String, nullable=False)       # JSON
    kept: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    taxon: Mapped["Taxon"] = relationship("Taxon")                     # noqa: F821

    __table_args__ = (
        UniqueConstraint("taxon_id", "kind", name="uq_taxonomy_finding"),
        CheckConstraint("kind IN ('synonymy', 'classification', 'unknown')",
                        name="ck_taxonomy_finding_kind"),
        CheckConstraint("kept IN (0, 1)", name="ck_taxonomy_finding_kept"),
    )


class IdentificationKept(Base, TimestampMixin):
    """This specimen stays under this name although it is invalid. Holds for this pair of names."""
    __tablename__ = "identification_kept"

    collection_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("collection_object.id", ondelete="CASCADE"), primary_key=True)
    taxon_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("taxon.id", ondelete="CASCADE"), nullable=False)
    valid_taxon_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("taxon.id", ondelete="CASCADE"), nullable=False)
