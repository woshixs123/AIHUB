"""生成一个用于性能测试的多帧任务（默认 180 帧 / 640x480）。

用途：对比不同规模下的 meta / chunk 响应时间，以及前端翻帧、缩放时的表现。
数据是程序生成的合成图，不依赖任何真实素材，可反复重建。

用法（口令从环境变量或命令行读取，不写死在源码里）：
  AIHUB_USER=admin AIHUB_PASS=*** uv run python scripts/make_perf_task.py 180
"""

from __future__ import annotations

import io
import os
import sys

import httpx
from PIL import Image, ImageDraw

BASE = os.environ.get("AIHUB_API", "http://127.0.0.1:8091/api")
WIDTH, HEIGHT = 640, 480
BATCH = 36  # 与后端 CHUNK_SIZE 一致，贴近真实分批上传


def make_frame(index: int) -> bytes:
    img = Image.new("RGB", (WIDTH, HEIGHT), (30 + index % 200, 60, 90))
    draw = ImageDraw.Draw(img)
    for i in range(0, WIDTH, 40):
        draw.line((i, 0, WIDTH - i, HEIGHT), fill=(200, 200, 60), width=2)
    draw.rectangle((40, 40, 240, 140), outline=(255, 255, 255), width=3)
    draw.text((60, 80), f"frame {index}", fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def main() -> None:
    frames_total = int(sys.argv[1]) if len(sys.argv) > 1 else 180
    username = os.environ.get("AIHUB_USER")
    password = os.environ.get("AIHUB_PASS")
    if not username or not password:
        raise SystemExit("缺少凭据：请设置环境变量 AIHUB_USER / AIHUB_PASS")

    with httpx.Client(base_url=BASE, timeout=180) as client:
        token = client.post("/auth/login", json={"username": username, "password": password}).json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"

        task_id = client.post("/tasks", json={"name": f"PERF-{frames_total}-frames"}).json()["id"]

        # CVAT 三段式上传：Start -> Multiple -> Finish
        client.post(f"/tasks/{task_id}/data", headers={"Upload-Start": "true"})

        sent = 0
        for start in range(0, frames_total, BATCH):
            batch = list(range(start, min(start + BATCH, frames_total)))
            files = [
                ("client_files[]", (f"frame_{i:05d}.jpg", make_frame(i), "image/jpeg"))
                for i in batch
            ]
            client.post(f"/tasks/{task_id}/data", files=files, headers={"Upload-Multiple": "true"}).raise_for_status()
            sent += len(batch)
            print(f"  已上传 {sent}/{frames_total}")

        client.post(
            f"/tasks/{task_id}/data",
            json={"image_quality": 70, "sorting_method": "lexicographical"},
            headers={"Upload-Finish": "true"},
        ).raise_for_status()

        task = client.get(f"/tasks/{task_id}").json()
        jobs = task.get("jobs") or []
        print(f"任务 {task_id} 共 {task['size']} 帧，作业 {jobs[0].get('id') if jobs else None}")


if __name__ == "__main__":
    main()
