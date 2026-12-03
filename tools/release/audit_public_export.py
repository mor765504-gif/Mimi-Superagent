#!/usr/bin/env python3
"""Sanitized public open-source export auditor and trilingual README helper.

Read-only auditor for an allowlisted public export tree.
NEVER modifies git repository visibility, NEVER pushes, and NEVER touches private git history.

Checks enforced:
1. No `.git` metadata or git bundles (private history leakage)
2. No forbidden artifacts/databases/secrets/personal files (`.sqlite3`, `.db`, `.env`,
   signing keys `.p8`/`.p12`/`.pem`/`.key`/`.jks`/`.keystore`, `.ipa`/`.apk`, `*.log`,
   personal/private directories)
3. No private local filesystem paths (`/Users/<user>`, `/home/<user>`), private repo URLs,
   internal Tailscale URLs, or unreviewed email addresses
4. No secret tokens, API keys, or PEM private key blocks
5. No unverified experimental feature flags defaulted to enabled (`True` / `true`)
6. MIT / Apache-2.0 root `LICENSE` + third-party notices verification (including Mika
   Apache-2.0 attribution + pinned commit SHA when `android/` is exported)
7. Trilingual open-source README verification (`README.md` English, `README.zh-CN.md`
   简体中文, `README.zh-TW.md` 繁體中文) with required capability-status, build, and
   security/permissions sections

This checks filenames and text. Binary payloads and archive contents require
their own review before publication.
"""
from __future__ import annotations

import argparse
from codecs import BOM_UTF16_BE, BOM_UTF16_LE, BOM_UTF32_BE, BOM_UTF32_LE
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shutil
from typing import Any, Iterator
from urllib.parse import unquote

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
PINNED_MIKA_COMMIT = "834f331afdd5f4d3e063da2fb49d13a3dac8fac7"

FORBIDDEN_DIR_NAMES: frozenset[str] = frozenset({
    ".git",
    "receipts",
    "secrets",
    "personal_data",
    "private_runtime",
    ".appstoreconnect",
    "__pycache__",
})

FORBIDDEN_FILE_EXTENSIONS: frozenset[str] = frozenset({
    ".sqlite",
    ".sqlite3",
    ".db",
    ".db-wal",
    ".db-shm",
    ".pem",
    ".p8",
    ".p12",
    ".key",
    ".jks",
    ".keystore",
    ".mobileprovision",
    ".ipa",
    ".apk",
    ".aab",
    ".log",
    ".bundle",
})

ALLOWED_ENV_NAMES: frozenset[str] = frozenset({
    ".env.example",
    ".env.sample",
    ".env.template",
})

PRIVATE_PATH_AND_URL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PRIVATE_MACOS_HOME_PATH", re.compile(r"""/Users/[^/\s\\<>\"'`]+""", re.IGNORECASE)),
    ("PRIVATE_LINUX_HOME_PATH", re.compile(r"""/home/[^/\s\\<>\"'`]+""")),
    ("PRIVATE_REPO_URL", re.compile(r"github\.com[:/][A-Za-z0-9._-]+/assisthub(?:\.git)?(?![A-Za-z0-9._-])", re.IGNORECASE)),
    ("PRIVATE_TAILSCALE_URL", re.compile(r"https?://[a-z0-9.-]+\.ts\.net\b", re.IGNORECASE)),
    ("PRIVATE_RUNTIME_DIR", re.compile(r"vnext18-runtime|vnext18-worktrees", re.IGNORECASE)),
)

EMAIL_PATTERN = re.compile(
    r"(?<![a-z0-9.!#$%&'*+/=?^_`{|}~-])[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}"
    r"@([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,})(?![a-z0-9-])",
    re.IGNORECASE,
)
EXAMPLE_EMAIL_DOMAINS = ("example", "example.com", "example.net", "example.org", "invalid", "test", "localhost")
SECRET_FIELD = (
    r"api[-_]?key|secret[-_]?key|access[-_]?token|refresh[-_]?token|"
    r"private[-_]?key|auth[-_]?token|client[-_]?secret"
)
SECRET_LITERAL = r"[A-Za-z0-9_./+~=\-]{16,}"

SECRET_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PEM_PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("OPENAI_STYLE_KEY", re.compile(r"\bsk-(?:proj-|ant-|live-)?[A-Za-z0-9_-]{20,}\b")),
    ("GITHUB_PAT", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("BEARER_TOKEN", re.compile(r"(?i)\bBearer[ \t]+[a-z0-9._~+/-]{20,}={0,2}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    (
        "HARDCODED_SECRET_ASSIGNMENT",
        re.compile(
            rf"""(?ix)
            (?:
                (?:["'](?:{SECRET_FIELD}|token)["']\s*:|(?<![a-z0-9])(?:{SECRET_FIELD})\s*[:=])
                \s*["']{SECRET_LITERAL}["']
              | ^[ \t]*(?:export[ \t]+)?(?:[a-z0-9]+_)*(?:{SECRET_FIELD}|token)\s*[:=]
                \s*(?:["']{SECRET_LITERAL}["']|{SECRET_LITERAL})(?=\s|[,;\#]|$)
            )
            """
        ),
    ),
)

# Unverified experimental flags that MUST NOT default to enabled in a public export.
EXPERIMENTAL_FLAG_DEFAULT_ON_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "EXPERIMENTAL_ANDROID_DEFAULT_ON",
        re.compile(
            r"""(?i)(?:ANDROID_PHONE_AGENT_DEFAULT_ENABLED|android_phone_agent_enabled)["']?\s*(?::\s*bool\s*)?[:=]\s*true\b"""
        ),
    ),
    (
        "EXPERIMENTAL_FLAG_DEFAULT_ON",
        re.compile(
            r"""(?i)["']?(?:experimental_[a-z0-9_]*_default_enabled|enable_unverified_experimental)["']?\s*(?::\s*bool\s*)?[:=]\s*true\b"""
        ),
    ),
)

REQUIRED_TRILINGUAL_READMES: dict[str, tuple[str, ...]] = {
    "README.md": ("Capability Status", "Build Instructions", "Security & Permissions"),
    "README.zh-CN.md": ("能力状态", "构建", "安全与权限"),
    "README.zh-TW.md": ("能力狀態", "建置", "安全與權限"),
}


@dataclass(frozen=True)
class AuditFinding:
    code: str
    severity: str
    path: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "severity": self.severity,
            "path": self.path,
            "detail": self.detail,
        }


@dataclass
class AuditReport:
    export_root: str
    passed: bool
    files_scanned: int
    findings: list[AuditFinding] = field(default_factory=list)
    checks: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "export_root": self.export_root,
            "passed": self.passed,
            "files_scanned": self.files_scanned,
            "finding_count": len(self.findings),
            "checks": dict(self.checks),
            "findings": [f.to_dict() for f in self.findings],
            "publication_side_effects": "NONE (read-only audit; repo visibility untouched; no git push)",
        }


def _is_env_secret_file(name: str) -> bool:
    lower = name.lower()
    if lower in ALLOWED_ENV_NAMES:
        return False
    return lower == ".env" or lower.startswith(".env.")


def _iter_text_lines(path: Path) -> Iterator[tuple[int, str]]:
    with path.open("rb") as probe:
        prefix = probe.read(4096)
    if prefix.startswith((BOM_UTF32_LE, BOM_UTF32_BE)):
        encoding = "utf-32"
    elif prefix.startswith((BOM_UTF16_LE, BOM_UTF16_BE)):
        encoding = "utf-16"
    elif b"\x00" in prefix:
        return
    else:
        encoding = "utf-8-sig"
    with path.open(encoding=encoding, errors="surrogateescape") as source:
        yield from enumerate(source, start=1)


def _sensitive_matches(value: str) -> Iterator[tuple[str, str]]:
    decoded = unquote(value).replace(r"\/", "/")
    for code, pattern in PRIVATE_PATH_AND_URL_PATTERNS:
        if pattern.search(decoded):
            yield code, "Private local path or internal URL."
    if "@" in decoded:
        for match in EMAIL_PATTERN.finditer(decoded):
            domain = match[1].lower()
            if not any(domain == safe or domain.endswith("." + safe) for safe in EXAMPLE_EMAIL_DOMAINS):
                yield "PRIVATE_EMAIL_ADDRESS", "Email address outside reserved example domains."
                break
    for code, pattern in SECRET_TOKEN_PATTERNS:
        if pattern.search(value):
            yield code, "Potential credential or secret."


def render_trilingual_readme_templates(destination: Path, *, overwrite: bool = False) -> list[str]:
    """Copy trilingual README & THIRD_PARTY_NOTICES templates into an export root."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    mapping = {
        "README.en.template.md": "README.md",
        "README.zh-CN.template.md": "README.zh-CN.md",
        "README.zh-TW.template.md": "README.zh-TW.md",
        "THIRD_PARTY_NOTICES.template.md": "THIRD_PARTY_NOTICES.md",
    }
    written: list[str] = []
    for src_name, dst_name in mapping.items():
        src = TEMPLATES_DIR / src_name
        dst = destination / dst_name
        if dst.is_symlink():
            raise FileExistsError(f"Refusing to write templates through a symbolic link: {dst}")
        if dst.exists() and not overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file without overwrite=True: {dst}")
        shutil.copyfile(src, dst)
        written.append(dst_name)
    return written


def audit_export_tree(
    export_root: Path,
    *,
    require_trilingual_readme: bool = True,
    require_license: bool = True,
) -> AuditReport:
    """Run all public open-source sanitization and compliance checks on `export_root`."""
    root = Path(export_root).resolve()
    findings: list[AuditFinding] = []
    files_scanned = 0

    if not root.is_dir():
        findings.append(
            AuditFinding("MISSING_EXPORT_ROOT", "ERROR", str(root), "Export directory does not exist.")
        )
        return AuditReport(str(root), False, 0, findings, {"export_root": "FAIL"})

    # 1 & 2. Walk directory tree checking forbidden directories, files, paths, secrets, and flags.
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        name = path.name.lower()
        path_matches = list(_sensitive_matches("/" + rel))
        if path_matches:
            rel = "[redacted export path]"
            findings.extend(AuditFinding(code, "ERROR", rel, detail) for code, detail in path_matches)

        if path.is_symlink():
            findings.append(AuditFinding("FORBIDDEN_SYMLINK", "ERROR", rel, "Export contains a symbolic link."))
            continue

        if path.is_dir():
            if name in FORBIDDEN_DIR_NAMES:
                code = "PRIVATE_GIT_HISTORY" if name == ".git" else "FORBIDDEN_PRIVATE_DIRECTORY"
                findings.append(
                    AuditFinding(code, "ERROR", rel, f"Forbidden directory '{name}' found in public export.")
                )
            continue

        # File checks (even inside forbidden dirs, catch .git file worktree pointers too).
        if name == ".git":
            findings.append(
                AuditFinding("PRIVATE_GIT_HISTORY", "ERROR", rel, "Git metadata pointer '.git' found in export.")
            )
            continue

        files_scanned += 1

        if _is_env_secret_file(name):
            findings.append(
                AuditFinding("FORBIDDEN_ENV_FILE", "ERROR", rel, "Secret/environment file must not be exported.")
            )

        suffix = path.suffix.lower()
        if re.search(r"\.p8(?:\.|$)", name, re.IGNORECASE):
            suffix = ".p8"
        if suffix in FORBIDDEN_FILE_EXTENSIONS:
            findings.append(
                AuditFinding(
                    "FORBIDDEN_ARTIFACT_EXTENSION",
                    "ERROR",
                    rel,
                    f"Forbidden database/key/binary/log extension '{suffix}' found in export.",
                )
            )

        if not path.is_file():
            findings.append(AuditFinding("UNSCANNABLE_FILE", "ERROR", rel, "Export entry is not a regular file."))
            continue

        try:
            for lineno, line in _iter_text_lines(path):
                location = f"{rel}:{lineno}"
                findings.extend(
                    AuditFinding(code, "ERROR", location, detail) for code, detail in _sensitive_matches(line)
                )
                for code, pat in EXPERIMENTAL_FLAG_DEFAULT_ON_PATTERNS:
                    if pat.search(line):
                        findings.append(AuditFinding(
                            code, "ERROR", location, "Unverified experimental feature flag must default to False/false.",
                        ))
        except (OSError, UnicodeError):
            findings.append(AuditFinding("UNSCANNABLE_FILE", "ERROR", rel, "Export file could not be scanned."))

    # 3. License & Third-Party Notices verification (MIT / Apache-2.0 + Mika attribution).
    license_ok = True
    if require_license:
        lic_file = root / "LICENSE"
        if lic_file.is_symlink() or not lic_file.is_file():
            license_ok = False
            findings.append(
                AuditFinding("MISSING_ROOT_LICENSE", "ERROR", "LICENSE", "Root LICENSE file (MIT/Apache-2.0) is missing.")
            )
        else:
            lic_text = lic_file.read_text(encoding="utf-8", errors="ignore")
            if not any(tok in lic_text for tok in ("MIT License", "Apache License", "Permission is hereby granted")):
                license_ok = False
                findings.append(
                    AuditFinding(
                        "UNRECOGNIZED_LICENSE",
                        "ERROR",
                        "LICENSE",
                        "Root LICENSE does not contain recognized MIT or Apache-2.0 license text.",
                    )
                )

    notices_ok = True
    notices_file = root / "THIRD_PARTY_NOTICES.md"
    if notices_file.is_symlink() or not notices_file.is_file():
        notices_ok = False
        findings.append(
            AuditFinding(
                "MISSING_THIRD_PARTY_NOTICES",
                "ERROR",
                "THIRD_PARTY_NOTICES.md",
                "THIRD_PARTY_NOTICES.md is required for open-source attribution.",
            )
        )
    else:
        notices_text = notices_file.read_text(encoding="utf-8", errors="ignore")
        if "Apache" not in notices_text and "MIT" not in notices_text:
            notices_ok = False
            findings.append(
                AuditFinding(
                    "INCOMPLETE_THIRD_PARTY_NOTICES",
                    "ERROR",
                    "THIRD_PARTY_NOTICES.md",
                    "THIRD_PARTY_NOTICES.md must document MIT / Apache-2.0 third-party licenses.",
                )
            )
        # If android/ is exported, verify Mika Apache-2.0 pinned attribution!
        android_dir = root / "android"
        if not android_dir.is_symlink() and android_dir.is_dir():
            mika_section = re.search(r"^## Mika\b[^\n]*\n(.*?)(?=^## |\Z)", notices_text, re.MULTILINE | re.DOTALL)
            mika_notice = mika_section[1] if mika_section else ""
            for required_token in ("wangzan101/Mika", PINNED_MIKA_COMMIT, "Copyright 2026 wangzan101", "Apache License, Version 2.0"):
                if required_token not in mika_notice:
                    notices_ok = False
                    findings.append(
                        AuditFinding(
                            "MISSING_MIKA_ATTRIBUTION",
                            "ERROR",
                            "THIRD_PARTY_NOTICES.md",
                            f"android/ is present but THIRD_PARTY_NOTICES.md is missing '{required_token}'.",
                        )
                    )
            upstream_ref = android_dir / "UPSTREAM_REFERENCE.md"
            if upstream_ref.is_symlink() or not upstream_ref.is_file():
                notices_ok = False
                findings.append(
                    AuditFinding(
                        "MISSING_ANDROID_UPSTREAM_REF",
                        "ERROR",
                        "android/UPSTREAM_REFERENCE.md",
                        "android/UPSTREAM_REFERENCE.md must accompany exported android/ sources.",
                    )
                )

    # 4. Trilingual README check (English / 简体中文 / 繁體中文).
    readme_ok = True
    if require_trilingual_readme:
        for filename, required_markers in REQUIRED_TRILINGUAL_READMES.items():
            fpath = root / filename
            if fpath.is_symlink() or not fpath.is_file():
                readme_ok = False
                findings.append(
                    AuditFinding(
                        "MISSING_TRILINGUAL_README",
                        "ERROR",
                        filename,
                        f"Required trilingual README '{filename}' is missing.",
                    )
                )
                continue
            content = fpath.read_text(encoding="utf-8", errors="ignore")
            for marker in required_markers:
                if marker not in content:
                    readme_ok = False
                    findings.append(
                        AuditFinding(
                            "INCOMPLETE_README_SECTION",
                            "ERROR",
                            filename,
                            f"README '{filename}' is missing required section marker '{marker}'.",
                        )
                    )

    checks = {
        "no_private_history_or_artifacts": "PASS"
        if not any(
            f.code.startswith("FORBIDDEN_") or f.code in ("PRIVATE_GIT_HISTORY", "UNSCANNABLE_FILE")
            for f in findings
        )
        else "FAIL",
        "no_private_paths_or_urls": "PASS"
        if not any(f.code.startswith("PRIVATE_") and f.code != "PRIVATE_GIT_HISTORY" for f in findings)
        else "FAIL",
        "no_secrets_or_tokens": "PASS"
        if not any(f.code in {c for c, _ in SECRET_TOKEN_PATTERNS} for f in findings)
        else "FAIL",
        "no_unverified_experimental_default_on": "PASS"
        if not any(f.code.startswith("EXPERIMENTAL_") for f in findings)
        else "FAIL",
        "license_and_third_party_notices": "PASS" if (license_ok and notices_ok) else "FAIL",
        "trilingual_readme": "PASS" if readme_ok else "FAIL",
    }

    return AuditReport(
        export_root=str(root),
        passed=len(findings) == 0,
        files_scanned=files_scanned,
        findings=findings,
        checks=checks,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit a sanitized public open-source export tree (read-only; never pushes or changes visibility)."
    )
    parser.add_argument("export_root", type=Path, help="Path to the allowlisted public export directory.")
    parser.add_argument(
        "--generate-templates",
        action="store_true",
        help="Write trilingual README + THIRD_PARTY_NOTICES templates into export_root before auditing.",
    )
    parser.add_argument(
        "--overwrite-templates",
        action="store_true",
        help="Allow overwriting existing README/notices when used with --generate-templates.",
    )
    parser.add_argument(
        "--report-json",
        type=Path,
        default=None,
        help="Optional path to write structured JSON audit report.",
    )
    args = parser.parse_args(argv)

    if args.generate_templates:
        render_trilingual_readme_templates(args.export_root, overwrite=args.overwrite_templates)

    report = audit_export_tree(args.export_root)
    payload = json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
    if args.report_json is not None:
        args.report_json.parent.mkdir(parents=True, exist_ok=True)
        args.report_json.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
