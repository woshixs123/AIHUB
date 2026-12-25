# AIHUB 许可与开源致谢

## 一、许可范围

集成 Ultralytics 的 AIHUB 整体发行版采用 GNU AFFERO GENERAL PUBLIC LICENSE
第 3 版（AGPL-3.0）。AIHUB 作者独立拥有版权的原创代码同时采用 MIT License。
第三方代码、模型权重、图标和文档分别适用各自的许可条件。

## 二、MIT License

以下版权声明分别对应所列项目，共用本节的 MIT 许可条款。

**AIHUB 原创代码**

Copyright (c) 2026 woshixs

**CVAT**（cvat-ai/cvat）提供标注工作台、画布、交互工具、数据层及部分服务端逻辑。

Copyright (C) 2018-2022 Intel Corporation

Copyright (C) 2022-2025 CVAT.ai Corporation

**Full Stack FastAPI Template**（fastapi/full-stack-fastapi-template）
提供管理后台的页面布局、侧栏、用户菜单及工具函数。

Copyright (c) 2019 Sebastián Ramírez

**shadcn/ui** 提供管理后台的界面组件。

Copyright (c) 2023 shadcn

**Feather** 提供部分图标，AIHUB 通过 Lucide 使用这些图标。

Copyright (c) 2013-present Cole Bemis

> 中文摘要｜允许使用、修改、分发和销售软件。副本或实质性部分须保留版权和许可声明。软件按原样提供，具体条款见下方英文原文。

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## 三、多标签数据集划分

AIHUB 将 iterative-stratification 的多标签分层抽样算法移植为纯 Python，
用于划分训练集与验证集。感谢 Trent J. Bradberry 的实现以及
Konstantinos Sechidis、Grigorios Tsoumakas 和 Ioannis Vlahavas 的研究
《On the Stratification of Multi-Label Data》（ECML PKDD 2011）。

> 中文摘要｜允许修改和再分发。源码及二进制发行须按下列条件保留版权声明、条款和免责声明。未经书面许可，不得借版权人或贡献者名义推广衍生产品。

### BSD 3-Clause License

Copyright (c) 2018, Trent J. Bradberry
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this
  list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

* Neither the name of the copyright holder nor the names of its
  contributors may be used to endorse or promote products derived from
  this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

## 四、模型与图像处理

### Ultralytics YOLO（AGPL-3.0）

AIHUB 使用 Ultralytics 进行模型训练、导出和自动标注，支持目标检测、
实例分割、旋转框与图片分类推理。YOLO11 预训练权重适用发布方的模型许可。

### Meta SAM 2 / SAM 2.1（Apache License 2.0）

感谢 Meta FAIR 团队的研究《SAM 2: Segment Anything in Images and Videos》。
Meta 原始模型和检查点采用 Apache-2.0。半自动标注使用的 `sam2.1_t.pt`
由 Ultralytics 分发，调用该模型的 Ultralytics 推理实现采用 AGPL-3.0。

### OpenCV.js（Apache License 2.0）

标注工作台使用 OpenCV.js 实现交互剪刀、图像处理和跟踪功能。

用户自行导入的权重、训练数据及其他资源遵循各权利人授予的许可。

## 五、其他开源项目致谢

感谢以下项目及其维护者和贡献者。

### 界面与交互

React、React DOM、TypeScript、Vite、Ant Design、Radix UI、Tailwind CSS、
Lucide（ISC，部分源自 Feather 的图标采用 MIT）、SVG.js、Chart.js、
React Chart.js 2、i18next、React i18next、React Markdown

### 服务与数据管理

FastAPI、Uvicorn、Pydantic、PostgreSQL、SQLAlchemy、asyncpg、Alembic、Nginx

### 计算与推理

NumPy、Pillow、OpenCV、PyTorch、TorchVision、ONNX、ONNX Runtime

## 六、分发说明

AGPL-3.0、Apache-2.0 全文及前端和 Python 依赖的版权声明随发行版提供，
可离线查阅 `deploy/third-party-notices.zip`。
各组件的版本以实际安装包为准。分发时请保留相应的 LICENSE、NOTICE、
COPYING 文件及原始版权声明。CUDA、cuDNN 和 NVIDIA 驱动适用随附条款。

各项目名称和标识归各自权利人所有。致谢不表示上游项目认可或担保 AIHUB。
