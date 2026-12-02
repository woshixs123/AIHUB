"""从 SQLAlchemy 模型生成 PostgreSQL DDL（与模型保持一致，作为部署基线）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

import app.models as m

TABLES = [
    m.User,
    m.Project,
    m.Task,
    m.Job,
    m.Label,
    m.AttributeSpec,
    m.Asset,
    m.LabeledShape,
    m.LabeledTag,
    m.AnnotationSnapshot,
    m.Issue,
    m.Comment,
    m.Webhook,
    m.Request,
    m.Dataset,
    m.TrainingRun,
    m.Model,
]

HEADER = """-- ============================================================================
-- AIHUB 数据库 Schema（参考 CVAT v2.64.0 engine/models.py，图片版 + YOLO 训练扩展）
-- PostgreSQL 16+；开发库：aihub_dev
-- 说明：
--   1) 本文件由 backend/app/models 生成（backend/scripts/gen_ddl.py），与 ORM 一致
--   2) enum 用 CHECK 约束实现
--   3) 标注属性 jsonb 归一化；图片本地内容寻址去重（assets.sha256）
--   4) 数据集导出仅 txt（datasets 表）；训练闭环 training_runs -> models
-- 执行：psql -U postgres -d aihub_dev -f aihub-schema.sql
-- ============================================================================
"""


def main() -> None:
    print(HEADER)
    for t in TABLES:
        print(str(CreateTable(t.__table__).compile(dialect=postgresql.dialect())).strip() + ";")
        for idx in t.__table__.indexes:
            print(str(CreateIndex(idx).compile(dialect=postgresql.dialect())).strip() + ";")
        print()


if __name__ == "__main__":
    main()
