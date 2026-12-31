"""Run from the repository root with server/.venv/Scripts/python -m unittest discover -s tests."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run

sys.path.insert(0, str(run.SERVER))
from app.core.config import BACKEND_DIR, PROJECT_ROOT, Settings  # noqa: E402


class NativeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def test_templates(self):
        def fields(name):
            path = run.ROOT / f".env.{name}.example"
            self.assertEqual(run.build_options(path), {})
            return dict(line.split("=", 1) for line in path.read_text("utf8").splitlines()
                        if line and not line.startswith("#"))

        native, docker = fields("native"), fields("docker")
        self.assertEqual(native.keys() - docker.keys(),
                         {"NGINX_HOME", "AIHUB_HOST", "AIHUB_PORT", "DATABASE_URL"})
        self.assertEqual(docker.keys() - native.keys(), {"POSTGRES_USER", "POSTGRES_DB"})
        for key in native.keys() & docker.keys():
            self.assertEqual(native[key], docker[key], key)
        self.assertFalse(Settings(_env_file=None).allow_registration)

    def test_build_options(self):
        path = self.directory / ".env"
        path.write_text('JWT_SECRET=private\nexport UV_INDEX="https://example.org/simple" # mirror\n'
                        'BUILD_HTTP_PROXY=http://127.0.0.1:7890\n', encoding="utf-8-sig")
        options = run.build_options(path)
        self.assertEqual(set(options), {"UV_INDEX", "BUILD_HTTP_PROXY"})
        env = run.build_env(options, python=True)
        self.assertEqual(env["UV_DEFAULT_INDEX"], "https://example.org/simple")
        self.assertNotIn("UV_INDEX", env)
        self.assertNotIn("JWT_SECRET", env)
        self.assertEqual(run.build_env(options)["HTTPS_PROXY"], "http://127.0.0.1:7890")
        self.assertNotIn("HTTPS_PROXY", os.environ)
        os.environ["UV_INDEX"] = ""
        self.assertEqual(run.build_env(run.build_options(path), python=True)["UV_DEFAULT_INDEX"], run.PYPI)
        os.environ["UV_INDEX"] = "invalid"
        with self.assertRaisesRegex(RuntimeError, "UV_INDEX"):
            run.build_options(path)

    def test_directories(self):
        s = Settings(_env_file=None, aihub_data_dir="tmp/tree", aihub_share_dir="shared",
                     models_root="custom")
        root = PROJECT_ROOT / "tmp/tree"
        self.assertEqual(Path(s.share_root), PROJECT_ROOT / "shared")
        self.assertEqual(Path(s.models_root), BACKEND_DIR / "custom")
        self.assertEqual(s.images_root, root / "images")
        self.assertEqual(Path(s.training_root), root / "runs")
        self.assertEqual(Path(s.datasets_root), root / "datasets")
        self.assertEqual(s.assets_root, root / "guides")
        self.assertEqual(Path(s.branding_root), root / "branding")
        self.assertEqual(Path(s.covers_root), root / "covers")
        old = Settings(_env_file=None, data_root="./data", share_root="legacy")
        self.assertEqual(Path(old.data_root), BACKEND_DIR / "data")
        self.assertEqual(Path(old.share_root), BACKEND_DIR / "legacy")

    def test_sync(self):
        mirror = {"UV_INDEX": "https://example.org/simple"}
        lock = self.directory / "uv.lock"
        lock.write_text('[[package]]\nname="demo"\nversion="1"\n')
        (self.directory / "pyproject.toml").write_text("[project]\n")
        with patch.object(run, "SERVER", self.directory), patch.object(run, "run_step") as step:
            run.sync_backend({}, False)
            self.assertEqual(step.call_count, 1)
            self.assertIn("--frozen", step.call_args.args[1])
            step.reset_mock()
            run.sync_backend(mirror, False)
            resolve, sync, project = step.call_args_list
            self.assertNotEqual(resolve.args[2], self.directory)
            self.assertIn("--no-install-project", sync.args[1])
            self.assertIn("--no-deps", project.args[1])
            self.assertEqual(project.args[2], self.directory)

            def drift(label, command, cwd, verbose, *, env):
                self.assertEqual(command, ["uv", "lock"])
                (cwd / "uv.lock").write_text('[[package]]\nname="demo"\nversion="2"\n')

            step.side_effect = drift
            with self.assertRaisesRegex(RuntimeError, "UV_INDEX"):
                run.sync_backend(mirror, False)
            self.assertIn('version="1"', lock.read_text())
