"""项目路由（ACL：superuser 全部；普通用户 owner/assignee 可见）。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession
from app.models import Project
from app.schemas.common import Page
from app.schemas.engine import ProjectCreate, ProjectOut, ProjectUpdate

router = APIRouter(prefix="/projects", tags=["projects"])


def _visible_projects_stmt(user: CurrentUser):
    stmt = select(Project).options(
        selectinload(Project.owner), selectinload(Project.assignee)
    )
    if user.role != "superuser":
        stmt = stmt.where(or_(Project.owner_id == user.id, Project.assignee_id == user.id))
    return stmt.order_by(Project.id)


@router.get("", response_model=Page[ProjectOut])
async def list_projects(db: DbSession, user: CurrentUser) -> Page[ProjectOut]:
    projects = list(await db.scalars(_visible_projects_stmt(user)))
    return Page(count=len(projects), results=projects)


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(payload: ProjectCreate, db: DbSession, user: CurrentUser) -> Project:
    project = Project(name=payload.name, bug_tracker=payload.bug_tracker, owner_id=user.id)
    db.add(project)
    await db.commit()
    return await _get_visible_project(project.id, db, user)


async def _get_visible_project(project_id: int, db: DbSession, user: CurrentUser) -> Project:
    project = await db.scalar(
        select(Project)
        .options(selectinload(Project.owner), selectinload(Project.assignee))
        .where(Project.id == project_id)
    )
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "项目不存在")
    if user.role != "superuser" and user.id not in (project.owner_id, project.assignee_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "项目不存在")
    return project


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: int, db: DbSession, user: CurrentUser) -> Project:
    return await _get_visible_project(project_id, db, user)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: int, payload: ProjectUpdate, db: DbSession, user: CurrentUser
) -> Project:
    project = await _get_visible_project(project_id, db, user)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    await db.commit()
    return await _get_visible_project(project_id, db, user)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(project_id: int, db: DbSession, user: CurrentUser) -> None:
    project = await _get_visible_project(project_id, db, user)
    if user.role != "superuser" and project.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅创建人或管理员可删除")
    await db.delete(project)
    await db.commit()
