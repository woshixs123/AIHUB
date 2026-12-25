# AIHUB License and Acknowledgements

## 1. Scope

The AIHUB distribution that integrates Ultralytics is licensed under the
GNU AFFERO GENERAL PUBLIC LICENSE, version 3 (AGPL-3.0).
Original code whose copyright is held solely by the AIHUB author is also
available under the MIT License. Third-party code, model weights, icons
and documentation retain their respective licenses.

## 2. MIT License

The MIT terms below apply to each of the following works under its own copyright notice.

**Original AIHUB code**

Copyright (c) 2026 woshixs

**CVAT** (cvat-ai/cvat) provides the annotation workspace, canvas, interactive
tools, data layer and parts of the server logic.

Copyright (C) 2018-2022 Intel Corporation

Copyright (C) 2022-2025 CVAT.ai Corporation

**Full Stack FastAPI Template** (fastapi/full-stack-fastapi-template)
provides the admin layout, sidebar, user menu and utility functions.

Copyright (c) 2019 Sebastián Ramírez

**shadcn/ui** provides components for the admin interface.

Copyright (c) 2023 shadcn

**Feather** provides some of the icons used through Lucide.

Copyright (c) 2013-present Cole Bemis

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

## 3. Multi-label dataset splitting

AIHUB uses a pure Python port of iterative-stratification to split
datasets into training and validation sets. We thank Trent J. Bradberry
for the implementation and Konstantinos Sechidis, Grigorios Tsoumakas
and Ioannis Vlahavas for their research in *On the Stratification of
Multi-Label Data* (ECML PKDD 2011).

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

## 4. Models and image processing

### Ultralytics YOLO (AGPL-3.0)

AIHUB uses Ultralytics for model training, export and automatic annotation.
Supported tasks include object detection, instance segmentation, oriented
bounding boxes and image classification. The publisher's model license
applies to the pretrained YOLO11 weights.

### Meta SAM 2 / SAM 2.1 (Apache License 2.0)

We thank the Meta FAIR team for *SAM 2: Segment Anything in Images and Videos*.
Meta's original models and checkpoints use Apache-2.0. Ultralytics distributes
the `sam2.1_t.pt` checkpoint used for interactive annotation. Its Ultralytics
inference implementation is licensed under AGPL-3.0.

### OpenCV.js (Apache License 2.0)

The annotation workspace uses OpenCV.js for intelligent scissors,
image processing and tracking.

User-supplied weights, training data and other resources remain subject
to the licenses granted by their respective rights holders.

## 5. Open source acknowledgements

We thank the maintainers and contributors of the following projects.

### Interface and interaction

React, React DOM, TypeScript, Vite, Ant Design, Radix UI, Tailwind CSS,
Lucide (ISC, with some MIT-licensed icons from Feather), SVG.js, Chart.js,
React Chart.js 2, i18next, React i18next and React Markdown.

### Services and data management

FastAPI, Uvicorn, Pydantic, PostgreSQL, SQLAlchemy, asyncpg, Alembic and Nginx.

### Computing and inference

NumPy, Pillow, OpenCV, PyTorch, TorchVision, ONNX and ONNX Runtime.

## 6. Distribution

The distribution includes the full AGPL-3.0 and Apache-2.0 terms and
copyright notices for frontend and Python dependencies in
`deploy/third-party-notices.zip` for offline reading.
Component versions depend on the installed packages. Preserve the applicable
LICENSE, NOTICE and COPYING files and original copyright notices when
redistributing components. CUDA, cuDNN and NVIDIA drivers are subject
to their accompanying terms.

Project names and logos belong to their respective owners.
Acknowledgement does not imply endorsement or warranty of AIHUB by any project.
