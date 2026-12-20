"""项目 / 任务 / 作业（对齐 CVAT Project / Task(+Data) / Job(+Segment)）。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.user import User


class Project(Base, TimestampMixin):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint(
            "status IN ('annotation', 'validation', 'completed')", name="ck_projects_status"
        ),
        Index("idx_projects_assignee", "assignee_id"),
        Index("ix_projects_name_trgm", "name", postgresql_using="gin",
              postgresql_ops={"name": "gin_trgm_ops"}),
        Index("idx_projects_owner", "owner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    assignee_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    assignee_updated_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bug_tracker: Mapped[str] = mapped_column(String(2000), nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="annotation", server_default="annotation"
    )

    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])


class Task(Base, TimestampMixin):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('annotation', 'validation', 'completed')", name="ck_tasks_status"
        ),
        CheckConstraint(
            "sorting_method IN ('lexicographical', 'natural', 'predefined', 'random')",
            name="ck_tasks_sorting_method",
        ),
        Index("idx_tasks_project", "project_id"),
        Index("idx_tasks_assignee", "assignee_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    assignee_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="annotation", server_default="annotation"
    )
    subset: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    segment_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    data_chunk_size: Mapped[int] = mapped_column(Integer, server_default="36")
    chunks_updated_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    frame_filter: Mapped[str] = mapped_column(String(32), server_default="")
    use_cache: Mapped[bool] = mapped_column(Boolean, server_default="true")
    overlap: Mapped[int | None] = mapped_column(Integer)
    image_quality: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=50, server_default="50"
    )
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    stop_frame: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    sorting_method: Mapped[str] = mapped_column(
        String(16), nullable=False, default="lexicographical", server_default="lexicographical"
    )
    # 删除帧（对齐 CVAT engine.Data.deleted_frames）。只隐藏、不删原始图片；
    # PATCH /api/{tasks,jobs}/{id}/data/meta 写入，meta 接口原样回传。
    deleted_frames: Mapped[list[int]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    bug_tracker: Mapped[str] = mapped_column(String(2000), nullable=False, default="", server_default="")

    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])


class Job(Base, TimestampMixin):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('annotation', 'validation', 'acceptance')", name="ck_jobs_stage"
        ),
        CheckConstraint(
            "state IN ('new', 'in progress', 'completed', 'rejected')", name="ck_jobs_state"
        ),
        CheckConstraint("type IN ('annotation', 'ground_truth')", name="ck_jobs_type"),
        CheckConstraint("stop_frame >= start_frame", name="ck_jobs_frame_range"),
        Index("idx_jobs_task", "task_id"),
        Index("idx_jobs_assignee", "assignee_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    assignee_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    stage: Mapped[str] = mapped_column(
        String(16), nullable=False, default="annotation", server_default="annotation"
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="new", server_default="new")
    type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="annotation", server_default="annotation"
    )
    start_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    stop_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_job_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("jobs.id", ondelete="SET NULL")
    )

    assignee: Mapped[User | None] = relationship(foreign_keys=[assignee_id])
    reviewer: Mapped[User | None] = relationship(foreign_keys=[reviewer_id])
