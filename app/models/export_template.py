from __future__ import annotations
from sqlalchemy import CheckConstraint, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin


class ExportTemplate(Base, TimestampMixin):
    """The columns and media of an export under a name (migration 0087, docs/export.md).

    ``payload``: ``{"header": …, "columns": [{"field", "alias", "name"?}], "media"?: {"on", …}}`` as JSON. In the
    database, like `saved_search`, because it names data attributes, which are rows of it.
    """

    __tablename__ = "export_template"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True)
    name:       Mapped[str] = mapped_column(String, nullable=False)
    payload:    Mapped[str] = mapped_column(String, nullable=False)
    is_default: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    __table_args__ = (
        UniqueConstraint("name", name="uq_export_template_name"),
        CheckConstraint("is_default IN (0, 1)", name="ck_export_template_is_default"),
        Index("uq_export_template_one_default", "is_default",
              unique=True, sqlite_where=text("is_default = 1")),
    )


class FileNameTemplate(Base, TimestampMixin):
    """How exported pictures and files are named, under a name (migration 0090, docs/export.md).
    ``payload``: `file_names.Names` as JSON."""

    __tablename__ = "file_name_template"

    id:         Mapped[int] = mapped_column(Integer, primary_key=True)
    name:       Mapped[str] = mapped_column(String, nullable=False)
    payload:    Mapped[str] = mapped_column(String, nullable=False)
    is_default: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    __table_args__ = (
        UniqueConstraint("name", name="uq_file_name_template_name"),
        CheckConstraint("is_default IN (0, 1)", name="ck_file_name_template_is_default"),
        Index("uq_file_name_template_one_default", "is_default",
              unique=True, sqlite_where=text("is_default = 1")),
    )
