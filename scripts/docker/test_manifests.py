"""Run from the repository root with python -m unittest discover -s scripts/docker."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class ManifestTests(unittest.TestCase):
    def prepare(self, command, files, *, reject=False):
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory)
            out = src / "out"
            for name, data in files.items():
                (src / name).parent.mkdir(parents=True, exist_ok=True)
                (src / name).write_bytes(data.encode())
            result = subprocess.run([*command, src, out], check=False, capture_output=True)
            for name, data in files.items():
                self.assertEqual((src / name).read_bytes(), data.encode())
            if reject:
                self.assertNotEqual(result.returncode, 0)
                return
            self.assertEqual(result.returncode, 0, result.stderr)
            return {name: (out / name).read_bytes() for name in files}

    def backend(self, version="1.0", *, change=None, reject=False):
        files = {
            "pyproject.toml": f'[project]\nname = "aihub-backend"\nversion = "{version}"\n'
            'dependencies = ["torch>=2"]\n[tool.uv]\noverride-dependencies = ["opencv"]\n',
            "uv.lock": 'version = 1\n[[package]]\nname = "torch"\nversion = "1.0"\n'
            'source = { registry = "cu130" }\nwheels = [{ hash = "sha256:abc" }]\n'
            '[[package]]\nname = "aihub-backend"\n'
            f'version = "{version}"\nsource = {{ editable = "." }}\n',
        }
        if change:
            key, before, after = change
            files[key] = files[key].replace(before, after)
        return self.prepare([sys.executable, HERE / "prepare_python_deps.py"], files, reject=reject)

    def test_only_backend_release_is_ignored(self):
        base = self.backend()
        self.assertEqual(base, self.backend("2.0beta"))
        self.assertEqual(base, self.backend("2.0beta", change=("uv.lock", "2.0beta", "2.0b0")))
        for change in [
            ("uv.lock", 'version = "1.0"\nsource = { registry', 'version = "1.1"\nsource = { registry'),
            ("uv.lock", "cu130", "cu131"),
            ("uv.lock", "sha256:abc", "sha256:def"),
            ("pyproject.toml", "opencv", "opencv-headless"),
            ("pyproject.toml", "torch>=2", "torch>=3"),
        ]:
            with self.subTest(change=change):
                self.assertNotEqual(base, self.backend(change=change))

    def test_bad_metadata_stops_the_build(self):
        for change in [
            ("pyproject.toml", "1.0", "2.0"),
            ("uv.lock", "aihub-backend", "other"),
            ("uv.lock", "torch", "aihub-backend"),
            ("pyproject.toml", "[project]", "[invalid"),
        ]:
            with self.subTest(change=change):
                self.backend(change=change, reject=True)

    def frontend(self, version, integrity="sha512:abc", *, reject=False):
        root = {"name": "aihub", "version": version, "workspaces": ["ui", "ui/packages/*"]}
        ui = {"name": "aihub-ui", "version": version, "dependencies": {"core": version}}
        core = {"name": "core", "version": version}
        packages = {
            "": root,
            "ui": ui,
            "ui/packages/core": {"version": "mismatch" if reject else version},
            "node_modules/other": {"version": "1.0.0", "integrity": integrity},
        }
        files = {
            "package.json": root,
            "ui/package.json": ui,
            "ui/packages/core/package.json": core,
            "package-lock.json": {"name": "aihub", "version": version, "packages": packages},
        }
        return self.prepare(
            ["node", HERE / "prepare_node_deps.mjs"],
            {path: json.dumps(value) for path, value in files.items()},
            reject=reject,
        )

    def test_workspace_versions_and_local_references(self):
        base = self.frontend("1.0.0")
        self.assertEqual(base, self.frontend("2.0.0"))
        self.assertNotEqual(base, self.frontend("1.0.0", "sha512:def"))
        self.frontend("1.0.0", reject=True)
