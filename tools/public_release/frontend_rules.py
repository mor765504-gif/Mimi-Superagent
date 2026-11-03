"""Public-export policy for the real frontend; paths are frontend-relative.

The original repository is input only.  Transformations preserve product modules
and replace personal demo content with labelled synthetic examples.  This module
does not approve third-party licenses, publish anything, or rewrite history.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import quote

POLICY_VERSION = 1
RUNTIME_SUFFIXES = {".js", ".mjs", ".css", ".json", ".py"}
ROOT_FILES = {"index.html", "package.json", "package-lock.json", "requirements.txt", ".gitignore"}
CONTRACT_FILES = {
    "contracts/seats.json", "contracts/common/action-map.json",
    "contracts/genui/actions.json", "contracts/genui/blocks.json",
}
TOOL_FILES = {
    "tools/build-feature-registry.mjs", "tools/export-genui-catalog.mjs",
    "tools/run-ui26.py",
}
TEST_FILES = {
    "tests/enterprise_mount.test.mjs", "tests/enterprise_reconnect.test.mjs",
    "tests/import_scope.test.mjs", "tests/features/asr/asr.test.mjs",
    "tests/features/asr/recovery.test.mjs", "tests/features/gu_actions/actions.test.mjs",
    "tests/features/gu_renderer/renderer.test.mjs", "tests/features/target_role/drafts.test.mjs",
    "tests/features/mimi_tasks/client.test.mjs", "tests/features/chat_feedback/feature.test.mjs",
    "tests/features/mimi_memory/feature.test.mjs", "tests/features/mimi_goals/actions.test.mjs",
}
PRIVATE_COMPONENTS = {
    "evidence", "notes", "sessions", "session", "private", "reports", ".local",
    ".git", "__pycache__", "node_modules", ".pytest_cache", ".DS_Store",
}
ORIGINAL_ATLAS_SHA256 = "61690db2f42d11ae5a8e3bf2d8d3952c40920ec104d0e135a230956f0924de8e"
FRAMES = (
    (5.5, 54.5, 420, 385), (413, 54.5, 420, 385), (824, 54.5, 420, 385),
    (9.5, 448.5, 420, 385), (415, 448.5, 420, 385), (825.5, 448.5, 420, 385),
    (7.5, 841.5, 420, 385), (415, 841.5, 420, 385), (825, 841.5, 420, 385),
)


def _path(path: str) -> str:
    path = str(path).replace("\\", "/")
    if path.startswith("frontend/"):
        path = path[len("frontend/"):]
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError("frontend-invalid-path")
    return p.as_posix()


def include(path: str) -> bool:
    """Explicit product roots; historical test artifacts are not product code."""
    path = _path(path)
    p = PurePosixPath(path)
    if re.fullmatch(r"(?i)(?:licen[sc]e|notice|authors|copying|copyright)(?:[._-].*)?", p.name):
        return True
    if any(part in PRIVATE_COMPONENTS for part in p.parts):
        return False
    if path in ROOT_FILES | CONTRACT_FILES | TOOL_FILES | TEST_FILES:
        return True
    if path.startswith("web/"):
        return p.suffix in {".js", ".mjs", ".css"}
    if path.startswith("server/"):
        return p.suffix == ".py"
    if path.startswith("prompts/genui/"):
        return p.name in {"capability.md", "examples.json", "catalog.generated.json", "catalog.generated.md"}
    return False


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def _neutral_atlas() -> str:
    """Original code-generated geometric placeholder, matching all nine crops."""
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1254" height="1254" viewBox="0 0 1254 1254">']
    for i, (x, y, width, height) in enumerate(FRAMES):
        cx, cy = x + width / 2, y + height / 2
        parts.append(f'<g transform="translate({cx} {cy})"><circle r="130" fill="#d9e8e5" stroke="#547f7b" stroke-width="8"/>')
        if i == 8:
            parts.append('<path d="M-60-14h30m60 0h30" fill="none" stroke="#304e4b" stroke-width="12" stroke-linecap="round"/>')
        else:
            parts.append('<circle cx="-43" cy="-14" r="10" fill="#304e4b"/><circle cx="43" cy="-14" r="10" fill="#304e4b"/>')
        mouth = 'M-38 40q38 32 76 0' if i in (0, 6, 7) else 'M-25 45h50'
        parts.append(f'<path d="{mouth}" fill="none" stroke="#304e4b" stroke-width="9" stroke-linecap="round"/></g>')
    parts.append('</svg>')
    return "data:image/svg+xml," + quote("".join(parts), safe="")


def _replace_const(text: str, name: str, value: object) -> str:
    """Replace one audited data literal without evaluating JavaScript."""
    pattern = re.compile(r"(?m)^const " + re.escape(name) + r"\s*=\s*")
    matches = list(pattern.finditer(text))
    if len(matches) != 1:
        raise ValueError("frontend-fixture-shape-changed")
    start = matches[0].end()
    depth = 0
    string = None
    escaped = False
    for end in range(start, len(text)):
        ch = text[end]
        if string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == string:
                string = None
            continue
        if ch in "'\"`":
            string = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth == 0:
            return text[:start] + json.dumps(value, ensure_ascii=False, separators=(",", ":")) + text[end:]
    raise ValueError("frontend-fixture-unclosed")


def neutral_templates() -> dict:
    """No original personal values; fixture IDs and state shapes stay stable."""
    return {
        "SIDES": [{"id": "s1", "name": "示例侧聊", "act": "演示对话入口"}],
        "FEED": [
            {"id": "f1", "url": "https://example.com/", "title": "示例：整理公开资料", "time": "09:00", "src": "演示来源", "kind": "文章", "unread": True, "rate": None, "summary": "这是合成的演示内容。", "points": ["阅读公开资料", "记录关键问题"], "use": "演示内容详情、已读与反馈交互。"},
            {"id": "f2", "title": "示例：安排本周工作", "time": "09:10", "src": "演示来源", "kind": "文章", "unread": True, "rate": None, "summary": "这是合成的计划示例。", "points": ["列出待办", "设置优先级"], "use": "演示计划整理。"},
            {"id": "f3", "title": "示例：检查项目进度", "time": "09:20", "src": "演示来源", "kind": "文章", "unread": False, "rate": None, "summary": "这是合成的进度示例。", "points": ["检查已完成工作", "记录下一步"], "use": "演示进度回顾。"},
        ],
        "TRACK": [
            {"id": "t1", "title": "整理示例资料", "sub": "今天", "done": False},
            {"id": "t2", "title": "回顾演示待办", "sub": "本周", "done": False},
            {"id": "t3", "title": "完成示例草稿", "sub": "待安排", "done": False},
            {"id": "t4", "title": "创建演示目标", "sub": "已完成", "done": True},
        ],
        "GOALS": [
            {"id": "gl1", "title": "完成示例项目", "sub": "演示目标", "steps": [["收集公开资料", 1], ["整理提纲", 1], ["完成草稿", 0], ["复核结果", 0]]},
            {"id": "gl2", "title": "整理示例文件", "sub": "演示目标", "steps": [["创建目录", 1], ["分类文件", 1], ["核对命名", 0], ["记录说明", 0]]},
            {"id": "gl3", "title": "安排示例计划", "sub": "演示目标", "steps": [["列出事项", 1], ["确认顺序", 1], ["设置提醒", 0], ["回顾进度", 0]]},
        ],
        "CONNECT": [
            {"id": "c1", "name": "邮箱", "desc": "演示连接 A", "on": True},
            {"id": "c2", "name": "日历", "desc": "演示连接 B", "on": True},
            {"id": "c3", "name": "资料库", "desc": "演示连接 C", "on": True},
            {"id": "c4", "name": "消息", "desc": "尚未配置", "on": False},
            {"id": "c5", "name": "文件", "desc": "尚未配置", "on": False},
        ],
        "MEMORY": [
            {"id": "m1", "text": "演示用户喜欢简明的回复", "when": "01-01"},
            {"id": "m2", "text": "演示早报安排在工作日", "when": "01-02"},
            {"id": "m3", "text": "演示项目使用公开示例数据", "when": "01-03"},
        ],
        "POOLS": [
            {"n": "演示额度池 A", "v": 62, "note": "合成额度，仅供界面演示"},
            {"n": "演示额度池 B", "v": 85, "note": "合成额度，仅供界面演示"},
            {"n": "演示额度池 C", "v": 18, "note": "合成额度，仅供界面演示"},
            {"n": "演示额度池 D", "v": 91, "note": "合成额度，仅供界面演示"},
        ],
    }


def transform(path: str, text: str) -> str:
    path = _path(path)
    if path in {"tools/build-feature-registry.mjs", "server/app.py"}:
        if text.count("docs/worklines/index.json") != 1:
            raise ValueError("frontend-feature-index-dependency-changed")
        text = text.replace("docs/worklines/index.json", "contracts/features.json")
    if path == "package.json":
        package = json.loads(text)
        package["name"] = "mimi-frontend"
        package["private"] = True
        package["scripts"] = {
            "build": "node tools/build-feature-registry.mjs",
            "start": "python3 tools/serve-public.py",
            "start:fixture": "python3 tools/serve-public.py --fixture",
            "start:integrated": "python3 tools/run-ui26.py",
            "test": "node --test " + " ".join(sorted(TEST_FILES)),
            "test:host": "python3 -m unittest discover -s tests/public -p 'test_*.py'",
            "export:genui": "node tools/export-genui-catalog.mjs",
        }
        return _json(package)
    if path == "package-lock.json":
        lock = json.loads(text)
        lock["name"] = "mimi-frontend"
        if "" in lock.get("packages", {}):
            lock["packages"][""]["name"] = "mimi-frontend"
        return _json(lock)
    if path == "web/shell/prototype.js":
        atlas = re.compile(r"const ATLAS_IMAGE='data:image/png;base64,([^']+)';")
        matches = list(atlas.finditer(text))
        if len(matches) != 1:
            raise ValueError("frontend-embedded-media-shape-changed")
        if hashlib.sha256(base64.b64decode(matches[0].group(1), validate=True)).hexdigest() != ORIGINAL_ATLAS_SHA256:
            raise ValueError("frontend-embedded-media-review-required")
        text = atlas.sub(lambda _: "// Public demo: original geometric placeholder; no imported bitmap metadata.\nconst ATLAS_IMAGE='" + _neutral_atlas() + "';", text)
        for name, value in neutral_templates().items():
            text = _replace_const(text, name, value)
        # Scope the recorded personal display glyph to identity-bearing contexts.
        # Do not replace the same glyph within ordinary descriptive adjectives.
        text, count = re.subn(r"(\{id:'run',name:')[^']+(')", r"\1演示用户\2", text)
        if count != 1:
            raise ValueError("frontend-profile-shape-changed")
        text, root_count = re.subn(r'(<div class="oroot">\$\{youSvg\(30\)\}<span><b>)[^<]+(</b>)', r'\1演示用户\2', text)
        text, greeting_count = re.subn(r'''(const ms=THREADS\[view\]\|\|\[\]; let h=view==='mimi'\?`<div class="hero">\$\{dango\('idle',104,96\)\}<b>)[^<]+(</b>)''', r'\1你好，演示用户\2', text)
        if root_count != 1 or greeting_count != 1:
            raise ValueError("frontend-display-profile-shape-changed")
    if path == "web/features/preferences/feature.js":
        # Font choice remains; use the existing CSS system fallback without a
        # third-party stylesheet request or imported font distribution.
        pattern = re.compile(r"  if \(id === 'kai' && !doc\.getElementById\('kai-css'\)\) \{\n    const link = doc\.createElement\('link'\);\n    link\.id = 'kai-css'; link\.rel = 'stylesheet';\n    link\.href = '[^']+';\n    doc\.head\.appendChild\(link\);\n  \}")
        text, count = pattern.subn("  // Public distribution uses the existing system font fallback.", text)
        if count != 1:
            raise ValueError("frontend-remote-font-loader-shape-changed")
    if path == "web/shared/workshop/lanes.css":
        text = re.sub(r"\A/\*[^\n]*docs/ui/workshop-panel\.html[^\n]*\*/", "/* 工坊细线视图与发消息的光。 */", text)
    return text


README = """# Mimi frontend

This directory contains the real HTML, CSS and JavaScript interface, feature
adapters, and the Python loopback host. Keep the sibling `backend` directory;
the runtime imports its shared integration and Core modules. Personal profiles, historical execution
evidence, host-specific configuration and imported demo artwork are excluded.
The bundled demo data is synthetic. A geometric placeholder replaces the
unverified embedded bitmap without removing the avatar component or its states.

## Run locally

Requires Node.js 18+ and Python 3.11+. Install Python dependencies in a virtual
environment with `python3 -m pip install -r requirements.txt`, then run:

```sh
npm ci
npm run build
npm test
npm run test:host
npm run start:fixture
```

Open http://127.0.0.1:18260/. Fixture mode is explicitly labelled and contains
synthetic demonstration data. `npm start` starts the same UI without fixture
mode; authenticated integrations require a trusted backend binding and are not
claimed to be connected by the local smoke check.

## Connect an integration

The full feature adapters remain in `web/features` and `server/features`.
Use `npm run start:integrated -- --backend <backend-directory> --state-root
<new-state-directory> --factory <trusted-binding.py>` for an explicit local
backend. The binding module must export `build(core_host, root, state_root)`.
See `tools/run-ui26.py --help`; do not use production state for a demo.

The runtime registry is `contracts/features.json`. `npm run export:genui`
regenerates the component catalog from `web/shared/genui/catalog.js` and the
checked-in `prompts/genui` rules/examples. Historical construction records are
not required to build or serve the frontend.

The public tests check selected existing frontend behavior and the local HTTP
host. They do not attest to production services, credentials, browser rendering,
or the original private integration environment.
"""

PUBLIC_HOST_TEST = '''"""Public local smoke: real host, no credentials or remote service calls."""
import importlib.util
import json
from pathlib import Path
import sys
import threading
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT.parent / "backend", ROOT.parent / "backend/core"):
    sys.path.insert(0, str(path))
from server.app import App, create_server


class PublicHostSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = App(ROOT, fixture=True)
        cls.app.register_features()
        cls.server = create_server(cls.app, 0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = "http://127.0.0.1:" + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def test_real_html_and_runtime_modules_are_served(self):
        for path, expected in (("/", b"/web/shell/main.js"),
                               ("/web/shell/main.js", b"import"),
                               ("/web/styles/base.css", b"{")):
            with self.subTest(path=path), urllib.request.urlopen(self.origin + path) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(expected, response.read())

    def test_runtime_registry_and_fixture_label(self):
        expected = json.loads((ROOT / "contracts/features.json").read_text())["lines"]
        available = {item["feature_id"] for item in expected
                     if (ROOT / "server/features" / item["feature_id"] / "feature.py").is_file()}
        with urllib.request.urlopen(self.origin + "/api/health") as response:
            result = json.load(response)
        self.assertTrue(result["fixture"])
        self.assertEqual(set(result["features"]), available)
        self.assertGreater(len(available), 0)


if __name__ == "__main__":
    unittest.main()
'''

PUBLIC_SERVER = '''#!/usr/bin/env python3
"""Run the real frontend host using sibling backend integration modules."""
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent / "backend"
if not BACKEND.is_dir():
    raise SystemExit("Keep the sibling backend directory alongside frontend.")
for path in (ROOT, BACKEND, BACKEND / "core"):
    sys.path.insert(0, str(path))
runpy.run_path(str(ROOT / "server/app.py"), run_name="__main__")
'''


def generated_files(source_root: Path) -> dict[str, str]:
    """Return frontend-relative generated files. Input root is the frontend dir."""
    source_root = Path(source_root)
    index = json.loads((source_root / "docs/worklines/index.json").read_text(encoding="utf-8"))
    lines = []
    seen = set()
    for item in index["lines"]:
        feature_id = item["feature_id"]
        owner = item["id"]
        if not re.fullmatch(r"[a-z][a-z0-9_]*", feature_id) or not re.fullmatch(r"(?:U[0-9]{2}|I0)", owner):
            raise ValueError("frontend-registry-identifier-invalid")
        if feature_id in seen:
            raise ValueError("frontend-registry-identifier-duplicate")
        seen.add(feature_id)
        lines.append({"id": owner, "feature_id": feature_id})
    return {
        "contracts/features.json": _json({"schema_version": 1, "lines": lines}),
        "README.md": README,
        "tests/public/test_host.py": PUBLIC_HOST_TEST,
        "tools/serve-public.py": PUBLIC_SERVER,
    }


def audit_metadata() -> dict:
    return {
        "policy_version": POLICY_VERSION,
        "path_basis": "frontend-relative",
        "input_paths": ["docs/worklines/index.json"],
        "preserved_product_roots": ["web", "server", "contracts", "prompts/genui"],
        "excluded_categories": ["construction-notes", "execution-evidence", "historical-sessions", "host-specific-tests", "private-source-provenance"],
        "substitution_categories": ["personal-display-name", "personal-demo-memories", "personal-demo-tasks", "personal-demo-connections", "unverified-embedded-bitmap"],
        "generated_media": [{"path": "web/shell/prototype.js", "kind": "inline-svg-geometric-placeholder", "source": "authored-in-export-policy", "contains_external_resources": False}],
        "original_embedded_media": [{"path": "web/shell/prototype.js", "kind": "image/png", "sha256": ORIGINAL_ATLAS_SHA256, "metadata_fields": ["sRGB", "ExifOffset", "ColorSpace", "ExifImageWidth", "ExifImageHeight"], "disposition": "exact-hash-replacement"}],
        "smoke_commands": ["npm ci", "npm run build", "npm test", "npm run test:host", "npm run export:genui", "npm run start:fixture"],
        "blockers": ["frontend_human_review_of_remaining_demo_narratives", "frontend_browser_rendering_not_yet_verified"],
    }
