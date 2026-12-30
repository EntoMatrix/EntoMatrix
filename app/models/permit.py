"""Permits & projects (#180): a named set of specimens with conditions, limits, documents.

Only the conditions and the user's own decisions are stored; see ``app/services/permits.py``
for what a permit covers. DDL (STRICT, CHECKs, triggers): migrations 0078, 0079, 0084.
"""
from __future__ import annotations

from typing import List, Optional

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, TimestampMixin

_DAY = "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"


def _permit_fk() -> Mapped[int]:
    return mapped_column(Integer, ForeignKey("permit.id", ondelete="CASCADE"), nullable=False)


class Permit(Base, TimestampMixin):
    __tablename__ = "permit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    # permit | project. NULL only in entries from before 0079, until the user has said.
    kind: Mapped[Optional[str]] = mapped_column(String)
    type: Mapped[Optional[str]] = mapped_column(String)              # of a permit; free text
    reference_number: Mapped[Optional[str]] = mapped_column(String)
    issued_by: Mapped[Optional[str]] = mapped_column(String)
    mode: Mapped[str] = mapped_column(String, nullable=False)        # auto | manual
    date_from: Mapped[Optional[str]] = mapped_column(String)
    date_to: Mapped[Optional[str]] = mapped_column(String)
    area_wkt: Mapped[Optional[str]] = mapped_column(String)          # WGS 84, lon lat
    area_name: Mapped[Optional[str]] = mapped_column(String)         # the region, or the file
    # Whose boundary, of when, under which licence; NULL for a file or pasted text.
    area_source: Mapped[Optional[str]] = mapped_column(String)
    remarks: Mapped[Optional[str]] = mapped_column(String)
    # Finds by this filter of Explore instead of its own (JSON, `permits.ExploreFilter`).
    explore_filter: Mapped[Optional[str]] = mapped_column(String)

    people: Mapped[List["PermitPerson"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="PermitPerson.id")
    taxa: Mapped[List["PermitTaxon"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="PermitTaxon.id")
    decisions: Mapped[List["PermitSpecimen"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True)
    field_occurrences: Mapped[List["PermitFieldOccurrence"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True)
    documents: Mapped[List["PermitDocument"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="PermitDocument.id")

    __table_args__ = (
        CheckConstraint("length(trim(title)) > 0", name="ck_permit_title_not_blank"),
        CheckConstraint("mode IN ('auto', 'manual')", name="ck_permit_mode"),
        CheckConstraint("kind IN ('permit', 'project')", name="ck_permit_kind"),
        CheckConstraint("kind <> 'project' OR (type IS NULL AND reference_number IS NULL "
                        "AND issued_by IS NULL)", name="ck_permit_project_has_no_office"),
        CheckConstraint(f"date_from IS NULL OR date_from GLOB {_DAY}", name="ck_permit_date_from"),
        CheckConstraint(f"date_to IS NULL OR date_to GLOB {_DAY}", name="ck_permit_date_to"),
        CheckConstraint("date_from IS NULL OR date_to IS NULL OR date_from <= date_to",
                        name="ck_permit_dates_in_order"),
        CheckConstraint("(area_wkt IS NULL) = (area_name IS NULL)", name="ck_permit_area_has_name"),
        CheckConstraint("explore_filter IS NULL OR json_valid(explore_filter)",
                        name="ck_permit_explore_filter_is_json"),
        CheckConstraint("area_source IS NULL OR area_wkt IS NOT NULL",
                        name="ck_permit_area_source_needs_area"),
    )


class PermitPerson(Base, TimestampMixin):
    __tablename__ = "permit_person"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    permit_id: Mapped[int] = _permit_fk()
    person_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("person.id", ondelete="RESTRICT"), nullable=False)
    person: Mapped["Person"] = relationship("Person")
    __table_args__ = (UniqueConstraint("permit_id", "person_id", name="uq_permit_person"),)


class PermitTaxon(Base, TimestampMixin):
    """``include`` with a taxon narrows the permit to it (and everything in it); ``maximum``
    limits the individuals. Without a taxon the maximum is for the whole permit."""
    __tablename__ = "permit_taxon"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    permit_id: Mapped[int] = _permit_fk()
    kind: Mapped[str] = mapped_column(String, nullable=False)        # include | except
    taxon_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("taxon.id", ondelete="RESTRICT"))
    maximum: Mapped[Optional[int]] = mapped_column(Integer)
    taxon: Mapped[Optional["Taxon"]] = relationship("Taxon")
    __table_args__ = (
        CheckConstraint("kind IN ('include', 'except')", name="ck_permit_taxon_kind"),
        CheckConstraint("maximum IS NULL OR maximum > 0", name="ck_permit_taxon_maximum"),
        CheckConstraint("taxon_id IS NOT NULL OR maximum IS NOT NULL",
                        name="ck_permit_taxon_not_empty"),
        CheckConstraint("kind = 'include' OR (taxon_id IS NOT NULL AND maximum IS NULL)",
                        name="ck_permit_taxon_except"),
    )


class PermitSpecimen(Base, TimestampMixin):
    """A decision of the user, which beats the conditions."""
    __tablename__ = "permit_specimen"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    permit_id: Mapped[int] = _permit_fk()
    collection_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("collection_object.id", ondelete="CASCADE"), nullable=False)
    decision: Mapped[str] = mapped_column(String, nullable=False)    # added | excluded
    __table_args__ = (
        CheckConstraint("decision IN ('added', 'excluded')", name="ck_permit_specimen_decision"),
        UniqueConstraint("permit_id", "collection_object_id", name="uq_permit_specimen"),
        Index("ix_permit_specimen_co", "collection_object_id"),
    )


class PermitFieldOccurrence(Base, TimestampMixin):
    """A field occurrence the user put to it. Conditions do not look for these, limits do not count them."""
    __tablename__ = "permit_field_occurrence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    permit_id: Mapped[int] = _permit_fk()
    field_occurrence_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("field_occurrence.id", ondelete="CASCADE"), nullable=False)
    __table_args__ = (UniqueConstraint("permit_id", "field_occurrence_id", name="uq_permit_field_occurrence"),
                      Index("ix_permit_field_occurrence_fo", "field_occurrence_id"))


class PermitDocument(Base, TimestampMixin):
    __tablename__ = "permit_document"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    permit_id: Mapped[int] = _permit_fk()
    media_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("media.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String)
    media: Mapped["Media"] = relationship("Media")
    __table_args__ = (UniqueConstraint("permit_id", "media_id", name="uq_permit_document"),)
