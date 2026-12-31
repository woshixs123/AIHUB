"""标注数据（对齐 CVAT LabeledShape / LabeledImage / Annotation）。"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class LabeledShape(Base):
    """归一化标注对象（box/polygon/polyline/points/ellipse/mask，skeleton）。"""

    __tablename__ = "labeled_shapes"
    __table_args__ = (
        CheckConstraint(
            "type IN ('rectangle', 'polygon', 'polyline', 'points', 'ellipse', 'mask', 'skeleton')",
            name="ck_shapes_type",
        ),
        CheckConstraint(
            "source IN ('manual', 'auto', 'semi-auto', 'file', 'consensus')",
            name="ck_shapes_source",
        ),
        Index("uq_shape_point", "parent_id", "label_id", unique=True),
        Index("idx_shapes_job_frame", "job_id", "frame"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    label_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("labels.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    frame: Mapped[int] = mapped_column(Integer, nullable=False)
    group_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )
    points: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    occluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    outside: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    z_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rotation: Mapped[float] = mapped_column(Float, nullable=False, default=0, server_default="0")
    score: Mapped[float] = mapped_column(Float, nullable=False, default=1, server_default="1")
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("labeled_shapes.id", ondelete="CASCADE")
    )


class LabeledTag(Base):
    """图级标签（对齐 CVAT LabeledImage）。"""

    __tablename__ = "labeled_tags"
    __table_args__ = (
        CheckConstraint(
            "source IN ('manual', 'auto', 'semi-auto', 'file', 'consensus')",
            name="ck_tags_source",
        ),
        Index("idx_tags_job_frame", "job_id", "frame"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    label_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("labels.id", ondelete="CASCADE"), nullable=False
    )
    frame: Mapped[int] = mapped_column(Integer, nullable=False)
    group_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")


class AnnotationSnapshot(Base):
    """作业标注快照（版本化，用于撤销/历史/导出）。"""

    __tablename__ = "annotation_snapshots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")


class Issue(Base, TimestampMixin):
    """质检问题（对齐 CVAT Issue）。"""

    __tablename__ = "issues"
    __table_args__ = (Index("idx_issues_job", "job_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    frame: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class Comment(Base, TimestampMixin):
    """问题评论（对齐 CVAT Comment）。"""

    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    issue_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("issues.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    message: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
