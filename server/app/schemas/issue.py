"""问题单 / 评论的请求体（对齐上游 ``IssueWriteSerializer`` / ``CommentWriteSerializer``）。

字段名与「有没有多余字段」是按本项目前端的真实请求核出来的，不是照抄上游：

- ``POST /issues``：``server-proxy.ts::createIssue`` 收到的是
  ``{...issue.serialize(), message}``，而 ``issue.ts::serialize()`` 会带上
  ``job`` / ``position`` / ``frame`` / ``created_date``（构造函数无条件赋值），
  新对象不带 ``id`` / ``resolved`` / ``owner``。
  → 所以 ``created_date`` 是**每次必发**的多余字段，本地按 ``extra="ignore"`` 处理。
    上游 DRF 对未声明字段也是静默忽略，这里保持一致；加 ``forbid`` 会把正常请求打成 422。

- ``POST /comments``：``comment.ts::serialize()`` 会带 ``created_date``，
  ``issue.comment({ message, owner })`` 还会把 ``owner`` 折成 ``owner_id``。
  → 同样是 ``extra="ignore"``。

- ``PATCH /issues/{id}``：前端只有两种载荷 ``{resolved: true|false}``
  （``issue.ts`` 的 resolve / reopen），没有任何多余字段
  → 这里用 ``extra="forbid"``，字段名拼错立刻 422。

语义校验（message 非空、position 偶数且 ≥4）留在接口层，返回 400 而不是 422：
这两个错误是「业务上不允许」，前端弹的是同一个错误提示框，状态码保持与前一阶段一致。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class IssueCreate(BaseModel):
    """``POST /issues`` 的请求体。"""

    model_config = ConfigDict(extra="ignore")

    job: int | None = None
    frame: int | None = None
    # 凸包顶点（x1,y1,x2,y2,...），由 cvat-core 的 Issue.hull() 生成，长度不定
    position: list[float] = Field(default_factory=list)
    message: str = ""
    resolved: bool | None = None


class IssueUpdate(BaseModel):
    """``PATCH /issues/{id}`` 的请求体：只能改这两个字段（上游也只有它们可写）。"""

    model_config = ConfigDict(extra="forbid")

    resolved: bool | None = None
    position: list[float] | None = None


class CommentCreate(BaseModel):
    """``POST /comments`` 的请求体。"""

    model_config = ConfigDict(extra="ignore")

    issue: int | None = None
    message: str = ""
