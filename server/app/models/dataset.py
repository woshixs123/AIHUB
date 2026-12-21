"""数据集导出 + 训练 + 模型注册（AIHUB 扩展：YOLO 训练闭环）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Dataset(Base, TimestampMixin):
    """YOLO 数据集导出（仅 txt，不复制图片）。

    导出目录结构：labels/<name>.txt + classes.txt + data.yaml + manifest.json；
    图片不复制，data.yaml / manifest 指向系统管理的单份图片存储。
    """

    __tablename__ = "datasets"
    __table_args__ = (
        CheckConstraint("source_type IN ('project', 'task', 'job')", name="ck_datasets_source_type"),
        CheckConstraint(
            "status IN ('queued', 'running', 'finished', 'failed')", name="ck_datasets_status"
        ),
        Index("idx_datasets_source", "source_type", "source_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)  # project / task
    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purpose: Mapped[str] = mapped_column(String(16),server_default="legacy")
    request_id: Mapped[int | None] = mapped_column(BigInteger)
    archive_path: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    split: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    export_dir: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )  # 输出目录（labels/ classes.txt data.yaml manifest.json）
    classes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    image_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default="queued"
    )
    message: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


class TrainingRun(Base, TimestampMixin):
    """YOLO 训练作业。"""

    __tablename__ = "training_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'finished', 'failed')", name="ck_training_status"
        ),
        Index("idx_training_dataset", "dataset_id"),
        Index("idx_training_owner", "owner_id"),
        Index("idx_training_project", "project_id"),
        Index(
            "uq_training_project_active",
            "project_id",
            unique=True,
            postgresql_where=text("project_id IS NOT NULL AND status IN ('queued','running')"),
        ),
        Index("ix_training_fifo", "created_at", "id", postgresql_where=text("status = 'queued'")),
        Index("uq_training_submission", "owner_id", "idempotency_key", unique=True),
        Index(
            "uq_training_runs_single_active",
            text("(true)"),
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    # 项目被删时**不删训练记录**（SET NULL）：训练产物、指标、日志是独立资产，
    # 记录留下、只断开归属。项目名另存快照，否则删完项目列表上就只剩一个 id。
    project_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    # 项目名快照：项目删除后训练卡/详情仍要显示「哪个项目的这次训练」
    project_name: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=""
    )
    dataset_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("datasets.id", ondelete="SET NULL")
    )
    base_model: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=""
    )  # 预训练权重（yolov8n.pt 或继承模型）
    model_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="yolo", server_default="yolo"
    )
    config: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default="queued"
    )
    onnx_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="not_applicable", server_default="not_applicable"
    )
    phase: Mapped[str] = mapped_column(String(16), server_default="waiting")
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_hash: Mapped[str | None] = mapped_column(String(64))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    termination_reason: Mapped[str | None] = mapped_column(String(32))
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0, server_default="0")
    resource_peaks: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    metrics: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    weights_ref: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )  # best.pt 路径
    output_dir: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )  # runs/train/xxx
    message: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    # Notification recipient only. Visibility is still determined by project/owner.
    assignee_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), index=True
    )


class Model(Base, TimestampMixin):
    """模型注册（内置 / 训练产物 / 导入），供自动标注复用。"""

    __tablename__ = "models"
    __table_args__ = (
        CheckConstraint("model_type IN ('yolo', 'sam')", name="ck_models_type"),
        CheckConstraint(
            "kind IN ('detector', 'interactor')", name="ck_models_kind"
        ),
        CheckConstraint(
            "source IN ('builtin', 'training', 'import')", name="ck_models_source"
        ),
        CheckConstraint(
            "status IN ('ready', 'training', 'failed')", name="ck_models_status"
        ),
        Index("idx_models_training_run", "training_run_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="yolo", server_default="yolo"
    )
    version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="1.0.0", server_default="1.0.0"
    )
    # 模型在标注页扮演的角色：detector 走「检测器」页签，interactor 走「交互器」页签（SAM）
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="detector", server_default="detector"
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="builtin", server_default="builtin"
    )
    training_run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("training_runs.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ready", server_default="ready"
    )
    metrics: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    # 权重的「型号」标签，如 yolo11n-seg / sam2.1_t。卡片上那个 Tag 就显示它，
    # 而不是笼统的 "AIHUB"——用户一眼能看出这是哪个模型。来源见 models_api._family_of：
    # 训练产物取基座名，导入的读 ckpt 里的 train_args.model，内置的写死。
    family: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    # 模型的类别名（训练时取自数据集 classes，导入 ONNX 时读元数据）；
    # 自动标注的「模型标签 → 任务标签」映射表靠它渲染
    labels: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    weights_ref: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )
    # 封面图相对 covers_root 的路径；空串表示没有封面，模型页走空占位
    cover: Mapped[str] = mapped_column(
        String(1024), nullable=False, default="", server_default=""
    )
    owner_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
