"""跨模块共享的领域常量。

这些值同时出现在数据端点（chunk 切分）与序列化层（job/task 的 data_* 字段）里，
必须保持一致，否则前端 FrameDecoder 会拿到 undefined 的 chunk 大小。
"""

from __future__ import annotations

# 单个 chunk 打包的图片帧数，对齐 CVAT 默认值
CHUNK_SIZE = 36

# 前端按该类型选择解码器：imageset = zip 打包图片，video = mp4
CHUNK_TYPE = "imageset"
