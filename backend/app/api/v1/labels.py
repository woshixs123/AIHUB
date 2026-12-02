"""标签路由（project/task 级标签树 + 属性）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models import AttributeSpec, Label
from app.schemas.engine import LabelCreate, LabelOut

router = APIRouter(prefix="/labels", tags=["labels"])


@router.get("", response_model=list[LabelOut])
async def list_labels(
    db: DbSession,
    _: CurrentUser,
    project_id: int | None = None,
    task_id: int | None = None,
) -> list[Label]:
    stmt = select(Label)
    if project_id is not None:
        stmt = stmt.where(Label.project_id == project_id)
    elif task_id is not None:
        stmt = stmt.where(Label.task_id == task_id)
    return list(await db.scalars(stmt.order_by(Label.id)))


@router.post("", response_model=LabelOut, status_code=status.HTTP_201_CREATED)
async def create_label(payload: LabelCreate, db: DbSession, _: CurrentUser) -> Label:
    if (payload.project_id is None) == (payload.task_id is None):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "project_id 与 task_id 必须且只能提供一个")

    label = Label(
        project_id=payload.project_id,
        task_id=payload.task_id,
        name=payload.name,
        color=payload.color,
        type=payload.type,
        parent_id=payload.parent_id,
    )
    db.add(label)
    await db.flush()  # 取得 label.id

    for attr in payload.attributes:
        db.add(
            AttributeSpec(
                label_id=label.id,
                name=attr.name,
                input_type=attr.input_type,
                mutable=attr.mutable,
                default_value=attr.default_value,
                values=attr.values,
            )
        )

    await db.commit()
    await db.refresh(label)
    return label


@router.delete("/{label_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_label(label_id: int, db: DbSession, _: CurrentUser) -> None:
    label = await db.get(Label, label_id)
    if label is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "标签不存在")
    await db.delete(label)
    await db.commit()
