"""内置模型：开箱即用的 SAM2 交互器。

CVAT 把「Segment Anything 2.0」托管在 app.cvat.ai 上，开源版拉不到这张卡片；
本项目自己跑交互式分割，所以模型记录要落在本地 `models` 表里。`models.source`
的 CHECK 约束里本来就有 'builtin'，但一直到这次之前没有任何地方写入——库一旦
重建（`aihub init` / 清空重建），模型页就空了，只剩一个永远 404 的旧卡片。

这里做幂等补种：每次应用启动时确认「内置 SAM 记录 + 权重文件」都在。
缺权重就不插记录，避免模型页出现一张点了必报错的卡片（`list_functions` 也只
返回权重还在的模型，两边判定保持一致）。

权重放在**镜像层** `builtin_models_root`（见 services/model_paths.py），不随用户
数据卷走；老库里 `weights_ref` 指向宿主 `data/models/...` 的，启动时顺手改指镜像
路径——这样升级后不需要手工改库。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Model
from app.services import model_paths

logger = logging.getLogger(__name__)

# 卡片名与 CVAT 托管版一致（见 services/inference.py::SAM_INTERACTOR_DESCRIPTION）
BUILTIN_SAM_NAME = "Segment Anything 2.0"
# Ultralytics 的 SAM 2.1 tiny 权重，与 CVAT 官方默认的
# facebook/sam2.1-hiera-tiny 同代（README「交互式分割（SAM2）」一节）
BUILTIN_SAM_WEIGHTS = "sam2.1_t.pt"
# 出厂封面：随镜像提交在 server/builtin_models/covers/ 下，只存文件名进库
BUILTIN_SAM_COVER = "sam2.1_t.webp"


async def ensure_builtin_models(db: AsyncSession) -> list[str]:
    """补齐缺失的内置模型，返回本次新建的名称。"""
    weights = model_paths.builtin_weights(BUILTIN_SAM_WEIGHTS)
    if not (weights.is_file() and weights.stat().st_size > 0):
        logger.warning(
            "内置模型权重不存在：%s（镜像应由 Dockerfile 烘入；本机执行 aihub fetch-builtin）",
            weights,
        )
        return []

    exists = await db.scalar(
        select(Model).where(Model.source == "builtin", Model.name == BUILTIN_SAM_NAME)
    )
    if exists is not None:
        changed = False
        # 老库里这条记录是加 family 列之前建的（family=''），顺手补齐，
        # 否则卡片上会退回显示 provider，与其他模型不一致
        if not exists.family:
            exists.family = weights.stem
            changed = True
        # 改造前 weights_ref 存的是宿主数据目录里的权重（`server/data/models/...`），
        # 那份已不再使用；改指镜像路径，否则升级后会去读一个待删除的文件
        if exists.weights_ref != str(weights):
            logger.info("内置模型权重改指镜像路径：%s → %s", exists.weights_ref, weights)
            exists.weights_ref = str(weights)
            changed = True
        # 出厂封面：库里没有、或指向的文件两边都找不到时才补（管理员换过的封面不动）
        if model_paths.find_cover(exists.cover or "") is None:
            if model_paths.find_cover(BUILTIN_SAM_COVER) is not None:
                exists.cover = BUILTIN_SAM_COVER
                changed = True
        if changed:
            await db.commit()
        return []

    cover = (
        BUILTIN_SAM_COVER
        if model_paths.find_cover(BUILTIN_SAM_COVER) is not None
        else ""
    )
    db.add(
        Model(
            name=BUILTIN_SAM_NAME,
            model_type="sam",
            kind="interactor",
            version="1.0.0",
            source="builtin",
            status="ready",
            labels=[],
            metrics={},
            # 卡片上的型号标签：内置的就是 SAM 2.1 tiny（权重文件 sam2.1_t.pt）
            family=weights.stem,
            weights_ref=str(weights),
            cover=cover,
            # 内置模型不属于任何人：CVAT 的官方卡片同样没有 owner，
            # 模型页因而不显示 “Created by … / Added …”（见 inference.model_to_function）
            owner_id=None,
        )
    )
    await db.commit()
    logger.info("已补种内置模型：%s（%s）", BUILTIN_SAM_NAME, weights)
    return [BUILTIN_SAM_NAME]
