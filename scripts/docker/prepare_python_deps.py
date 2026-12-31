"""Export locked production inputs without changing the working tree or resolving versions."""

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

CUDA = "https://download.pytorch.org/whl/cu130"


def prepare(src: Path, out: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("UV_")}
    result = subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--offline",
            "--no-dev",
            "--extra",
            "train",
            "--no-emit-project",
            "--no-header",
            "--no-annotate",
            "--no-progress",
        ],
        cwd=src,
        env=env,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr)
    lock = tomllib.loads((src / "uv.lock").read_text("utf-8"))
    packages = {(p["name"], p["version"]): p for p in lock["package"]}
    records = []
    for line in re.sub(r"\\\n\s*", " ", result.stdout).splitlines():
        if not line.strip():
            continue
        spec, *hashes = line.split(" --hash=")
        hashes = {value.strip() for value in hashes}
        name, version = spec.split(";", 1)[0].strip().split("==")
        pkg = packages[name, version]
        registry = pkg["source"]["registry"]
        expected = (
            CUDA if name in {"torch", "torchvision"} else "https://pypi.org/simple"
        )
        if registry != expected or not hashes:
            raise ValueError(f"Unexpected source or missing hashes for {name}")
        wheels = {w["url"]: w["hash"] for w in pkg["wheels"] if w["hash"] in hashes}
        if not wheels:
            raise ValueError(f"Missing verified wheels for {name}")
        records.append({"spec": spec.strip(), "registry": registry, "wheels": wheels})
    if not records:
        raise ValueError("Empty production export")
    out.mkdir(parents=True, exist_ok=True)
    (out / "production.json").write_text(
        json.dumps(records, sort_keys=True, separators=(",", ":")), encoding="utf-8"
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
