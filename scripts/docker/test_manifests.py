"""Run from the repository root with python -m unittest discover -s scripts/docker."""

import hashlib
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import wheels
from prepare_python_deps import prepare

HERE = Path(__file__).resolve().parent


class ManifestTests(unittest.TestCase):
    def prepare(self, command, files, *, reject=False):
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory)
            out = src / "out"
            for name, data in files.items():
                (src / name).parent.mkdir(parents=True, exist_ok=True)
                (src / name).write_bytes(data.encode())
            result = subprocess.run(
                [*command, src, out], check=False, capture_output=True
            )
            for name, data in files.items():
                self.assertEqual((src / name).read_bytes(), data.encode())
            if reject:
                self.assertNotEqual(result.returncode, 0)
                return
            self.assertEqual(result.returncode, 0, result.stderr)
            return {name: (out / name).read_bytes() for name in files}

    def backend(self, change=None):
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory)
            for name in ["pyproject.toml", "uv.lock"]:
                data = (HERE.parents[1] / "server" / name).read_text("utf-8")
                if change:
                    data = change(name, data)
                (src / name).write_text(data, "utf-8")
            prepare(src, src / "out")
            return (src / "out" / "production.json").read_bytes()

    def test_only_backend_release_is_ignored(self):
        import re

        def bump(_, data):
            return re.sub(r'(version = "\d+\.\d+\.)(\d+)(beta|b0)"',
                          lambda m: f'{m[1]}{int(m[2]) + 1}{m[3]}"', data, count=1)

        base = self.backend()
        self.assertEqual(base, self.backend(bump))
        self.assertEqual(
            base,
            self.backend(
                lambda _, data: (
                    "# comment\n"
                    + data.replace("line-length = 100", "line-length = 123").replace(
                        'description = "', 'description = "changed '
                    )
                )
            ),
        )
        self.assertNotIn(b"pytest==", base)
        self.assertNotIn(b"opencv-python==", base)
        self.assertIn(b"opencv-python-headless==", base)
        self.assertIn(b"cu130", base)

    def test_bad_metadata_stops_the_build(self):
        for old, new in [
            ('name = "aihub-backend"', 'name = "other"'),
            ('"torch>=2.7"', '"torch>=3"'),
            ("[project]", "[invalid"),
        ]:
            with self.subTest(change=old), self.assertRaises(RuntimeError):
                self.backend(
                    lambda name, data, old=old, new=new: (
                        data.replace(old, new) if name == "pyproject.toml" else data
                    )
                )

    def test_linux_coverage(self):
        try:
            from packaging.tags import compatible_tags, cpython_tags
        except ImportError:
            from pip._vendor.packaging.tags import compatible_tags, cpython_tags
        platforms = [f"manylinux_2_{i}_x86_64" for i in range(41, 4, -1)]
        platforms.extend(
            [
                "linux_x86_64",
                "manylinux2014_x86_64",
                "manylinux2010_x86_64",
                "manylinux1_x86_64",
            ]
        )
        tags = [
            *cpython_tags((3, 12), abis=["cp312"], platforms=platforms),
            *compatible_tags((3, 12), "cp312", platforms),
        ]
        env = {
            "sys_platform": "linux",
            "platform_machine": "x86_64",
            "python_full_version": "3.12.13",
        }
        selected = list(wheels.select(json.loads(self.backend()), tags, env))
        self.assertEqual(len(selected), len({p[0] for p in selected}))
        self.assertTrue(
            {"torch", "torchvision", "numpy", "uvloop"} <= {p[0] for p in selected}
        )

    def test_mirror_reuse_and_integrity(self):
        requests = []
        filename = "demo-1-py3-none-any.whl"
        content = b"verified"
        digest = "sha256:" + hashlib.sha256(content).hexdigest()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                if self.path.endswith("/"):
                    self.wfile.write(f'<a href="{filename}">wheel</a>'.encode())
                else:
                    self.wfile.write(content if "good" in self.path else b"wrong")

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        with tempfile.TemporaryDirectory() as folder:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            index = f"http://127.0.0.1:{server.server_port}/"
            args = ("demo", index + "good/" + filename, digest, wheels.PYPI)
            path = wheels.ensure(Path(folder), index + "good", *args)
            self.assertEqual(path.read_bytes(), content)
            wheels.ensure(Path(folder), index + "bad", *args)
            self.assertEqual(len(requests), 2)
            path.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                wheels.ensure(Path(folder), index + "bad", *args)
            self.assertEqual(path.read_bytes(), b"corrupt")
            wheels.ensure(Path(folder), index + "bad", *args[:3], "cuda")
            self.assertEqual(path.read_bytes(), content)

    def frontend(self, version, integrity="sha512:abc", *, reject=False, scripts=None):
        root = {
            "name": "aihub",
            "version": version,
            "workspaces": ["ui", "ui/packages/*"],
        }
        ui = {"name": "aihub-ui", "version": version, "dependencies": {"core": version}}
        core = {"name": "core", "version": version}
        if scripts:
            ui["scripts"] = scripts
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
            "package-lock.json": {
                "name": "aihub",
                "version": version,
                "packages": packages,
            },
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
        self.assertEqual(
            base, self.frontend("1.0.0", scripts={"build": "vite", "test": "test"})
        )
        self.assertNotEqual(
            base, self.frontend("1.0.0", scripts={"postinstall": "node setup.js"})
        )

    def test_build_boundaries(self):
        root = HERE.parents[1]
        server = (root / "Dockerfile.server").read_text("utf-8")
        compose = (root / "docker-compose.yml").read_text("utf-8")
        ui = (root / "Dockerfile.ui").read_text("utf-8")
        for forbidden in (
            "ARG UV_",
            "ENV UV_DEFAULT_INDEX",
            "ARG HTTPS_PROXY",
            "uv lock",
            "COPY server/ ./",
        ):
            self.assertNotIn(forbidden, server)
        self.assertIn("environment: UV_INDEX", compose)
        self.assertIn("type=secret,id=python_index", server)
        self.assertIn("FROM python:3.12.13-slim AS weights", server)
        self.assertNotIn("COPY scripts ./scripts", ui)
        self.assertIn("COPY scripts/i18n-check.mjs", ui)
