"""V17R-W07 CI Hygiene & Real-Entry Convergence Regression Tests.

Covers:
1. Core `CONFIG_KEYS` registration of `ASSISTHUB_SEARCH_MEDIA_TOOLS`, `adapters/**/tests/`
   fixture exclusion in `core/tests/test_config_keys.py`, and absence of synthetic
   unregistered `ASSISTHUB_*` canary literals in plugin_gateway tests.
2. `requirements-convergence.txt` runtime third-party import coverage across
   `deploy/mimi_cli/*.py` (including `python-dotenv` for `mimi_onboarding.py`).
3. `frontend/web/styles/mimi-rebuild.css` selector scoping so `.enterprise-surface`
   `min-height: 34px` preserves modal/primary buttons while respecting inline `height`
   (`23.25px` in `MCP meetings` `join-browser.mjs`) and `#workspace-bar` toolbar buttons.
4. Canonical worktree temporary symlink hygiene (`frontend/.local/backend` absent).
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import re
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPO_ROOT / "backend" if (REPO_ROOT / "backend" / "core").is_dir() else REPO_ROOT
CORE_DIR = BACKEND_ROOT / "core"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from assisthub_core.contracts import CONFIG_KEYS  # noqa: E402


DIST_TO_IMPORT_MODULES: dict[str, tuple[str, ...]] = {
    "httpx": ("httpx",),
    "pyyaml": ("yaml",),
    "python-dotenv": ("dotenv",),
    "mcp": ("mcp",),
    "pdfplumber": ("pdfplumber",),
    "pypdf": ("pypdf",),
    "playwright": ("playwright",),
    "faster-whisper": ("faster_whisper",),
    "av": ("av",),
    "lxml": ("lxml",),
}

# Modules provided by the repository or by the Hermes kernel host when native monkeypatches execute.
INTERNAL_OR_HERMES_HOST_MODULES: frozenset[str] = frozenset(
    {
        "assisthub_core",
        "adapters",
        "deploy",
        "engineering",
        "server",
        "frontend",
        "aiohttp",
        "agent",
        "cron",
        "environments",
        "gateway",
        "hermes_cli",
        "hermes_constants",
        "hermes_state",
        "hermes_time",
        "mimi_orchestration",
        "mimi_tavern",
        "model_tools",
        "run_agent",
        "tools",
        "toolsets",
        "ui26_message_identity",
        "ui26_native_turn",
        "ui26_preferences",
        "ui26_rating",
        "ui26_scoring",
        "bili_api",
        "bili_job",
    }
)


def _parse_requirements_file(req_path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for raw_line in req_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "==" in line:
            pkg, ver = line.split("==", 1)
            pins[pkg.strip().lower()] = ver.strip()
        else:
            pins[re.split(r"[<>=!~;\s]", line, maxsplit=1)[0].strip().lower()] = ""
    return pins


def _extract_css_rule_blocks(css_text: str) -> list[tuple[str, str]]:
    """Extract top-level and nested non-media selector -> declaration blocks after stripping comments."""
    cleaned = re.sub(r"/\*[\s\S]*?\*/", "", css_text)
    blocks: list[tuple[str, str]] = []
    for match in re.finditer(r"([^{}@]+)\{([^{}]*)\}", cleaned):
        selector = " ".join(match.group(1).strip().split())
        body = match.group(2).strip()
        if selector:
            blocks.append((selector, body))
    return blocks


class TestV17RW07CiHygiene(unittest.TestCase):
    def test_config_keys_registration_and_test_fixture_hygiene(self) -> None:
        self.assertIn("ASSISTHUB_SEARCH_MEDIA_TOOLS", CONFIG_KEYS)
        self.assertTrue(CONFIG_KEYS["ASSISTHUB_SEARCH_MEDIA_TOOLS"].strip())

        cfg_test_path = CORE_DIR / "tests" / "test_config_keys.py"
        spec = importlib.util.spec_from_file_location("_w07_test_config_keys", cfg_test_path)
        assert spec is not None and spec.loader is not None
        cfg_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cfg_mod)

        used_in_prod = cfg_mod.scan_used_config_keys()
        self.assertIn("ASSISTHUB_SEARCH_MEDIA_TOOLS", used_in_prod)
        self.assertEqual(sorted(used_in_prod - set(CONFIG_KEYS)), [])

        # Also verify plugin_gateway W05 & W11 test files have zero unregistered ASSISTHUB_* literals
        pattern = re.compile(r"""["'](ASSISTHUB_[A-Z0-9_]+)["']""")
        for rel in (
            "adapters/plugin_gateway/tests/test_w05_mcp_manager.py",
            "adapters/plugin_gateway/tests/test_w11_verticals.py",
        ):
            target = BACKEND_ROOT / rel
            found = set(pattern.findall(target.read_text(encoding="utf-8")))
            self.assertEqual(sorted(found - set(CONFIG_KEYS)), [], f"Unregistered ASSISTHUB_* key in {rel}")

    def test_requirements_convergence_covers_python_dotenv_and_mimi_cli_imports(self) -> None:
        req_path = REPO_ROOT / "requirements-convergence.txt"
        self.assertTrue(req_path.is_file(), f"Missing {req_path}")
        pins = _parse_requirements_file(req_path)
        self.assertIn("python-dotenv", pins)
        self.assertEqual(pins["python-dotenv"], "1.2.4")

        # Verify version matches ci-requirements.lock
        lock_path = BACKEND_ROOT / "adapters" / "secretary_school" / "ci-requirements.lock"
        if lock_path.is_file():
            self.assertIn(f"python-dotenv=={pins['python-dotenv']}", lock_path.read_text(encoding="utf-8"))

        covered_modules: set[str] = set()
        for dist_name in pins:
            covered_modules.update(DIST_TO_IMPORT_MODULES.get(dist_name, (dist_name.replace("-", "_"),)))

        mimi_cli_dir = BACKEND_ROOT / "deploy" / "mimi_cli"
        local_sibling_modules = {p.stem for p in mimi_cli_dir.glob("*.py")}
        stdlib_names = set(sys.stdlib_module_names)

        uncovered: list[tuple[str, str]] = []
        seen_dotenv = False
        for py_file in sorted(mimi_cli_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=py_file.name)
            for node in ast.walk(tree):
                top_mods: list[str] = []
                if isinstance(node, ast.Import):
                    top_mods = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                    top_mods = [node.module.split(".")[0]]
                for mod in top_mods:
                    if mod == "dotenv":
                        seen_dotenv = True
                    if (
                        mod in stdlib_names
                        or mod in INTERNAL_OR_HERMES_HOST_MODULES
                        or mod in local_sibling_modules
                    ):
                        continue
                    if mod not in covered_modules:
                        uncovered.append((py_file.name, mod))

        self.assertTrue(seen_dotenv, "Expected mimi_onboarding.py to import dotenv")
        self.assertEqual(uncovered, [], f"Uncovered third-party imports in deploy/mimi_cli: {uncovered}")

    def test_mimi_rebuild_css_scopes_enterprise_button_min_height_for_meetings_and_workspace_bar(self) -> None:
        css_path = REPO_ROOT / "frontend" / "web" / "styles" / "mimi-rebuild.css"
        self.assertTrue(css_path.is_file(), f"Missing {css_path}")
        css_text = css_path.read_text(encoding="utf-8")
        blocks = _extract_css_rule_blocks(css_text)

        scoped_min_height_found = False
        base_pill_rule_found = False
        workspace_bar_reset_found = False

        for selector, body in blocks:
            selectors = [s.strip() for s in selector.split(",")]
            if ".enterprise-surface button:not(.ghost):not(.iconbtn):not([style*=\"height\"])" in selectors:
                self.assertRegex(body, r"\bmin-height\s*:\s*34px\b")
                scoped_min_height_found = True
            if ".enterprise-surface button:not(.ghost):not(.iconbtn)" in selectors:
                # Base `.enterprise-surface button` rule must NOT force `min-height: 34px` over inline `style*="height"`
                self.assertNotRegex(
                    body,
                    r"\bmin-height\s*:\s*34px\b",
                    "Unscoped `.enterprise-surface button:not(.ghost):not(.iconbtn)` must not force min-height: 34px",
                )
                if "border-radius" in body:
                    base_pill_rule_found = True
            if ".enterprise-surface #workspace-bar button:not(.ghost):not(.iconbtn)" in selectors:
                self.assertRegex(body, r"\bmin-height\s*:\s*0(?:px)?\b")
                workspace_bar_reset_found = True

        self.assertTrue(scoped_min_height_found, "Missing `:not([style*=\"height\"])` scoped min-height: 34px rule")
        self.assertTrue(base_pill_rule_found, "Missing `.enterprise-surface` pill button visual styling rule")
        self.assertTrue(workspace_bar_reset_found, "Missing `#workspace-bar` compact toolbar min-height reset rule")

        # Verify join-browser.mjs 23.25 +/- 2 geometry threshold was NOT loosened
        join_browser = REPO_ROOT / "frontend" / "tests" / "features" / "meeting_authority" / "join-browser.mjs"
        if join_browser.is_file():
            jb_text = join_browser.read_text(encoding="utf-8")
            self.assertIn("e.style.height='23.25px'", jb_text)
            self.assertIn("Math.abs(geometry.target.height-23.25)>2", jb_text)

    def test_canonical_worktree_has_no_stale_frontend_local_backend_symlink(self) -> None:
        if (REPO_ROOT / "core" / "assisthub_core").is_dir() and not (REPO_ROOT / "backend").exists():
            stale = REPO_ROOT / "frontend" / ".local" / "backend"
            self.assertFalse(stale.exists() or stale.is_symlink(), f"Stale canonical symlink present: {stale}")


if __name__ == "__main__":
    unittest.main()
