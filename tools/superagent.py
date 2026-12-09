#!/usr/bin/env python3
"""Prepare and check the paired Mimi sources without changing product code."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def backend_root(root):
    """Select the canonical layout only from its explicit, validated lock marker."""
    lock = root / "sources.lock.json"
    data = json.loads(lock.read_text()) if lock.is_file() else {}
    canonical = data.get("canonical")
    if canonical is not None:
        if canonical.get("layout") != "canonical" or canonical.get("path_mapping") != {
                "backend": ".", "frontend": "frontend", "mac": "mac"}:
            raise ValueError("Invalid canonical source path mapping")
        if (root / "backend").exists() or (root / "backend").is_symlink():
            raise ValueError("Canonical source contains a duplicate backend")
        return root
    if (root / "core/assisthub_core").exists():
        raise ValueError("Canonical source requires explicit sources.lock.json marker")
    return root / "backend"


def layout(root):
    frontend, backend = root / "frontend", backend_root(root)
    for path in (frontend / "package.json", backend / "core/assisthub_core"):
        if not path.exists():
            raise ValueError(f"Missing paired source: {path}")
    return frontend, backend


def prepare(root):
    frontend, backend = layout(root)
    local = frontend / ".local"
    if local.is_symlink() or (local.exists() and not local.is_dir()):
        raise ValueError(f"Preserving user path: {local}")
    link = local / "backend"
    if backend == root:
        # Canonical callers pass the backend explicitly. Never link the private
        # repository into frontend/.local or into a release distribution.
        if link.exists() or link.is_symlink():
            raise ValueError(f"Canonical layout requires removing obsolete link: {link}")
        print("READY canonical backend at repository root", flush=True)
        return frontend, backend
    if link.is_symlink():
        if link.resolve() != backend.resolve():
            raise ValueError(f"Preserving user path: {link}")
    elif link.exists():
        raise ValueError(f"Preserving user path: {link}")
    else:
        local.mkdir(exist_ok=True)
        link.symlink_to("../../backend", target_is_directory=True)
    print("READY frontend/.local/backend -> " + os.readlink(link), flush=True)
    return frontend, backend


def sources(root):
    path = root / "sources.lock.json"
    if not path.exists():
        marker = root / "release-layout.json"
        expected = {"format_version": 1, "layout": "paired",
                    "path_mapping": {"backend": "backend", "frontend": "frontend", "mac": "mac"}}
        if marker.is_symlink() or not marker.is_file() or json.loads(marker.read_text()) != expected:
            raise ValueError("Missing source lock or validated release-layout.json")
        layout(root)
        print("Paired release distribution. Source provenance is retained in the private export report.")
        return expected
    try:
        data = json.loads(path.read_text())
        if data["format_version"] != 1:
            raise ValueError("unsupported source lock")
        for name in ("backend", "frontend"):
            source = data["sources"][name]
            if not isinstance(source["repo"], str) or not source["repo"]:
                raise ValueError("missing source repository")
            if not all(isinstance(source[key], str) and re.fullmatch(r"[0-9a-f]{40}", source[key]) for key in ("ref", "tree")):
                raise ValueError("invalid source object ID")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"无效或缺失的来源锁：{path}") from error
    if "canonical" in data:
        backend_root(root)  # Validate the binding before showing historical pins.
        print("canonical source: " + data["canonical"]["repository"] +
              " (backend=., frontend=frontend, mac=mac)")
        print("Historical import pins follow. Current release provenance uses the frozen source SHA.")
    for name in ("backend", "frontend"):
        source = data["sources"][name]
        print(f"{name}: {source['repo']} @ {source['ref']} (import tree {source['tree']})")
    return data


def python_runtime(value):
    executable = shutil.which(value)
    if not executable:
        raise ValueError(f"找不到 Python：{value}；使用 --python 指定已安装的 Python 3.11+。")
    # Keep venv symlinks intact: resolving them would discard the venv packages.
    executable = str(Path(executable).absolute())
    env = dict(os.environ)
    env["PATH"] = str(Path(executable).parent) + os.pathsep + env.get("PATH", "")
    env["UI26_PYTHON"] = executable
    probe = """
import importlib, sys
if sys.version_info < (3, 11):
    print('Python 3.11+ required'); raise SystemExit(1)
missing = []
for name in ('httpx', 'yaml'):
    try: importlib.import_module(name)
    except ImportError: missing.append(name)
if missing:
    print('Missing Python modules: ' + ', '.join(missing)); raise SystemExit(1)
"""
    result = subprocess.run([executable, "-c", probe], env=env, text=True, capture_output=True)
    if result.returncode:
        detail = result.stdout.strip() or "Python 运行时检查失败"
        raise ValueError(f"{detail}。在隔离环境安装：{shlex.quote(executable)} -m pip install -r requirements-convergence.txt")
    return executable, env


def run(command, *, cwd, env):
    print("RUN " + shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env)
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, command)


def check(root, python):
    sources(root)
    frontend, backend = prepare(root)
    executable, env = python_runtime(python)
    for name in ("node", "npm", "python3"):
        if not shutil.which(name, path=env["PATH"]):
            raise ValueError(f"缺少命令 {name}；安装 Node.js/npm，并确保 Python 3.11+ 的 python3 在 PATH 中。")
    # package.json's npm test invokes python3; select it from the chosen runtime.
    python_runtime(shutil.which("python3", path=env["PATH"]))
    env["D03_BACKEND_ROOT"] = str(backend)
    smoke = frontend / "tests/integration/d03_finance_backend_contract.py"
    if not smoke.is_file():
        raise ValueError(f"缺少跨边界检查：{smoke}")
    run(["npm", "run", "build"], cwd=frontend, env=env)
    run(["npm", "test"], cwd=frontend, env=env)
    run([executable, "-B", str(smoke), "-v"], cwd=frontend, env=env)
    run([executable, "-B", str(root / "tools/check_mcp_lifecycle.py")], cwd=root, env=env)
    print("PASS 构建、前端基础测试、D03 金融配套与 MCP 必跑门禁；不代表生产验收。")


def launch(root, args):
    frontend, backend = prepare(root)
    executable, env = python_runtime(args.python)
    fixture = args.command == "fixture"
    factory = frontend / "tests/integration/ui26/isolated_host.py" if fixture else Path(args.factory).expanduser().resolve()
    launcher = frontend / "tools/run-ui26.py"
    for path in (launcher, factory):
        if not path.is_file():
            raise ValueError(f"缺少启动文件：{path}")
    state = Path(args.state_root).expanduser().resolve()
    command = [executable, str(launcher), "--python", executable,
               "--backend", str(backend), "--state-root", str(state),
               "--factory", str(factory), "--port", str(args.port)]
    if fixture:
        command.append("--test-config")
        print("FIXTURE：使用合成身份和外部协议替身，不能作为真实服务或生产验收。", flush=True)
    else:
        print("HOST FACTORY：使用显式宿主绑定和隔离状态；未启动生产调度器。", flush=True)
    run(command, cwd=frontend, env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="验证源码布局并准备配套运行路径")
    commands.add_parser("sources", help="显示 sources.lock.json 中的导入基线")
    check_parser = commands.add_parser("check", help="构建、基础测试与跨边界金融检查")
    default_python = os.environ.get("UI26_PYTHON", sys.executable)
    check_parser.add_argument("--python", default=default_python)
    for name in ("fixture", "live"):
        command = commands.add_parser(name, help="显式 fixture" if name == "fixture" else "显式用户宿主 factory")
        command.add_argument("--python", default=default_python)
        command.add_argument("--state-root", required=True, help="独立状态目录；原启动器校验所有权")
        command.add_argument("--port", type=int, choices=range(18260, 18270), default=18260)
        if name == "live":
            command.add_argument("--factory", required=True, help="可信 build(core_host, root, state_root) 模块路径")
    args = parser.parse_args()
    try:
        if args.command == "prepare": prepare(ROOT)
        elif args.command == "sources": sources(ROOT)
        elif args.command == "check": check(ROOT, args.python)
        else: launch(ROOT, args)
    except (ValueError, OSError) as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"FAIL {shlex.join(error.cmd)} (exit {error.returncode})", file=sys.stderr)
        return error.returncode if error.returncode > 0 else 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
