"""评论接口的「减法」契约测试（阶段 6）。

结论来自上游 grep：``cvat-ui`` 的问题对话框（``issue-dialog.tsx``）只有
回复 / 解决 / 重新打开，没有编辑或删除某条回复的入口；``cvat-core`` 的
``Comment`` 类只有 message setter，没有 save / delete 方法。
因此这两个接口按任务书要求删除，同时删掉与 ``/comments?issue_id=`` 重复的
``GET /issues/{id}/comments``。

这里直接检查路由表，不连数据库：只要方法/路径还在，就说明减法没做干净。
"""

from __future__ import annotations

from app.api.v1 import issues as issues_api


def _routes() -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    for route in issues_api.router.routes:
        for method in getattr(route, "methods", set()) or set():
            result.add((route.path, method))
    return result


def test_comment_edit_and_delete_are_gone():
    routes = _routes()
    assert ("/comments/{comment_id}", "PATCH") not in routes
    assert ("/comments/{comment_id}", "DELETE") not in routes
    assert ("/comments/{comment_id}", "PUT") not in routes


def test_duplicate_nested_comment_list_is_gone():
    routes = _routes()
    assert ("/issues/{issue_id}/comments", "GET") not in routes


def test_comment_create_and_list_are_still_there():
    routes = _routes()
    assert ("/comments", "GET") in routes
    assert ("/comments", "POST") in routes
    # 问题单本身的增删改查不受影响（审核流程依赖它们）
    assert ("/issues", "POST") in routes
    assert ("/issues/{issue_id}", "PATCH") in routes
    assert ("/issues/{issue_id}", "DELETE") in routes
