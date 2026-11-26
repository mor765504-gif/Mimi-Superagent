"""Canonical CLI dispatcher surface for UnifiedPluginGateway (V17P-W06).

Supports:
`discover`, `inspect`, `plan`, `install`, `update`, `rollback`, `remove`,
`enable`, `disable`, `configure`, `grant`, `revoke`, `probe`, `status`,
`run`, `cancel` (plus `catalog` and `events`).

Returns canonical JSON-serializable readback dicts matching the Web UI server routes
under `/api/features/plugins/*`. Never mutates Core `NAMED_TOOLS` or calls `sys.exit()`.
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from adapters.plugin_gateway.contracts import PluginContractError, make_error_envelope
from adapters.plugin_gateway.gateway import UnifiedPluginGateway
from adapters.plugin_gateway.market_client import MarketClientError


class _NonExitingArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise PluginContractError("E_BAD_MANIFEST", f"Invalid CLI arguments: {message}")

    def exit(self, status: int = 0, message: str | None = None) -> None:
        raise PluginContractError("E_BAD_MANIFEST", message or f"CLI exited with status {status}")


def _parse_json_arg(raw: str | None, label: str) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PluginContractError("E_BAD_MANIFEST", f"Invalid JSON for {label}: {exc}") from exc


def _build_parser() -> _NonExitingArgumentParser:
    parser = _NonExitingArgumentParser(prog="mimi plugin", add_help=False)
    sub = parser.add_subparsers(dest="command", required=True)

    # discover
    p_disc = sub.add_parser("discover", add_help=False)
    p_disc.add_argument("--url", required=True)
    p_disc.add_argument("--text", default="")
    p_disc.add_argument("--category", default=None)
    p_disc.add_argument("--label", action="append", dest="labels", default=None)
    p_disc.add_argument("--offset", type=int, default=0)
    p_disc.add_argument("--limit", type=int, default=50)
    p_disc.add_argument("--refresh", action="store_true")
    p_disc.add_argument("--allow-fixture-file", action="store_true", default=None)

    # inspect
    p_insp = sub.add_parser("inspect", add_help=False)
    p_insp.add_argument("target", nargs="?", default=None)
    p_insp.add_argument("--url", default=None)
    p_insp.add_argument("--package", dest="package_name", default=None)
    p_insp.add_argument("--plugin-id", default=None)
    p_insp.add_argument("--version", default=None)
    p_insp.add_argument("--refresh", action="store_true")
    p_insp.add_argument("--allow-fixture-file", action="store_true", default=None)

    # plan
    p_plan = sub.add_parser("plan", add_help=False)
    p_plan.add_argument("--operation", choices=("install", "update", "remove"), default="install")
    p_plan.add_argument("--plugin-id", default=None)
    p_plan.add_argument("--spec", default=None)
    p_plan.add_argument("--source-kind", default=None)
    p_plan.add_argument("--source-ref-json", default=None)
    p_plan.add_argument("--descriptor-json", default=None)
    p_plan.add_argument("--version", dest="target_version", default=None)
    p_plan.add_argument("--expected-generation", type=int, default=None)
    p_plan.add_argument("--idempotency-key", default=None)
    p_plan.add_argument("--install-approved", action="store_true")
    p_plan.add_argument("--build-script-approved", action="store_true")
    p_plan.add_argument("--grant-approved", action="store_true")
    p_plan.add_argument("--options-json", default=None)

    # install / update / remove
    for op_name in ("install", "update", "remove"):
        p_op = sub.add_parser(op_name, add_help=False)
        p_op.add_argument("target", nargs="?", default=None)
        p_op.add_argument("--plan-json", default=None)
        p_op.add_argument("--plugin-id", default=None)
        p_op.add_argument("--spec", default=None)
        p_op.add_argument("--source-kind", default=None)
        p_op.add_argument("--source-ref-json", default=None)
        p_op.add_argument("--descriptor-json", default=None)
        p_op.add_argument("--version", dest="target_version", default=None)
        p_op.add_argument("--expected-generation", type=int, default=None)
        p_op.add_argument("--idempotency-key", default=None)
        p_op.add_argument("--install-approved", action="store_true")
        p_op.add_argument("--build-script-approved", action="store_true")
        p_op.add_argument("--grant-approved", action="store_true")
        p_op.add_argument("--config-json", default=None)
        p_op.add_argument("--options-json", default=None)

    # rollback
    p_rb = sub.add_parser("rollback", add_help=False)
    p_rb.add_argument("target", nargs="?", default=None)
    p_rb.add_argument("--plugin-id", default=None)
    p_rb.add_argument("--expected-generation", type=int, default=None)
    p_rb.add_argument("--version", dest="target_version", default=None)
    p_rb.add_argument("--idempotency-key", default=None)

    # enable
    p_en = sub.add_parser("enable", add_help=False)
    p_en.add_argument("target", nargs="?", default=None)
    p_en.add_argument("--plugin-id", default=None)
    p_en.add_argument("--grant-approved", action="store_true")
    p_en.add_argument("--expected-generation", type=int, default=None)

    # disable
    p_dis = sub.add_parser("disable", add_help=False)
    p_dis.add_argument("target", nargs="?", default=None)
    p_dis.add_argument("--plugin-id", default=None)
    p_dis.add_argument("--reason", default="plugin_disabled")

    # configure
    p_cfg = sub.add_parser("configure", add_help=False)
    p_cfg.add_argument("target", nargs="?", default=None)
    p_cfg.add_argument("--plugin-id", default=None)
    p_cfg.add_argument("--config-json", required=True)

    # grant
    p_gr = sub.add_parser("grant", add_help=False)
    p_gr.add_argument("target", nargs="?", default=None)
    p_gr.add_argument("--plugin-id", default=None)
    p_gr.add_argument("--scope", action="append", dest="scopes", default=None)
    p_gr.add_argument("--provider", dest="raw_provider_id", default=None)
    p_gr.add_argument("--server", dest="raw_server_id", default=None)
    p_gr.add_argument("--tool", dest="raw_tool_name", default=None)
    p_gr.add_argument("--ttl", dest="ttl_seconds", type=int, default=3600)
    p_gr.add_argument("--grant-approved", action="store_true")
    p_gr.add_argument("--credential-json", default=None)

    # revoke
    p_rev = sub.add_parser("revoke", add_help=False)
    p_rev.add_argument("target", nargs="?", default=None)
    p_rev.add_argument("--plugin-id", default=None)
    p_rev.add_argument("--grant-id", default=None)
    p_rev.add_argument("--reason", default="grant_revoked")

    # probe
    p_pr = sub.add_parser("probe", add_help=False)
    p_pr.add_argument("target", nargs="?", default=None)
    p_pr.add_argument("--plugin-id", default=None)
    p_pr.add_argument("--timeout", dest="timeout_s", type=float, default=10.0)

    # status
    p_st = sub.add_parser("status", add_help=False)
    p_st.add_argument("target", nargs="?", default=None)
    p_st.add_argument("--plugin-id", default=None)

    # catalog
    p_cat = sub.add_parser("catalog", add_help=False)
    p_cat.add_argument("--runtime-kind", default=None)

    # events
    p_ev = sub.add_parser("events", add_help=False)
    p_ev.add_argument("--cursor", type=int, default=0)
    p_ev.add_argument("--session-id", default=None)
    p_ev.add_argument("--run-id", default=None)
    p_ev.add_argument("--plugin-id", default=None)
    p_ev.add_argument("--limit", type=int, default=100)

    # run
    p_run = sub.add_parser("run", add_help=False)
    p_run.add_argument("--plugin-id", default=None)
    p_run.add_argument("--provider", dest="raw_provider_id", default=None)
    p_run.add_argument("--server", dest="raw_server_id", default=None)
    p_run.add_argument("--tool", dest="raw_tool_name", required=True)
    p_run.add_argument("--args-json", default="{}")
    p_run.add_argument("--grant-id", default=None)
    p_run.add_argument("--grant-ref", default=None)
    p_run.add_argument("--session-id", default="cli-session")
    p_run.add_argument("--run-id", default="cli-run")
    p_run.add_argument("--deadline-ms", type=int, default=30_000)
    p_run.add_argument("--request-id", default=None)

    # cancel
    p_can = sub.add_parser("cancel", add_help=False)
    p_can.add_argument("target", nargs="?", default=None)
    p_can.add_argument("--request-id", default=None)
    p_can.add_argument("--reason", default="cancelled_by_cli")

    return parser


def handle_cli_command(
    gateway: UnifiedPluginGateway,
    identity: Any,
    argv: list[str] | tuple[str, ...],
    *,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    """Dispatch a plugin CLI command against `UnifiedPluginGateway` and return canonical JSON readback."""
    parser = _build_parser()
    try:
        ns = parser.parse_args(list(argv))
        cmd = ns.command

        if cmd == "discover":
            return gateway.discover(
                identity,
                url=ns.url,
                text=ns.text,
                category=ns.category,
                labels=ns.labels,
                offset=ns.offset,
                limit=ns.limit,
                refresh=ns.refresh,
                allow_fixture_file=ns.allow_fixture_file,
            )

        if cmd == "inspect":
            pid = ns.plugin_id or (ns.target if not ns.url else None)
            pkg = ns.package_name or (ns.target if ns.url else None)
            return gateway.inspect_plugin(
                identity,
                url=ns.url,
                package_name=pkg,
                plugin_id=pid,
                version=ns.version,
                refresh=ns.refresh,
                allow_fixture_file=ns.allow_fixture_file,
            )

        if cmd == "plan":
            return gateway.plan(
                identity,
                operation=ns.operation,
                plugin_id=ns.plugin_id,
                spec=ns.spec,
                source_kind=ns.source_kind,
                source_ref=_parse_json_arg(ns.source_ref_json, "--source-ref-json"),
                descriptor=_parse_json_arg(ns.descriptor_json, "--descriptor-json"),
                target_version=ns.target_version,
                expected_generation=ns.expected_generation,
                idempotency_key=ns.idempotency_key,
                install_approved=ns.install_approved,
                build_script_approved=ns.build_script_approved,
                grant_approved=ns.grant_approved,
                options=_parse_json_arg(ns.options_json, "--options-json"),
            )

        if cmd in ("install", "update", "remove"):
            options = _parse_json_arg(ns.options_json, "--options-json")
            descriptor = _parse_json_arg(ns.descriptor_json, "--descriptor-json")
            runtime_config = _parse_json_arg(ns.config_json, "--config-json")

            if ns.plan_json is not None:
                plan_dict = _parse_json_arg(ns.plan_json, "--plan-json")
            else:
                pid = ns.plugin_id or (ns.target if cmd == "remove" else None)
                spec = ns.spec or (ns.target if cmd in ("install", "update") else None)
                planned = gateway.plan(
                    identity,
                    operation=cmd,
                    plugin_id=pid,
                    spec=spec,
                    source_kind=ns.source_kind,
                    source_ref=_parse_json_arg(ns.source_ref_json, "--source-ref-json"),
                    descriptor=descriptor,
                    target_version=ns.target_version,
                    expected_generation=ns.expected_generation,
                    idempotency_key=ns.idempotency_key,
                    install_approved=ns.install_approved,
                    build_script_approved=ns.build_script_approved,
                    grant_approved=ns.grant_approved,
                    options=options,
                )
                plan_dict = planned["plan"]
                if descriptor is None and "descriptor" in planned:
                    descriptor = planned["descriptor"]

            return gateway.apply(
                identity,
                plan=plan_dict,
                descriptor=descriptor,
                runtime_config=runtime_config,
                options=options,
            )

        if cmd == "rollback":
            pid = ns.plugin_id or ns.target
            if not pid:
                raise PluginContractError("E_BAD_MANIFEST", "rollback requires plugin_id")
            return gateway.rollback(
                identity,
                plugin_id=pid,
                expected_generation=ns.expected_generation,
                target_version=ns.target_version,
                idempotency_key=ns.idempotency_key,
            )

        if cmd == "enable":
            pid = ns.plugin_id or ns.target
            if not pid:
                raise PluginContractError("E_BAD_MANIFEST", "enable requires plugin_id")
            return gateway.enable(
                identity,
                plugin_id=pid,
                grant_approved=ns.grant_approved,
                expected_generation=ns.expected_generation,
            )

        if cmd == "disable":
            pid = ns.plugin_id or ns.target
            if not pid:
                raise PluginContractError("E_BAD_MANIFEST", "disable requires plugin_id")
            return gateway.disable(
                identity,
                plugin_id=pid,
                reason=ns.reason,
                explicit_user_approval=True,
            )

        if cmd == "configure":
            pid = ns.plugin_id or ns.target
            if not pid:
                raise PluginContractError("E_BAD_MANIFEST", "configure requires plugin_id")
            cfg = _parse_json_arg(ns.config_json, "--config-json")
            return gateway.configure(
                identity,
                plugin_id=pid,
                config=cfg,
                explicit_user_approval=True,
            )

        if cmd == "grant":
            pid = ns.plugin_id or ns.target
            if not pid:
                raise PluginContractError("E_BAD_MANIFEST", "grant requires plugin_id")
            return gateway.grant(
                identity,
                plugin_id=pid,
                scopes=tuple(ns.scopes) if ns.scopes else ("tool.invoke",),
                raw_provider_id=ns.raw_provider_id,
                raw_server_id=ns.raw_server_id,
                raw_tool_name=ns.raw_tool_name,
                ttl_seconds=ns.ttl_seconds,
                grant_approved=ns.grant_approved,
                credential=_parse_json_arg(ns.credential_json, "--credential-json"),
            )

        if cmd == "revoke":
            pid = ns.plugin_id or (ns.target if not ns.grant_id else None)
            return gateway.revoke(
                identity,
                plugin_id=pid,
                grant_id=ns.grant_id,
                reason=ns.reason,
                explicit_user_approval=True,
            )

        if cmd == "probe":
            pid = ns.plugin_id or ns.target
            if not pid:
                raise PluginContractError("E_BAD_MANIFEST", "probe requires plugin_id")
            return gateway.probe(identity, plugin_id=pid, timeout_s=ns.timeout_s)

        if cmd == "status":
            pid = ns.plugin_id or ns.target
            return gateway.get_status(identity, plugin_id=pid)

        if cmd == "catalog":
            return gateway.list_catalog(identity, runtime_kind=ns.runtime_kind)

        if cmd == "events":
            return gateway.read_events(
                identity,
                cursor=ns.cursor,
                session_id=ns.session_id,
                run_id=ns.run_id,
                plugin_id=ns.plugin_id,
                limit=ns.limit,
            )

        if cmd == "run":
            args_dict = _parse_json_arg(ns.args_json, "--args-json")
            return gateway.invoke(
                identity,
                plugin_id=ns.plugin_id,
                raw_provider_id=ns.raw_provider_id,
                raw_server_id=ns.raw_server_id,
                raw_tool_name=ns.raw_tool_name,
                arguments=args_dict,
                grant_id=ns.grant_id,
                grant_ref=ns.grant_ref,
                session_id=ns.session_id,
                run_id=ns.run_id,
                deadline_ms=ns.deadline_ms,
                request_id=ns.request_id,
                raise_on_error=True,
            )

        if cmd == "cancel":
            req_id = ns.request_id or ns.target
            if not req_id:
                raise PluginContractError("E_BAD_MANIFEST", "cancel requires request_id")
            return gateway.cancel(identity, request_id=req_id, reason=ns.reason)

        raise PluginContractError("E_UNSUPPORTED", f"Unsupported plugin CLI command {cmd!r}")
    except PluginContractError as exc:
        if raise_on_error:
            raise
        return {"ok": False, "error": exc.to_dict()}
    except MarketClientError as exc:
        if raise_on_error:
            raise
        return {
            "ok": False,
            "error": make_error_envelope("E_TRANSPORT_FAILURE", exc.message, details={"market_code": exc.code, "state": exc.state}),
        }
