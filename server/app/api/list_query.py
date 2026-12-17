"""列表接口的查询契约：分页、搜索、JSONLogic 过滤与排序。

对齐 CVAT（筛选参考 2.86.0，路径相对 `cvat-src/`）：

* 分页：`cvat/apps/engine/pagination.py::CustomPagination`
  —— `page` / `page_size`，默认 10、上限 500；非法值上游报 400，
  本项目按 FastAPI 约定交给出参校验返回 422。
* 筛选：`cvat/apps/engine/filters.py::JsonLogicFilter`
  —— `filter` 是 JSONLogic 字符串（`and` / `or` / `!` / `var` / `==` / `<` /
  `>` / `<=` / `>=` / `in`，含 3 参数 `<=` 的 between 写法）。
* 搜索：`cvat/apps/engine/filters.py::SearchFilter`
  —— `search` 按空白分词，每个词在 `search_fields` 上做包含匹配（全部词都要命中）。
* 排序：`cvat/apps/engine/filters.py::OrderingFilter`
  —— `sort` 逗号分隔，`-` 前缀降序；未知字段静默忽略（与 DRF OrderingFilter 一致）。
* 字段白名单：`cvat/apps/engine/views.py` 的 Project/Task/JobViewSet
  （`filter_fields` / `ordering_fields`，三者默认 `ordering = "-id"`）。

与上游的差异（本项目约束）：
* 只保留 AIHUB 实际存在的列与资源：任务/作业恒为图片（`dimension="2d"`、
  `mode="annotation"`），按常量匹配；没有组织、云存储等字段。
* 过滤字段/操作符不支持时返回 422（上游 ValidationError 400），
  错误文案走 `app/locales/messages.py` 的双语条目。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Query
from sqlalchemy import String, and_, false, func, literal, not_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import api_error
from app.models import Job, Project, Task, TrainingRun, User

# CVAT `CustomPagination`：REST_FRAMEWORK_MAX_PAGE_SIZE = 500
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 500

_COMPARE_FLIP = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}
_VAR_RE = re.compile(r"(?<!^)(?=[A-Z])")


@dataclass(frozen=True)
class ListQuery:
    page: int
    page_size: int
    search: str | None
    filter: str | None
    sort: str | None


def _effective_page_size(value: int) -> int:
    """`CustomPagination.get_page_size`：超过上限时**截断**而不是报错。"""
    return min(value, MAX_PAGE_SIZE)


def list_params(
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1),
    search: str | None = Query(None),
    raw_filter: str | None = Query(None, alias="filter"),
    sort: str | None = Query(None),
) -> ListQuery:
    return ListQuery(
        page=page,
        page_size=_effective_page_size(page_size),
        search=search,
        filter=raw_filter,
        sort=sort,
    )


ListQueryParam = Annotated[ListQuery, Depends(list_params)]


@dataclass(frozen=True)
class Field:
    """一个可筛选/排序字段：真实列表达式、关系标量子查询，或常量（任务维度等）。"""

    expr: Any = None
    kind: str = "str"  # str / int / datetime
    constant: str | None = None


@dataclass(frozen=True)
class ListSpec:
    model: Any
    fields: dict[str, Field]
    search_fields: tuple[Field, ...]
    sort_fields: dict[str, Any]
    default_sort: str = "-id"


# --------------------------------------------------------------------------- #
# 字段表达式
# --------------------------------------------------------------------------- #


def _camel_to_snake(name: str) -> str:
    return _VAR_RE.sub("_", name).lower()


def _username_expr(owner_model: Any, user_id_column: Any) -> Any:
    """关联用户的用户名，供 `assignee` / `owner` 过滤、搜索与排序（CVAT 也是按 username）。

    显式 `correlate` 到外层模型：列表查询在普通用户下会 join Project/Task 做可见性，
    而子查询自身也涉及这些表，不显式指定会被 SQLAlchemy 的自动关联吞掉 FROM。
    """
    return (
        select(User.username)
        .where(User.id == user_id_column)
        .correlate(owner_model)
        .scalar_subquery()
    )


def _sort_expr(field: Field) -> Any:
    if field.constant is not None:
        return literal(field.constant, String)
    return field.expr


def _fields_spec(
    *,
    model: Any,
    fields: dict[str, Field],
    search_names: tuple[str, ...],
) -> ListSpec:
    return ListSpec(
        model=model,
        fields=fields,
        search_fields=tuple(fields[name] for name in search_names),
        sort_fields={name: _sort_expr(field) for name, field in fields.items()},
    )


def project_spec() -> ListSpec:
    fields = {
        "id": Field(Project.id, "int"),
        "name": Field(Project.name),
        "status": Field(Project.status),
        "owner": Field(_username_expr(Project, Project.owner_id)),
        "assignee": Field(_username_expr(Project, Project.assignee_id)),
        "updated_date": Field(Project.updated_at, "datetime"),
    }
    return _fields_spec(
        model=Project,
        fields=fields,
        search_names=("name", "owner", "assignee"),
    )


def task_spec() -> ListSpec:
    fields = {
        "id": Field(Task.id, "int"),
        "name": Field(Task.name),
        "project_id": Field(Task.project_id, "int"),
        "project_name": Field(
            select(Project.name)
            .where(Project.id == Task.project_id)
            .correlate(Task)
            .scalar_subquery()
        ),
        "status": Field(Task.status),
        "subset": Field(Task.subset),
        "owner": Field(_username_expr(Task, Task.owner_id)),
        "assignee": Field(_username_expr(Task, Task.assignee_id)),
        "tracker_link": Field(Task.bug_tracker),
        "updated_date": Field(Task.updated_at, "datetime"),
        "created_date": Field(Task.created_at, "datetime"),
        # 上游任务有 dimension / mode 两列；本项目的任务只有图片，固定值匹配
        "dimension": Field(constant="2d"),
        "mode": Field(constant="annotation"),
    }
    return _fields_spec(
        model=Task,
        fields=fields,
        search_names=("project_name", "name", "owner", "assignee", "subset", "tracker_link"),
    )


def job_spec() -> ListSpec:
    task_name = (
        select(Task.name).where(Task.id == Job.task_id).correlate(Job).scalar_subquery()
    )
    project_id = (
        select(Task.project_id).where(Task.id == Job.task_id).correlate(Job).scalar_subquery()
    )
    project_name = (
        select(Project.name)
        .select_from(Task)
        .join(Project, Project.id == Task.project_id)
        .where(Task.id == Job.task_id)
        .correlate(Job)
        .scalar_subquery()
    )
    fields = {
        "id": Field(Job.id, "int"),
        "task_id": Field(Job.task_id, "int"),
        "project_id": Field(project_id, "int"),
        "task_name": Field(task_name),
        "project_name": Field(project_name),
        "type": Field(Job.type),
        "state": Field(Job.state),
        "stage": Field(Job.stage),
        "assignee": Field(_username_expr(Job, Job.assignee_id)),
        "reviewer": Field(_username_expr(Job, Job.reviewer_id)),
        "parent_job_id": Field(Job.parent_job_id, "int"),
        "updated_date": Field(Job.updated_at, "datetime"),
        "created_date": Field(Job.created_at, "datetime"),
        "dimension": Field(constant="2d"),
        "mode": Field(constant="annotation"),
    }
    return _fields_spec(
        model=Job,
        fields=fields,
        search_names=("task_name", "project_name", "assignee"),
    )


def training_spec() -> ListSpec:
    """训练列表的筛选/搜索/排序字段（前端 trainings-page 的 query builder 同口径）。

    项目名优先取项目表当前名字（项目改名后列表立刻生效），项目已删（project_id
    置空）时退回创建训练时保存的快照 project_name。
    """
    project_name = func.coalesce(
        select(Project.name)
        .where(Project.id == TrainingRun.project_id)
        .correlate(TrainingRun)
        .scalar_subquery(),
        TrainingRun.project_name,
    )
    fields = {
        "id": Field(TrainingRun.id, "int"),
        "name": Field(TrainingRun.name),
        "status": Field(TrainingRun.status),
        "project": Field(project_name),
        "project_name": Field(project_name),
        "project_id": Field(TrainingRun.project_id, "int"),
        "base_model": Field(TrainingRun.base_model),
        "owner": Field(_username_expr(TrainingRun, TrainingRun.owner_id)),
        "created_date": Field(TrainingRun.created_at, "datetime"),
        "updated_date": Field(
            func.coalesce(TrainingRun.ended_at, TrainingRun.created_at), "datetime"
        ),
    }
    return _fields_spec(
        model=TrainingRun,
        fields=fields,
        search_names=("name", "project", "base_model", "status", "owner"),
    )


# --------------------------------------------------------------------------- #
# JSONLogic 过滤
# --------------------------------------------------------------------------- #


def _is_var(node: Any) -> bool:
    return (
        isinstance(node, dict)
        and set(node) == {"var"}
        and isinstance(node["var"], str)
        and bool(node["var"].strip())
    )


def _lookup_field(spec: ListSpec, name: str) -> tuple[Field, str]:
    key = _camel_to_snake(name)
    field = spec.fields.get(key)
    if field is None:
        field = spec.fields.get(name.lower())
    if field is None:
        raise api_error(422, "list.filter_unknown_field", field=name)
    return field, key


def _invalid_condition() -> Exception:
    return api_error(422, "list.filter_invalid_condition")


def _parse_datetime(value: Any, field_name: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            seconds = value / 1000 if abs(value) > 1e11 else value
            parsed = datetime.fromtimestamp(seconds, tz=UTC)
        except (ValueError, OverflowError, OSError) as exc:
            raise api_error(422, "list.filter_invalid_value", field=field_name) from exc
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise api_error(422, "list.filter_invalid_value", field=field_name) from exc
    else:
        raise api_error(422, "list.filter_invalid_value", field=field_name)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _coerce(field: Field, value: Any, field_name: str) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        raise api_error(422, "list.filter_invalid_value", field=field_name)
    if isinstance(value, str) and "\x00" in value:
        raise api_error(422, "list.filter_invalid_value", field=field_name)
    if field.kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise api_error(422, "list.filter_invalid_value", field=field_name)
        if isinstance(value, float) and not value.is_integer():
            raise api_error(422, "list.filter_invalid_value", field=field_name)
        try:
            number = int(value)
        except ValueError as exc:
            raise api_error(422, "list.filter_invalid_value", field=field_name) from exc
        # All integer filter fields are PostgreSQL BIGINT identifiers.
        if -(2**63) <= number < 2**63:
            return number
        raise api_error(422, "list.filter_invalid_value", field=field_name)
    if field.kind == "datetime":
        return _parse_datetime(value, field_name)
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    raise api_error(422, "list.filter_invalid_value", field=field_name)


def _compare(field: Field, op: str, value: Any, field_name: str) -> Any:
    if op == "!=":
        return not_(_compare(field, "==", value, field_name))

    if field.constant is not None:
        operand = _coerce(field, value, field_name) if value is not None else None
        if op == "==":
            matched = operand == field.constant
            return true() if matched else false()
        if op in _COMPARE_FLIP or op in ("<", ">", "<=", ">="):
            if operand is None:
                raise api_error(422, "list.filter_invalid_value", field=field_name)
            left, right = field.constant, operand
            matched = {
                "<": left < right,
                "<=": left <= right,
                ">": left > right,
                ">=": left >= right,
            }[op]
            return true() if matched else false()
        raise _invalid_condition()

    if op == "==":
        if value is None:
            return field.expr.is_(None)
        return field.expr == _coerce(field, value, field_name)

    if value is None:
        raise api_error(422, "list.filter_invalid_value", field=field_name)
    operand = _coerce(field, value, field_name)
    return {
        "<": field.expr < operand,
        "<=": field.expr <= operand,
        ">": field.expr > operand,
        ">=": field.expr >= operand,
    }[op]


def _field_in(field: Field, values: Any, field_name: str) -> Any:
    if not isinstance(values, list):
        raise _invalid_condition()
    if not values:
        return false()
    has_null = any(value is None for value in values)
    coerced = [_coerce(field, value, field_name) for value in values if value is not None]
    if field.constant is not None:
        return true() if field.constant in coerced else false()
    clauses = []
    if coerced:
        clauses.append(field.expr.in_(coerced))
    if has_null:
        clauses.append(field.expr.is_(None))
    if len(clauses) == 1:
        return clauses[0]
    return or_(*clauses)


def _field_contains(field: Field, value: Any, field_name: str) -> Any:
    if field.kind != "str" or isinstance(value, bool) or not isinstance(value, (str, int)):
        raise api_error(422, "list.filter_invalid_value", field=field_name)
    value = _coerce(field, value, field_name)
    if field.constant is not None:
        return true() if value in field.constant else false()
    pattern = f"%{_escape_like(value)}%"
    return field.expr.ilike(pattern, escape="\\")


def _compile_in(args: Any, spec: ListSpec) -> Any:
    field, name, operand, reversed_side = _var_and_operand(args, spec)
    if reversed_side:
        return _field_contains(field, operand, name)
    return _field_in(field, operand, name)


def _var_and_operand(args: Any, spec: ListSpec) -> tuple[Field, str, Any, bool]:
    if not isinstance(args, list) or len(args) != 2:
        raise _invalid_condition()
    first, second = args
    if _is_var(first) and not _is_var(second):
        field, name = _lookup_field(spec, first["var"])
        return field, name, second, False
    if _is_var(second) and not _is_var(first):
        field, name = _lookup_field(spec, second["var"])
        return field, name, first, True
    raise _invalid_condition()


def _compile_rule(rule: Any, spec: ListSpec) -> Any:
    if not isinstance(rule, dict) or len(rule) != 1:
        raise _invalid_condition()
    op, args = next(iter(rule.items()))

    if op in ("and", "or"):
        if not isinstance(args, list) or not args:
            raise _invalid_condition()
        clauses = [_compile_rule(item, spec) for item in args]
        return and_(*clauses) if op == "and" else or_(*clauses)

    if op == "!":
        return not_(_compile_rule(args, spec))
    if op == "!!":
        return _compile_rule(args, spec)

    if op == "var":
        if not _is_var(rule):
            raise _invalid_condition()
        field, _ = _lookup_field(spec, args)
        if field.constant is not None:
            return true()
        return field.expr.is_not(None)

    if op == "in":
        return _compile_in(args, spec)

    if op in ("==", "!=", "<", ">", "<=", ">="):
        if op == "<=" and isinstance(args, list) and len(args) == 3:
            low, var, high = args
            if not _is_var(var):
                raise _invalid_condition()
            field, name = _lookup_field(spec, var["var"])
            return and_(
                _compare(field, ">=", low, name),
                _compare(field, "<=", high, name),
            )
        field, name, value, reversed_side = _var_and_operand(args, spec)
        if reversed_side:
            op = _COMPARE_FLIP.get(op, op)
        return _compare(field, op, value, name)

    raise api_error(422, "list.filter_unknown_operator", operator=op)


def apply_filter(stmt: Any, raw: str | None, spec: ListSpec) -> Any:
    if raw is None or not raw.strip():
        return stmt
    try:
        rules = json.loads(raw)
        # Escaped lone surrogates cannot be sent to PostgreSQL or returned in JSON errors.
        json.dumps(rules, ensure_ascii=False).encode("utf-8")
        condition = _compile_rule(rules, spec)
    except (ValueError, RecursionError) as exc:
        raise api_error(422, "list.filter_parse_error", detail=str(exc)) from exc
    return stmt.where(condition)


# --------------------------------------------------------------------------- #
# 搜索 / 排序 / 分页
# --------------------------------------------------------------------------- #


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def apply_search(stmt: Any, raw: str | None, spec: ListSpec) -> Any:
    """DRF SearchFilter 语义：空白分词，每个词都必须在任一 search_fields 中命中。"""
    if not raw or not raw.strip():
        return stmt
    for term in raw.split():
        pattern = f"%{_escape_like(term)}%"
        matches = [
            field.expr.ilike(pattern, escape="\\")
            for field in spec.search_fields
            if field.constant is None
        ]
        if not matches:
            return stmt.where(false())
        stmt = stmt.where(or_(*matches))
    return stmt


def apply_sort(stmt: Any, raw: str | None, spec: ListSpec) -> Any:
    tokens = [token.strip() for token in (raw or "").split(",") if token.strip()]
    if not tokens:
        tokens = [spec.default_sort]

    order_by: list[Any] = []
    seen: set[str] = set()
    for token in tokens:
        descending = token.startswith("-")
        raw_name = token[1:] if descending else token
        name = _camel_to_snake(raw_name)
        expr = spec.sort_fields.get(name)
        if expr is None or name in seen:
            # DRF OrderingFilter 对不在 ordering_fields 里的字段静默忽略
            continue
        seen.add(name)
        order_by.append(expr.desc() if descending else expr.asc())

    if not order_by:
        order_by.append(spec.model.id.desc())
        seen.add("id")
    # 保证分页稳定：同值时按 id 兜底
    if "id" not in seen:
        order_by.append(spec.model.id.asc())
    return stmt.order_by(None).order_by(*order_by)


async def paginate(
    db: AsyncSession,
    stmt: Any,
    params: ListQuery,
    spec: ListSpec,
) -> tuple[int, list[Any]]:
    """套用过滤/搜索、先算总数再切页；返回 (total, 当前页 ORM 对象)。"""
    stmt = apply_filter(stmt, params.filter, spec)
    stmt = apply_search(stmt, params.search, spec)

    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = int(await db.scalar(count_stmt) or 0)

    stmt = apply_sort(stmt, params.sort, spec)
    offset = (params.page - 1) * params.page_size
    rows = list(await db.scalars(stmt.offset(offset).limit(params.page_size)))
    return total, rows
