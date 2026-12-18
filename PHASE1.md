# Phase 1 训练与存储升级

适用于单机 Docker Compose 和 PostgreSQL。升级前保留旧镜像、数据库备份及 data 卷的可恢复副本。等待当前训练结束后升级，因为旧训练缺少新进程身份字段。

## 升级和观察

1. 在根目录的 .env 保持 STORAGE_CLEANUP_APPLY=false，TRAINING_RETENTION_COUNT=5，BUSINESS_TIMEZONE=Asia/Shanghai。默认值已写入 Compose。
2. 执行 docker compose build server ui。确认数据库服务可用，停止旧 server，使用新镜像在 server 的工作目录执行 python -m alembic upgrade head。迁移版本为 bf1771000001，上一个版本为 ab10d6749001。容器自带的升级入口如已执行迁移，重复 upgrade head 不会再次应用。
3. 执行 docker compose up -d server ui，检查管理后台的训练守护、过期请求、上传暂存、导出缓存、存储回收和图片扫描。时间以服务端业务时区计算，浏览器按本地时区显示。
4. 使用实际项目完成至少一次训练。多浏览器同时查看训练和日志，检查标注保存、切换页面、最后一行日志、权重下载和 ONNX 导出。记录接口 P95、显存、主机磁盘和进程资源用量。确认没有遗留活跃记录、重复状态写入和错误删除。
5. 在日志中检查 Preview project、Preview expired export、Preview orphan 和受保护记录。预览模式保留历史训练、手动导出目录、孤儿目录和无引用图片。已有的 ZIP 过期、上传暂存、请求过期和本次训练结束临时目录清理照常执行。临时目录删除不影响 runs 中的权重。
6. 确认历史淘汰范围后，设置 STORAGE_CLEANUP_APPLY=true 并重新创建 server。该配置会对已有数据生效。每个项目按创建时间和 ID 倒序保留五条终态，失败和取消也占名额，额外保护引用中的记录。连续失败五次可能删除以前的成功权重。项目 ID 为空的历史不参与自动淘汰。未知归属的历史数据集目录保留。

## 回退

先关闭 STORAGE_CLEANUP_APPLY 并停止服务。核对 cleanup_work 的待办和 datasets 中 source_type 为 job 的记录。存在 job 记录时旧库约束无法容纳，迁移会拒绝回退，使用升级前的备份恢复。没有冲突时使用新镜像执行 python -m alembic downgrade ab10d6749001，再恢复旧版镜像。回退会移除新增元数据和回收队列，已删除的文件只能从备份恢复。

## 本机验证

使用独立的本地 PostgreSQL 数据库 bench，设置 DATABASE_URL 和 PYTHONPATH 指向后端目录，在空库执行升级。仅在此专用测试库执行 scripts/phase1_benchmark.py，再执行 scripts/phase1_scan.py。两个脚本写入模拟数据，禁止指向业务库。自动化测试使用另一个空库并先执行迁移。

模拟 70 个项目，每项目 3000 条图片记录，350 条训练，100 MiB 日志，10 个并发 ASGI 客户端各请求两次。下表为一次 Windows 本机测试，单位为毫秒，不代表工控机性能。保存测试使用空标注，图片扫描使用模拟路径和实际数据库引用。

| 操作 | 修改前 P95 | 修改后 P95 |
| --- | ---: | ---: |
| 训练列表 | 174.1 | 152.9 |
| 项目列表 | 159.3 | 152.4 |
| 标注保存 | 1138.6 | 950.5 |
| 兼容日志接口 | 3002.0 | 134.6 |

同一历史日志的读取量由约 2 GiB 降至 64 KiB，包含读取结果共享。日志测试事件循环最大延迟由 657.8 降至 12.9 毫秒。21 万条模拟引用分 420 批，暂停后从下一批恢复。9 万条请求的导出过期条件命中 ix_requests_expiry。实际训练吞吐、浏览器交互和大量物理图片的磁盘耗时需在工控机验收。
