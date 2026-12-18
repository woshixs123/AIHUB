# Phase 3 实时监控与训练事件

训练页通过同源 HttpOnly Cookie 订阅 SSE。打开页面后先订阅，再获取当前页，等待超过 1 秒先加载列表。进度变化只更新对应卡片。新增、删除、影响筛选或排序的终态变化会合并刷新列表。隐藏页面释放订阅，恢复可见后重新校准。

| GET 接口 | 可见范围 | 行为 |
|---|---|---|
| `/api/stream/system` | 超级管理员 | 每 2 秒推送共享资源快照和后台任务状态 |
| `/api/stream/trainings` | 沿用训练列表权限 | 当前活跃训练快照和已提交的训练变更 |
| `/api/trainings/{id}/logs/stream` | 沿用日志详情权限 | 打开日志页签后按需读取，终态补发后关闭 |

每个 API worker 增加一条 PostgreSQL LISTEN 连接。浏览器连接只在认证、权限复核和读取快照时短暂使用数据库。每 15 秒发送心跳并复核权限。注销按登录凭据断开现有订阅，同一账号的其他独立登录继续使用。沿用原有 JWT 有效期策略。

同一浏览器的同源、同账号和同一订阅地址优先复用 SharedWorker。浏览器不支持时每个可见页面独立连接。每个 worker 内同一训练共用一个日志读取器，约每秒检查一次，最后一个订阅退出后停止。日志每 150 毫秒合并渲染，最多保留 1000 行和 512 KiB。

单连接队列最多 10 条和 512 KiB。溢出或事件序号不连续会触发校准。重连时重新获取可见数据，日志通过 `/api/trainings/{id}/log/tail` 的 generation 和 offset 补读。轮转导致旧游标失效时，界面提示并重新加载尾部。连接连续失败 3 次后，每 30 秒调用一次只读接口，同时继续退避重连。恢复后停止轮询。

## 部署和回退

1. 备份数据库并保留 Phase 2 镜像。Windows 原生环境执行 `python run.py`。WSL 在仓库根目录执行 `docker compose build server ui`，然后执行 `docker compose up -d`。
2. 启动时 `aihub init` 自动升级数据库。用 `docker compose exec server python -m alembic current` 确认版本为 `d3a470010003`。本次迁移增加事件通知函数及 training_runs、projects、users 三个表的触发器。PostgreSQL 在事务提交后发出通知。
3. 默认 HTTP 8080 部署沿用原配置。若有外层 HTTPS 代理，在 TLS 终止层启用 HTTP/2。三个流接口沿途应关闭缓冲、缓存和压缩，并设置长读取超时。内置 Nginx 已配置 HTTP/1.1 上游和 1 小时读取超时。
4. 回退时先等待训练结束，执行 `docker compose stop server ui`，保持数据库运行。用本阶段镜像执行 `docker compose run --rm --no-deps server python -m alembic downgrade cfd7820a0002`，再恢复 Phase 2 前后端镜像并启动。Windows 可在停止服务后使用 server 虚拟环境执行相同的 Alembic 降级。降级只移除本阶段触发器和函数。

## 本地验证

Windows 与 WSL 分别使用独立 PostgreSQL 和测试数据，经 Nginx 验证系统权限、训练可见性、撤销和恢复项目授权、日志轮转、终态补发及注销。Windows 验证迁移回退和再次升级。Chromium 使用 10 个独立会话、每个会话 3 个管理页，确认跨标签复用及关闭后资源释放。WSL 在代理停止期间修改测试训练名称，恢复代理后检查浏览器自动校准。测试使用模拟训练事件，生产工控机长时间运行及外层 HTTPS 代理仍需现场验证。
