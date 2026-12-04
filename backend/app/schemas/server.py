"""CVAT server 契约 schema（对齐 cvat/apps/engine/serializers.py）。"""

from __future__ import annotations

from pydantic import BaseModel


class AboutOut(BaseModel):
    """对齐 AboutSerializer：name/description/version/logo_url/subtitle。"""

    name: str
    description: str
    version: str
    logo_url: str
    subtitle: str


class PluginsOut(BaseModel):
    """对齐 PluginsSerializer：前端据此决定是否展示分析/模型入口。"""

    ANALYTICS: bool
    MODELS: bool


class DatasetFormatOut(BaseModel):
    """对齐 DatasetFormatSerializer（DISPLAY_NAME/EXT/VERSION/ENABLED/DIMENSION）。"""

    name: str
    ext: str
    version: str
    enabled: bool
    dimension: str


class DatasetFormatsOut(BaseModel):
    importers: list[DatasetFormatOut]
    exporters: list[DatasetFormatOut]
