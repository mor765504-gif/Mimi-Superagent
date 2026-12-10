"""Resolve App Store Connect authentication and run bounded asc CLI operations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from typing import Any
import warnings


_SCHEMAS = ("ASC", "APP_STORE_CONNECT", "APPLE_APP_STORE_CONNECT", "APPLE_CONNECT")
_AUTH_OVERRIDES = {
    "ASC_KEY_TYPE",
    "ASC_BEARER_TOKEN",
    "ASC_BEARER_TOKEN_COMMAND",
    *(f"{prefix}_{suffix}" for prefix in _SCHEMAS for suffix in (
        "KEY_ID", "API_KEY_ID", "ISSUER_ID", "PRIVATE_KEY_PATH", "PRIVATE_KEY", "PRIVATE_KEY_B64"
    )),
}
_PROBE_TIMEOUT = 10
_REDACTED = "[redacted]"


class AscConfigurationError(RuntimeError):
    """A usable ASC credential source or CLI was unavailable."""


class AscCliError(RuntimeError):
    """The CLI failed or did not produce a usable receipt."""


@dataclass(frozen=True)
class AscCredentials:
    source: str
    key_id: str = field(default="", repr=False)
    issuer_id: str = field(default="", repr=False)
    private_key_path: str = field(default="", repr=False)
    private_key: str = field(default="", repr=False)
    private_key_b64: str = field(default="", repr=False)
    profile: str = field(default="", repr=False)

    def to_safe_dict(self) -> dict[str, str]:
        return {
            "source": self.source,
            "key_id": _REDACTED if self.key_id else "",
            "issuer_id": _REDACTED if self.issuer_id else "",
            "private_key_path": _REDACTED if self.private_key_path else "",
            "private_key": _REDACTED if self.private_key or self.private_key_b64 else "",
            "profile": _REDACTED if self.profile else "",
        }


def _asc_executable(env: Mapping[str, str]) -> str | None:
    executable = shutil.which("asc", path=env.get("PATH", os.defpath))
    return os.path.abspath(executable) if executable else None


def _cli_env(env: Mapping[str, str]) -> dict[str, str]:
    child = {name: value for name, value in env.items() if name not in _AUTH_OVERRIDES}
    child["DO_NOT_TRACK"] = "1"
    return child


def _run_json(
    executable: str, args: tuple[str, ...], env: Mapping[str, str], timeout: float
) -> dict[str, Any]:
    # Keep stdout, stderr, argv values and the environment out of exceptions.
    operation = " ".join(args[:2])
    try:
        result = subprocess.run(
            [executable, *args, "--output", "json"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise AscCliError(f"asc {operation} timed out. Reconcile the outcome before retrying.") from None
    except (OSError, ValueError):
        raise AscCliError(f"Could not start asc {operation}.") from None
    if result.returncode:
        raise AscCliError(f"asc {operation} exited with status {result.returncode}.") from None
    try:
        receipt = json.loads(result.stdout)
    except ValueError:
        raise AscCliError(f"asc {operation} returned invalid JSON.") from None
    if not isinstance(receipt, dict) or not receipt or receipt.get("errors"):
        raise AscCliError(f"asc {operation} returned an invalid receipt.")
    return receipt


def _keychain_credentials(executable: str, env: Mapping[str, str]) -> AscCredentials | None:
    child = _cli_env(env)
    try:
        doctor = _run_json(executable, ("auth", "doctor"), child, _PROBE_TIMEOUT)
        if doctor["summary"]["errors"] != 0:
            return None
        if not any(
            check.get("status") == "ok" and check.get("message") == "System keychain is available"
            for section in doctor["sections"] if section.get("title") == "Storage"
            for check in section["checks"]
        ):
            return None
        # Doctor checks the storage and key material. Status identifies which
        # profile is active and distinguishes Keychain from a config-file key.
        status = _run_json(executable, ("auth", "status"), child, _PROBE_TIMEOUT)
        requested = child.get("ASC_PROFILE", "").strip()
        for credential in status["credentials"]:
            name = credential.get("name")
            active = name == requested if requested else credential.get("isDefault") is True
            key_id = credential.get("keyId")
            if (
                active and isinstance(name, str) and name
                and credential.get("storedIn") == "keychain" and isinstance(key_id, str) and key_id
            ):
                return AscCredentials("keychain", key_id=key_id, profile=name)
    except (AscCliError, AttributeError, KeyError, TypeError):
        # An unavailable or incompatible probe can only lead to explicit env auth.
        return None
    return None


def _checked_key_path(raw_path: str, env: Mapping[str, str]) -> str:
    try:
        if raw_path.startswith("~/") and env.get("HOME"):
            path = Path(env["HOME"]) / raw_path[2:]
        else:
            path = Path(raw_path).expanduser()
        path = path.absolute()
        info = path.stat()
    except (OSError, RuntimeError, ValueError):
        raise AscConfigurationError("ASC private key path is missing or unreadable.") from None
    if path.suffix.lower() != ".p8" or not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise AscConfigurationError("ASC private key must be a nonempty regular .p8 file.")
    mode = stat.S_IMODE(info.st_mode)
    if mode == 0o400:
        warnings.warn("ASC private key is read-only (0400). Recommended mode is 0600.", stacklevel=3)
    elif mode != 0o600:
        raise AscConfigurationError("ASC private key permissions must be 0600 (or read-only 0400).")
    if not os.access(path, os.R_OK):
        raise AscConfigurationError("ASC private key path is unreadable.")
    return str(path)


def resolve_asc_credentials(env: Mapping[str, str] | None = None) -> AscCredentials:
    """Prefer a healthy asc Keychain profile, then the first complete env schema.

    Env schemas are evaluated as units in the order in _SCHEMAS. The previous
    APPLE_CONNECT IDs with ASC_PRIVATE_KEY_PATH are also recognized. A selected
    but invalid key fails closed.
    """
    source_env = os.environ if env is None else env
    executable = _asc_executable(source_env)
    if executable:
        keychain = _keychain_credentials(executable, source_env)
        if keychain:
            return keychain

    def read(name: str) -> str:
        return source_env.get(name, "").strip()

    incomplete = []
    for prefix in _SCHEMAS:
        key_id = read(f"{prefix}_KEY_ID") or read(f"{prefix}_API_KEY_ID")
        issuer_id = read(f"{prefix}_ISSUER_ID")
        path = read(f"{prefix}_PRIVATE_KEY_PATH")
        private_key = read(f"{prefix}_PRIVATE_KEY")
        private_key_b64 = read(f"{prefix}_PRIVATE_KEY_B64")
        if not path and private_key.lower().endswith(".p8") and "\n" not in private_key:
            path, private_key = private_key, ""
        if not (path or private_key or private_key_b64) and key_id:
            if prefix == "APP_STORE_CONNECT" and key_id.isascii() and key_id.isalnum():
                path = f"~/.appstoreconnect/private_keys/AuthKey_{key_id}.p8"
            elif prefix == "APPLE_CONNECT" and not (read("ASC_KEY_ID") or read("ASC_ISSUER_ID")):
                path = read("ASC_PRIVATE_KEY_PATH")

        if key_id and issuer_id and (path or private_key or private_key_b64):
            if path:
                return AscCredentials(prefix, key_id, issuer_id, _checked_key_path(path, source_env))
            if private_key:
                pem_header = "".join(("-----BEGIN ", "PRIVATE KEY-----"))
                if pem_header not in private_key:
                    raise AscConfigurationError("ASC inline private key must be PKCS#8 PEM.")
                return AscCredentials(prefix, key_id, issuer_id, private_key=private_key)
            return AscCredentials(prefix, key_id, issuer_id, private_key_b64=private_key_b64)
        if key_id or issuer_id or path or private_key or private_key_b64:
            incomplete.append(prefix)
    if incomplete:
        raise AscConfigurationError(f"Incomplete ASC credentials in {', '.join(incomplete)}.")
    raise AscConfigurationError("ASC credentials unavailable. Configure asc Keychain or a complete env schema.")


def _option(name: str, value: str) -> str:
    if not value.strip() or "\x00" in value:
        raise AscConfigurationError(f"asc {name} requires a nonempty value.")
    # asc treats leading @env: and @file: values as indirection. Pass literals.
    return f"--{name}=" + ("@" if value.startswith("@") else "") + value


class AscCliClient:
    """Authenticated asc client. Each method returns the CLI's JSON receipt.

    Commands run once. Callers reconcile failed or timed-out mutations before
    initiating another attempt.
    """

    def __init__(self, env: Mapping[str, str] | None = None, *, timeout: float = 3600) -> None:
        self._env = dict(os.environ if env is None else env)
        self._executable = _asc_executable(self._env)
        if not self._executable:
            raise AscConfigurationError("asc CLI is unavailable on PATH.")
        self._credentials = resolve_asc_credentials(self._env)
        self._timeout = timeout

    def _run(self, *args: str) -> dict[str, Any]:
        credentials = self._credentials
        child = _cli_env(self._env)
        child.pop("ASC_PROFILE", None)
        if credentials.source == "keychain":
            child["ASC_PROFILE"] = credentials.profile
            child.pop("ASC_BYPASS_KEYCHAIN", None)
        else:
            child.update(
                ASC_BYPASS_KEYCHAIN="1",
                ASC_KEY_ID=credentials.key_id,
                ASC_ISSUER_ID=credentials.issuer_id,
            )
            if credentials.private_key_path:
                child["ASC_PRIVATE_KEY_PATH"] = _checked_key_path(credentials.private_key_path, child)
            elif credentials.private_key:
                child["ASC_PRIVATE_KEY"] = credentials.private_key
            else:
                child["ASC_PRIVATE_KEY_B64"] = credentials.private_key_b64
        # Block config-file fallback if the selected Keychain profile vanishes.
        with TemporaryDirectory(prefix="mimi-asc-") as config_dir:
            child["ASC_CONFIG_PATH"] = str(Path(config_dir) / "config.json")
            return _run_json(self._executable, args, child, self._timeout)

    def builds_list(self, app_id: str) -> dict[str, Any]:
        return self._run("builds", "list", _option("app", app_id), "--paginate")

    def builds_upload(self, app_id: str, artifact: str | os.PathLike[str]) -> dict[str, Any]:
        path = Path(artifact).expanduser().absolute()
        kind = path.suffix.lower().lstrip(".")
        if kind not in {"ipa", "pkg"} or not path.is_file():
            raise AscConfigurationError("Build upload requires an existing .ipa or .pkg file.")
        return self._run("builds", "upload", _option("app", app_id), _option(kind, str(path)))

    def testflight_invite(self, app_id: str, group_id: str, email: str) -> dict[str, Any]:
        return self._run(
            "testflight", "testers", "add",
            _option("app", app_id), _option("group", group_id), _option("email", email),
        )

    def xcode_cloud_run(self, app_id: str, workflow: str, branch: str) -> dict[str, Any]:
        return self._run(
            "xcode-cloud", "run",
            _option("app", app_id), _option("workflow", workflow), _option("branch", branch),
        )

    def notarization_submit_and_validate(
        self, artifact: str | os.PathLike[str], *, staple_path: str | os.PathLike[str] | None = None
    ) -> dict[str, Any]:
        """Wait for Apple acceptance, then staple and validate the local artifact.

        For a ZIP, staple_path must be the app, DMG or PKG contained in the archive.
        """
        path = Path(artifact).expanduser().absolute()
        kind = path.suffix.lower()
        if kind not in {".dmg", ".pkg", ".zip"} or not path.is_file():
            raise AscConfigurationError("Notarization requires an existing .dmg, .pkg or .zip file.")
        target = path
        if kind == ".zip":
            if staple_path is None:
                raise AscConfigurationError("ZIP notarization requires the archived artifact's staple_path.")
            target = Path(staple_path).expanduser().absolute()
            if not (
                (target.suffix.lower() == ".app" and target.is_dir())
                or (target.suffix.lower() in {".dmg", ".pkg"} and target.is_file())
            ):
                raise AscConfigurationError("staple_path must be an existing .app, .dmg or .pkg.")
        elif staple_path is not None:
            raise AscConfigurationError("staple_path is only used for ZIP notarization.")

        submit = self._run("notarization", "submit", _option("file", str(path)), "--wait")
        data = submit.get("data")
        attributes = data.get("attributes") if isinstance(data, dict) else None
        if not isinstance(attributes, dict) or attributes.get("status") != "Accepted":
            raise AscCliError("asc notarization submit did not report acceptance.")
        # asc staple performs its own follow-up ticket validation.
        ticket = self._run("notarization", "staple", _option("file", str(target)), "--confirm")
        if ticket.get("stapled") is not True or ticket.get("validated") is not True:
            raise AscCliError("asc notarization staple did not report a validated ticket.")
        return {"submission": submit, "ticket": ticket}
