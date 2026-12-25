"""为 Docker 生成仅隐藏项目自身版本的依赖清单，保留原始 TOML 格式。"""

import re
import sys
import tomllib
from pathlib import Path


def prepare(src: Path, out: Path) -> None:
    project = (src / "pyproject.toml").read_text(encoding="utf-8")
    lock = (src / "uv.lock").read_text(encoding="utf-8")
    config = tomllib.loads(project)
    locked = tomllib.loads(lock)
    local = config["project"]
    packages = [p for p in locked["package"] if p["name"] == "aihub-backend"]
    if local["name"] != "aihub-backend" or len(packages) != 1:
        raise ValueError("Expected exactly one aihub-backend project")
    package = packages[0]
    version = local["version"]
    # uv canonicalizes a bare beta suffix to b0 (PEP 440).
    locked_version = package["version"]
    if package["source"] != {"editable": "."} or locked_version not in (
        version, re.sub(r"beta$", "b0", version)
    ):
        raise ValueError("Local project and uv.lock disagree; run uv lock")

    # 限定到目标表，再重新解析整个文件，防止相同版本的第三方包被替换。
    local["version"] = package["version"] = "0.0.0"
    out.mkdir(parents=True, exist_ok=True)
    for name, source, table, expected, version in (
        ("pyproject.toml", project, "[project]", config, version),
        ("uv.lock", lock, "[[package]]", locked, locked_version),
    ):
        sections = re.split(r"(?m)(?=^\[)", source)
        for i, section in enumerate(sections):
            if not section.startswith(table):
                continue
            if not re.search(r"""(?m)^name\s*=\s*["']aihub-backend["']""", section):
                continue
            sections[i] = re.sub(
                rf"""(?m)^version\s*=\s*["']{re.escape(version)}["']""",
                'version = "0.0.0"',
                section,
                count=1,
            )
        result = "".join(sections)
        if tomllib.loads(result) != expected:
            raise ValueError(f"Could not safely normalize {name}")
        (out / name).write_text(result, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
