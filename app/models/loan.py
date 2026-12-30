"""Loans (#186): specimens that are away for a while, outgoing or incoming.

DDL (STRICT, CHECKs, triggers): migration 0080. Rules: ``app/services/loans.py``.
"""
from __future__ import annotations

from typing import List, Optional

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, TimestampMixin

_DAY = "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"


def _day_check(column: str, name: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IS NULL OR {column} GLOB {_DAY}", name=name)


class Loan(Base, TimestampMixin):
    __tablename__ = "loan"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    direction: Mapped[str] = mapped_column(String, nullable=False)      # out | in, never changes
    # The other side. out: a person, a collection or both; in: always a collection, whose
    # specimens these are, and perhaps a contact person.
    repository_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("repository.id", ondelete="RESTRICT"))
    person_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("person.id", ondelete="RESTRICT"))
    reference_number: Mapped[Optional[str]] = mapped_column(String)
    purpose: Mapped[Optional[str]] = mapped_column(String)
    date_start: Mapped[Optional[str]] = mapped_column(String)           # sent | received
    date_due: Mapped[Optional[str]] = mapped_column(String)
    # Only in: the day everything went back. An outgoing loan's return follows its specimens.
    date_returned: Mapped[Optional[str]] = mapped_column(String)
    remarks: Mapped[Optional[str]] = mapped_column(String)

    repository: Mapped[Optional["Repository"]] = relationship("Repository")
    person: Mapped[Optional["Person"]] = relationship("Person")
    contents: Mapped[List["LoanContent"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="LoanContent.id")
    specimens: Mapped[List["LoanSpecimen"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="LoanSpecimen.id")
    documents: Mapped[List["LoanDocument"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="LoanDocument.id")

    __table_args__ = (
        CheckConstraint("direction IN ('out', 'in')", name="ck_loan_direction"),
        _day_check("date_start", "ck_loan_date_start"),
        _day_check("date_due", "ck_loan_date_due"),
        _day_check("date_returned", "ck_loan_date_returned"),
        CheckConstraint("repository_id IS NOT NULL OR person_id IS NOT NULL",
                        name="ck_loan_has_partner"),
        CheckConstraint("direction = 'out' OR repository_id IS NOT NULL",
                        name="ck_loan_in_has_collection"),
        CheckConstraint("direction = 'in' OR date_returned IS NULL", name="ck_loan_in_only"),
        CheckConstraint("date_start IS NULL OR date_due IS NULL OR date_start <= date_due",
                        name="ck_loan_dates_in_order"),
    )


class LoanContent(Base, TimestampMixin):
    """Only in: one line of what arrived, how many (individuals) and what they are."""
    __tablename__ = "loan_content"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    loan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("loan.id", ondelete="CASCADE"), nullable=False)
    specimen_count: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String)
    __table_args__ = (
        CheckConstraint("specimen_count > 0", name="ck_loan_content_count"),
        Index("ix_loan_content_loan", "loan_id"),
    )


class LoanSpecimen(Base, TimestampMixin):
    """One specimen of a loan; ``date_returned`` is NULL while it is away."""
    __tablename__ = "loan_specimen"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    loan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("loan.id", ondelete="CASCADE"), nullable=False)
    collection_object_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("collection_object.id", ondelete="CASCADE"), nullable=False)
    date_returned: Mapped[Optional[str]] = mapped_column(String)
    __table_args__ = (
        _day_check("date_returned", "ck_loan_specimen_date_returned"),
        UniqueConstraint("loan_id", "collection_object_id", name="uq_loan_specimen"),
        Index("ix_loan_specimen_co", "collection_object_id"),
    )


class LoanDocument(Base, TimestampMixin):
    __tablename__ = "loan_document"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    loan_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("loan.id", ondelete="CASCADE"), nullable=False)
    media_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("media.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String)
    media: Mapped["Media"] = relationship("Media")
    __table_args__ = (UniqueConstraint("loan_id", "media_id", name="uq_loan_document"),)
