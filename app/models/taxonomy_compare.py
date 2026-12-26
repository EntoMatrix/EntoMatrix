"""The last comparison of the taxonomy with TaxonWorks, and what it found (#185).

DDL (STRICT): migration 0081. Rules: ``app/services/tw_taxonomy_compare.py``.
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
