"""标签树（对齐 CVAT Label / AttributeSpec，图片版去 skeleton）。"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Label(Base):
    __tablename__ = "labels"
    __table_args__ = (
        CheckConstraint(
            "type IN ('any', 'rectangle', 'polygon', 'polyline', 'points', 'ellipse', 'mask', 'tag')",
            name="ck_labels_type",
        ),
        CheckConstraint(
            "project_id IS NOT NULL OR task_id IS NOT NULL", name="ck_labels_target"
        ),
        # 部分唯一索引（对齐 CVAT Label 约束）
        Index(
            "uq_labels_project_name",
            "project_id",
            "name",
            unique=True,
            postgresql_where=(
                "task_id IS NULL AND parent_id IS NULL AND project_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_labels_task_name",
            "task_id",
            "name",
            unique=True,
            postgresql_where=(
                "project_id IS NULL AND parent_id IS NULL AND task_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_labels_project_name_parent",
            "project_id",
            "name",
            "parent_id",
            unique=True,
            postgresql_where=("task_id IS NULL AND project_id IS NOT NULL"),
        ),
        Index(
            "uq_labels_task_name_parent",
            "task_id",
            "name",
            "parent_id",
            unique=True,
            postgresql_where=("project_id IS NULL AND task_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    task_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tasks.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    color: Mapped[str] = mapped_column(String(8), nullable=False, default="", server_default="")
    type: Mapped[str] = mapped_column(String(16), nullable=False, default="any", server_default="any")
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("labels.id", ondelete="CASCADE")
    )

    attributes: Mapped[list[AttributeSpec]] = relationship(
        back_populates="label", cascade="all, delete-orphan"
    )


class AttributeSpec(Base):
    __tablename__ = "attribute_specs"
    __table_args__ = (
        CheckConstraint(
            "input_type IN ('checkbox', 'radio', 'number', 'text', 'select')",
            name="ck_attribute_specs_input_type",
        ),
        UniqueConstraint("label_id", "name", name="uq_attribute_specs_label_name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    label_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("labels.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[Label] = relationship(back_populates="attributes")
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    mutable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    input_type: Mapped[str] = mapped_column(String(16), nullable=False)
    default_value: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=""
    )
    values: Mapped[str] = mapped_column(
        String(4096), nullable=False, default="", server_default=""
    )
