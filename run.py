"""跨平台原生启动入口。运行 python run.py，按 Ctrl+C 停止。"""

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
SERVER = ROOT / "server"
NGINX = ROOT / "deploy/nginx"
RUNTIME = ROOT / ".cache/native-nginx"
PYPI = "https://pypi.org/simple"


def build_options(path: Path) -> dict[str, str]:
    """uv 安装前还没有 python-dotenv。只读构建所需的两个 URL，不导出应用密钥。"""
    options = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?(UV_INDEX|BUILD_HTTP_PROXY)\s*=\s*(.*)", line)
        if match:
            key, value = match.groups()
            options[key] = re.split(r"\s+#", value, maxsplit=1)[0].strip().strip("'\"")
    result = {}
    for key in ("UV_INDEX", "BUILD_HTTP_PROXY"):
        value = os.environ.get(key, options.get(key, "")).strip()
        if not value:
            continue
        try:
            url = urlsplit(value)
            valid = url.scheme in ("http", "https") and url.hostname and url.port != 0
        except ValueError:
            valid = False
        if not valid or any(ch.isspace() for ch in value):
            raise RuntimeError(f"{key} 必须是有效的 HTTP 或 HTTPS 地址。")
        result[key] = value
    return result


def build_env(options: dict[str, str], *, python: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    # uv 将 UV_INDEX 解释为额外索引，AIHUB 的同名选项表示默认索引。
    env.pop("UV_INDEX", None)
    env.pop("BUILD_HTTP_PROXY", None)
    if python:
        env.pop("UV_INDEX_URL", None)
        env["UV_DEFAULT_INDEX"] = options.get("UV_INDEX", PYPI)
    if proxy := options.get("BUILD_HTTP_PROXY"):
        env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, http_proxy=proxy, https_proxy=proxy)
    return env


def console_env() -> dict[str, str]:
    # 重定向到文件或管道时，子进程沿用启动器的输出编码。
    return {**os.environ, "PYTHONIOENCODING": sys.stdout.encoding or "utf-8"}


def run_step(label: str, command: list[str], cwd: Path, verbose: bool, *,
             env: dict[str, str] | None = None) -> None:
    print(f"{label}…", flush=True)
    started = time.monotonic()
    child_env = dict(os.environ if env is None else env)
    child_env["PYTHONIOENCODING"] = (sys.stdout.encoding or "utf-8") if verbose else "utf-8"
    if verbose:
        sp.run(command, cwd=cwd, check=True, env=child_env)
    else:
        # 子进程在 Windows 重定向输出时也使用 UTF-8，保留失败时的完整诊断。
        result = sp.run(
            command,
            cwd=cwd,
            check=False,
            env=child_env,
            stdout=sp.PIPE,
            stderr=sp.STDOUT,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode:
            print(result.stdout, file=sys.stderr, flush=True)
            raise RuntimeError(f"{label}失败（退出码 {result.returncode}）。")
        warnings = re.compile(r"\b(?:warn(?:ing)?|error|fatal)\b|\(!\)|警告|注意|失败", re.IGNORECASE)
        for line in result.stdout.splitlines():
            # 翻译检查会在末尾汇总未使用的词条。
            if warnings.search(line) and not line.startswith("[warn] 未被使用:"):
                print(line, file=sys.stderr, flush=True)
    print(f"{label}完成（{time.monotonic() - started:.1f} 秒）", flush=True)


def ui_dependency_state(lock: Path) -> tuple[str, dict]:
    """只记录安装输入，忽略项目自身的版本号和构建命令。"""
    data = json.loads(lock.read_text(encoding="utf-8"))
    packages = data["packages"]
    manifests = {}
    fields = (
        "name", "workspaces", "dependencies", "devDependencies", "optionalDependencies",
        "peerDependencies", "overrides", "allowScripts",
    )
    paths = [ROOT / "package.json", ROOT / "ui/package.json", *ROOT.glob("ui/packages/*/package.json")]
    for path in paths:
        key = path.parent.relative_to(ROOT).as_posix() if path.parent != ROOT else ""
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifests[key] = {field: manifest[field] for field in fields if field in manifest}
        if key in packages:
            packages[key].pop("version", None)
    data.pop("version", None)
    content = json.dumps([data, manifests], sort_keys=True).encode()
    return hashlib.sha256(content).hexdigest(), packages


def matches_existing_install(packages: dict, installed: Path) -> bool:
    """首次使用新版启动器时核对 npm 已安装清单，兼容平台可选包。"""
    try:
        actual = json.loads(installed.read_text(encoding="utf-8"))["packages"]
        if not isinstance(actual, dict) or not actual or actual.keys() - packages.keys():
            return False
        for path, expected in packages.items():
            if not path or expected.get("extraneous"):
                continue
            if path not in actual:
                if expected.get("optional"):
                    continue
                return False
            entry = actual[path]
            if not isinstance(entry, dict):
                return False
            if "node_modules/" not in path:
                entry.pop("version", None)
            # npm 的隐藏锁文件有时会省略 peer 标记。
            if {k: v for k, v in entry.items() if k != "peer"} != {
                k: v for k, v in expected.items() if k != "peer"
            }:
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def prepare_ui(skip: bool, rebuild: bool, verbose: bool = False, *,
               env: dict[str, str] | None = None) -> None:
    index = ROOT / "ui/dist/index.html"
    if skip:
        if not index.is_file():
            raise RuntimeError("缺少 ui/dist/index.html，请去掉 --skip-build。")
        print("按参数复用已构建的前端。", flush=True)
        return
    lock = ROOT / "package-lock.json"
    installed = ROOT / "node_modules/.package-lock.json"
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("前端构建需要 Node.js 和 npm。")
    fingerprint, packages = ui_dependency_state(lock)
    stamp = installed.with_name(".aihub-dependencies")
    ready = installed.is_file() and shutil.which("vite", path=str(ROOT / "node_modules/.bin")) is not None
    if ready and stamp.is_file():
        ready = stamp.read_bytes() == fingerprint.encode()
    elif ready:
        ready = matches_existing_install(packages, installed)
    if not ready:
        run_step("安装前端依赖", [npm, "ci"], ROOT, verbose, env=env)
        rebuild = True
    if not ready or not stamp.is_file():
        stamp.write_bytes(fingerprint.encode())

    if not rebuild and index.exists():
        # 检查被删除的文件及源码更新，忽略构建产物和依赖目录。
        modified = index.stat().st_mtime_ns
        inputs = [lock, ROOT / "package.json", ROOT / "scripts/i18n-check.mjs"]
        for directory, dirs, files in os.walk(ROOT / "ui"):
            dirs[:] = [d for d in dirs if d not in {"dist", "node_modules", "build", ".cache"}]
            inputs.extend(Path(directory) / f for f in files if not f.endswith(".tsbuildinfo"))
            inputs.extend(Path(directory) / d for d in dirs)
        if all(p.stat().st_mtime_ns <= modified for p in inputs):
            print("前端无变更，复用 ui/dist。", flush=True)
            return
    run_step("构建前端", [npm, "run", "build"], ROOT, verbose, env=env)


def check_port(host: str, port: int) -> None:
    try:
        family, _, _, _, addr = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
        with socket.socket(family) as sock:
            if hasattr(socket, "SO_REUSEPORT"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(addr)
            sock.listen()
    except OSError as exc:
        raise RuntimeError(f"{host}:{port} 不可用，请检查是否已启动或修改根 .env。") from exc


def nginx_files(home: str) -> tuple[str, Path]:
    prefix = ROOT / Path(home).expanduser() if home else None
    search = os.pathsep.join(str(prefix / d) for d in ("", "sbin", "bin")) if prefix else None
    exe = shutil.which("nginx", path=search)
    if not exe:
        raise RuntimeError("未找到 nginx，请检查 PATH 或在根 .env 设置 NGINX_HOME。")
    folder = Path(exe).resolve().parent
    for base in (prefix, folder, folder.parent, Path("/etc/nginx"), Path("/usr/local/etc/nginx")):
        if base:
            for rel in ("conf/mime.types", "mime.types", "etc/nginx/mime.types"):
                if (base / rel).is_file():
                    return exe, base / rel
    raise RuntimeError("未找到 nginx 的 mime.types，请检查 NGINX_HOME 和 Nginx 安装。")


def prepare_nginx(
    home: str, upstream: str, port: int, public_port: int, verbose: bool = False
) -> list[str]:
    exe, mime = nginx_files(home)
    if not re.fullmatch(r"[a-zA-Z0-9._-]+|[a-fA-F0-9:]+", upstream):
        raise RuntimeError("请检查后端主机名或 IP 地址。")
    address = f"[{upstream}]:{port}" if ":" in upstream else f"{upstream}:{port}"
    dist = (ROOT / "ui/dist").as_posix()
    if any(c in dist for c in '"$\\\r\n'):
        raise RuntimeError("项目目录含有 Nginx 路径不支持的字符。")
    site = (NGINX / "conf.d/aihub.conf").read_text(encoding="utf-8")
    replacements = {
        "root /usr/share/nginx/html;": f'root "{dist}";',
        "server server:8091;": f"server {address};",
        "listen 8080;": f"listen {public_port};",
        "include /etc/nginx/mime.types;": "include mime.types;",
        "proxy_temp_path /tmp/nginx 1 2;": "proxy_temp_path temp/api 1 2;",
    }
    for anchor, value in replacements.items():
        if site.count(anchor) != 1:
            raise RuntimeError(f"Nginx 站点模板中的指令缺失或重复：{anchor}")
        site = site.replace(anchor, value)

    conf = RUNTIME / "conf"
    for directory in (conf, RUNTIME / "logs", RUNTIME / "temp"):
        directory.mkdir(parents=True, exist_ok=True)
    main = (NGINX / "native/nginx.conf").read_text(encoding="utf-8")
    if os.name == "nt":
        # Windows 的 Nginx 仅一个 worker 实际处理连接，避免退出时残留多余进程。
        main = main.replace("worker_processes auto;", "worker_processes 1;")
    (conf / "nginx.conf").write_text(main, encoding="utf-8")
    shutil.copyfile(mime, conf / "mime.types")
    (conf / "aihub.conf").write_text(site, encoding="utf-8")
    nginx = [exe, "-p", RUNTIME.as_posix() + "/", "-c", "conf/nginx.conf", "-e", "stderr"]
    sp.run([*nginx, "-t"] if verbose else [*nginx, "-t", "-q"], cwd=RUNTIME, check=True)
    return nginx


def wait_ready(process: sp.Popen, host: str, port: int, path: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"服务提前退出，请检查端口 {port} 和上方日志。")
        client = http.client.HTTPConnection(host, port, timeout=2)
        try:
            client.request("GET", path, headers={"Host": f"aihub.local:{port}"})
            response = client.getresponse()
            if response.status == 200:
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            client.close()
        time.sleep(0.25)
    raise RuntimeError(f"服务未就绪，检查 {host}:{port}{path}。")


def stop_process(process: sp.Popen, timeout: int) -> None:
    try:
        process.wait(timeout=timeout)
    except sp.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except sp.TimeoutExpired:
            process.kill()
            process.wait()


def sync_backend(options: dict[str, str], verbose: bool) -> None:
    env = build_env(options, python=True)
    sync = ["uv", "sync", "--frozen", "--extra", "train", "--inexact"]
    # 两个 ONNX wheel 安装到同一路径，升级时需恢复 GPU 版本的文件。
    venv = SERVER / ".venv"
    env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    python = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    cpu = any(venv.glob("Lib/site-packages/onnxruntime-*.dist-info")) or any(
        venv.glob("lib/python*/site-packages/onnxruntime-*.dist-info")
    )

    def install(directory: Path) -> None:
        if cpu:
            run_step("移除旧版 ONNX CPU 依赖", ["uv", "pip", "uninstall", "--python", python, "onnxruntime"],
                     SERVER, verbose, env=env)
            sync.extend(["--reinstall-package", "onnxruntime-gpu"])
        run_step("检查后端依赖", sync, directory, verbose, env=env)

    if env["UV_DEFAULT_INDEX"].rstrip("/") == PYPI:
        install(SERVER)
        return

    # --frozen 会使用锁文件中的绝对下载地址。换源只重解临时副本，不能改写仓库锁文件。
    with tempfile.TemporaryDirectory(prefix="aihub-uv-") as tmp:
        work = Path(tmp)
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copyfile(SERVER / name, work / name)
        run_step("核对镜像源依赖", ["uv", "lock"], work, verbose, env=env)

        def versions(directory: Path) -> list[tuple[str, str]]:
            lock = tomllib.loads((directory / "uv.lock").read_text(encoding="utf-8"))
            return sorted((p["name"], p["version"]) for p in lock["package"])

        if versions(work) != versions(SERVER):
            raise RuntimeError("镜像源解析的依赖版本与 server/uv.lock 不一致，请检查 UV_INDEX。")
        sync.append("--no-install-project")
        install(work)
        run_step("安装后端项目", ["uv", "pip", "install", "--python", python, "--no-deps", "-e", "."],
                 SERVER, verbose, env=env)


def start(args: argparse.Namespace) -> None:
    env = ROOT / ".env"
    if not env.exists():
        shutil.copyfile(ROOT / ".env.native.example", env)
        raise RuntimeError("已生成根 .env，请填写数据库和 JWT_SECRET 并检查 Nginx 路径后重试。")

    # 使用项目环境加载配置，启动入口本身只依赖 Python 标准库。
    if not shutil.which("uv"):
        raise RuntimeError("请先安装 uv，并确认终端可以运行 uv。")
    options = build_options(env)
    if not args.skip_sync:
        sync_backend(options, args.verbose)
    config = sp.check_output(
        [
            "uv",
            "run",
            "--no-sync",
            "python",
            "-c",
            """
import json, sys
from dotenv import dotenv_values
from app.cli import settings, lan_ip, PROJECT_ROOT
env = dotenv_values(PROJECT_ROOT / ".env", encoding="utf-8-sig")
if not all(env.get(key) and 'CHANGE_ME' not in env[key] for key in ('DATABASE_URL', 'JWT_SECRET')):
    raise SystemExit("请按 .env.native.example 配置根 .env 中的数据库和 JWT_SECRET。")
print(json.dumps([sys.executable, env.get('NGINX_HOME') or '', settings.aihub_host, settings.aihub_port,
                  settings.aihub_public_ip or lan_ip(), settings.aihub_public_port or 8080]))
""",
        ],
        cwd=SERVER,
    )
    python, home, host, port, public_ip, public_port = json.loads(config)
    host = args.host or host
    port = args.port if args.port is not None else port
    upstream = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    if port == public_port or not 1 <= port <= 65535:
        raise RuntimeError("请检查后端端口，必须在 1 到 65535 之间且与 Nginx 端口不同。")
    check_port(host, port)
    check_port("0.0.0.0", public_port)
    nginx = prepare_nginx(home, upstream, port, public_port, args.verbose)
    prepare_ui(args.skip_build, args.rebuild, args.verbose, env=build_env(options))
    cli = [python, "-m", "app.cli"]
    if not args.skip_init:
        run_step("准备数据目录和数据库", [*cli, "init"], SERVER, args.verbose)

    print("启动后端和 Nginx…", flush=True)
    command = [*cli, "run", "--host", host, "--port", str(port)]
    if not args.verbose:
        command.append("--quiet")
    api = sp.Popen(command, cwd=SERVER, env=console_env())
    proxy = None
    try:
        wait_ready(api, upstream, port, "/api/health")
        proxy = sp.Popen(nginx, cwd=RUNTIME, start_new_session=True)
        wait_ready(proxy, "127.0.0.1", public_port, "/")
        wait_ready(proxy, "127.0.0.1", public_port, "/api/health")
        print(f"\nAIHUB 已就绪  http://{public_ip}:{public_port}  按 Ctrl+C 停止。", flush=True)
        while api.poll() is None and proxy.poll() is None:
            time.sleep(0.5)
        raise RuntimeError("后端或 Nginx 已退出，请检查日志。")
    finally:
        try:
            if proxy is not None and proxy.poll() is None:
                try:
                    sp.run(
                        [*nginx, "-s", "quit"],
                        cwd=RUNTIME,
                        timeout=5,
                        check=False,
                    )
                finally:
                    stop_process(proxy, 10)
        finally:
            stop_process(api, 5)
        print("AIHUB 已停止。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    builds = parser.add_mutually_exclusive_group()
    builds.add_argument("--rebuild", action="store_true", help="强制重建前端")
    builds.add_argument("--skip-build", action="store_true", help="复用已有前端")
    parser.add_argument("--skip-sync", action="store_true", help="复用已安装的后端依赖")
    parser.add_argument("--skip-init", action="store_true", help="跳过数据库初始化")
    parser.add_argument("--verbose", action="store_true", help="显示完整启动输出和请求日志")
    parser.add_argument("--host", help="临时覆盖后端监听地址")
    parser.add_argument("--port", type=int, help="临时覆盖后端端口")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        start(parser.parse_args())
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(str(error))
