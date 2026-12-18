# Phase 2 硬件监控与训练峰值

管理后台的“系统资源”每 5 秒获取一次共享快照，隐藏标签页暂停刷新。超级管理员可通过 GET /api/admin/system-metrics 读取。运行期、最近 15 分钟和最近 1 小时分别给出各指标的峰值及发生时间。页面按浏览器本地时区展示时间。

独立线程每 2 秒采集 CPU、内存、GPU 0、显存、温度及主机总体磁盘读写速率。数据目录所在文件系统的容量每 30 秒刷新。CPU 和速率需要两次采样。NVML 不可用时 GPU 显示不可用，60 秒后重试。超过 10 秒未收到新快照时不再显示过期实时值。

每个 API worker 使用一条独立 PostgreSQL 连接。持有会话级 advisory lock 的进程负责采集，其他进程通过 LISTEN / NOTIFY 接收同一份快照。连接数按 worker 数预留。事件循环延迟、累计训练日志读取量及后台任务耗时为应答进程的本地统计。建议维持现有单 worker 部署。

训练详情的整卡峰值包含 SAM 和自动标注。峰值是采样最大值，可能遗漏不足 2 秒的瞬时尖峰。训练守护每分钟检查一次，仅在有新峰值时更新数据库，结束、失败和取消时合并写入。短任务在结束时显示峰值。历史训练缺少数据时显示暂无数据。采集服务重启会重置内存窗口和运行期峰值，训练从已持久化的峰值继续，意外退出时上次提交后的样本可能丢失。

## 升级

1. 等待当前训练完成，备份 PostgreSQL 并保留上一版镜像。Phase 1 的数据库版本为 bf1771000001。
2. 在项目根目录执行 docker compose build server ui，再执行 docker compose up -d server ui。服务启动时 aihub init 自动执行 Alembic 迁移。独立开发环境在 server 目录激活虚拟环境，安装锁定的 train 依赖并执行 python -m alembic upgrade head。
3. 执行 docker compose exec server python -m alembic current，确认版本 cfd7820a0002。新增 training_runs.resource_peaks JSONB 列，历史值默认为空对象。
4. 在管理后台确认 GPU 名称、驱动、资源数值和时间变化。打开多个窗口检查快照时间一致。完成一次超过一分钟的训练，确认训练详情显示峰值及发生时间。

## 回退

先备份需要保留的峰值。确认训练已停止，执行 docker compose stop server ui。保留数据库服务运行，使用本阶段镜像执行 docker compose run --rm --no-deps server python -m alembic downgrade bf1771000001。该操作删除资源峰值列及其数据。随后恢复 Phase 1 镜像并启动 server 和 ui。

## 本地验证

Windows 隔离 PostgreSQL 已验证旧库升级、回退、再次升级及空库建表。RTX 5060 Laptop GPU 使用 48 张图片的项目副本执行 YOLO11n-seg 训练，32 轮测试覆盖训练中保存与终态写入。测试使用 640 像素、batch 2、关闭 AMP，仅用于检查监控路径。工控机 Docker、真实多浏览器和长时间生产负载仍需现场验证。
