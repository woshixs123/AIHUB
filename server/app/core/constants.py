"""跨模块共享的领域常量。

这些值同时出现在数据端点（chunk 切分）与序列化层（job/task 的 data_* 字段）里，
必须保持一致，否则前端 FrameDecoder 会拿到 undefined 的 chunk 大小。
"""

from __future__ import annotations

# 单个 chunk 打包的图片帧数，对齐 CVAT 默认值
CHUNK_SIZE = 36

# 前端按该类型选择解码器：imageset = zip 打包图片，video = mp4
CHUNK_TYPE = "imageset"

# `system_settings` 里存「上次成功创建训练时提交的参数」的键。
# 三处引用：SCHEMA 定义（services/system_settings.py）、事务内写入
# （services/training.py::create_run）、读取并补默认值（api/v1/trainings.py）。
# 放在这里而不是任一侧，是因为 training ←→ system_settings 之间不能互相 import。
TRAINING_LAST_PARAMS_KEY = "training.last_params"
