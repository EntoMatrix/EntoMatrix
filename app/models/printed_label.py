"""Which label was printed when, with its exact text. DDL (STRICT, CHECKs): migration 0085."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, TimestampMixin


class PrintedLabel(Base, TimestampMixin):
    __tablename__ = "printed_label"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label_type: Mapped[str] = mapped_column(String, nullable=False)
    collection_object_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("collection_object.id", ondelete="CASCADE"), nullable=True, index=True)
    label_code_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("label_code.id", ondelete="CASCADE"), nullable=True, index=True)
    collecting_event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("collecting_event.id", ondelete="CASCADE"), nullable=True, index=True)
    printed_at: Mapped[str] = mapped_column(String, nullable=False)    # local time, as on the sheet
    pdf_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    html: Mapped[str] = mapped_column(String, nullable=False)          # as printed; the code of an identifier
    edited: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # The label as the record gave it, before edits in the queue: its text, and its DataLabel or
    # DeterminationLabel as JSON.
    auto_text: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    fields: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    collection_object = relationship("CollectionObject")

    __table_args__ = (
        CheckConstraint("label_type IN ('data', 'determination', 'identifier')",
                        name="ck_printed_label_label_type"),
        CheckConstraint("edited IN (0, 1)", name="ck_printed_label_edited"),
        CheckConstraint(
            "(label_type = 'identifier' AND label_code_id IS NOT NULL"
            " AND collection_object_id IS NULL AND collecting_event_id IS NULL)"
            " OR (label_type = 'determination' AND collection_object_id IS NOT NULL"
            " AND label_code_id IS NULL AND collecting_event_id IS NULL)"
            " OR (label_type = 'data' AND label_code_id IS NULL"
            " AND (collection_object_id IS NULL) <> (collecting_event_id IS NULL))",
            name="ck_printed_label_exclusive_arc"),
    )
