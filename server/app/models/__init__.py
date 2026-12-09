"""ORM 模型聚合导出（供 Alembic autogenerate 与业务模块 import）。"""

from app.db.base import Base
from app.models.annotation import (
    AnnotationSnapshot,
    Comment,
    Issue,
    LabeledShape,
    LabeledTag,
)
from app.models.asset import Asset
from app.models.dataset import Dataset, Model, TrainingRun
from app.models.guide import AnnotationGuide, GuideAsset
from app.models.label import AttributeSpec, Label
from app.models.project import Job, Project, Task
from app.models.system import AuditLog, SystemSetting
from app.models.token import AccessToken
from app.models.user import User
from app.models.webhook import Request, Webhook

__all__ = [
    "Base",
    "User",
    "AccessToken",
    "SystemSetting",
    "AuditLog",
    "Project",
    "Task",
    "Job",
    "Label",
    "AttributeSpec",
    "Asset",
    "AnnotationGuide",
    "GuideAsset",
    "LabeledShape",
    "LabeledTag",
    "AnnotationSnapshot",
    "Issue",
    "Comment",
    "Webhook",
    "Request",
    "Dataset",
    "TrainingRun",
    "Model",
]
