"""Authenticated Local Vault metadata endpoints over the host-owned MimiVault."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.security.vault import MimiVault, _utc_now, is_vault_handle
from deploy.hermes.privacy_gateway.gateway import redact_secret_text

try:
    from server.app import Response
    from server.shared.transport import ApiError
except ImportError:
    from frontend.server.app import Response
    from frontend.server.shared.transport import ApiError


BASE = "/api/features/vault"
_PAYMENT_FIELDS = frozenset({"pan", "cardnumber", "cvv", "cvv2", "cvc", "cvc2", "pin"})
_NETWORKS = frozenset({
    "visa", "mastercard", "amex", "discover", "jcb", "unionpay", "diners", "maestro",
})
_CARD_STATES = frozenset({"provisioning", "active", "suspended", "revoked", "expired"})
_ENTRY_FIELDS = ("handle", "account", "origin", "status", "issued_at", "expires_at")
_ACCOUNT_SCOPES = frozenset({"password.fill", "credential.use"})


@dataclass(frozen=True)
class CardReference:
    card_ref: str
    network: str
    last4: str
    exp_month: int
    exp_year: int
    token_ref: str
    status: str


class LocalVaultService:
    """Use one Vault and its existing lock for scoped metadata and effects."""

    def __init__(self, vault: MimiVault):
        self.vault = vault

    def _metadata(self, principal, profile, scopes):
        now = _utc_now()
        # Until MimiVault exports scoped enumeration, read under its own lock.
        with self.vault._lock:
            return [rec.metadata(now) for rec in self.vault._records.values()
                    if (rec.principal, rec.profile) == (principal, profile) and rec.scope in scopes]

    def list_entries(self, *, principal, profile):
        rows = []
        for meta in self._metadata(principal, profile, _ACCOUNT_SCOPES):
            row = meta.to_dict()
            row["account"] = self.vault.sanitize_text(meta.account)
            rows.append(row)
        return rows

    def _change_entry(self, handle, principal, profile, *, delete):
        with self.vault._lock:
            rec = self.vault._records.get(handle)
            if (rec is None or (rec.principal, rec.profile) != (principal, profile)
                    or rec.scope not in _ACCOUNT_SCOPES):
                return False
            if delete:
                return self.vault.delete_handle(handle, principal=principal, profile=profile, account=rec.account)
            return self.vault.revoke_handle(handle)

    def revoke_entry(self, handle, *, principal, profile):
        return self._change_entry(handle, principal, profile, delete=False)

    def delete_entry(self, handle, *, principal, profile):
        return self._change_entry(handle, principal, profile, delete=True)

    def list_cards(self, *, principal, profile):
        rows = []
        with self.vault._lock:
            for meta in self._metadata(principal, profile, {"card.reference"}):
                if meta.status != "active":
                    continue
                row = self.vault.resolve_card_reference(
                    meta.handle, principal=principal, profile=profile, account=meta.account,
                    origin=meta.origin, grant_id=meta.grant_id, grant_generation=meta.grant_generation,
                    host_generation=meta.host_generation,
                )
                rows.append(row.to_dict())
        return sorted(rows, key=lambda row: row["card_ref"])

    def store_card(self, row, *, principal, profile):
        key = sha256(json.dumps([principal, profile, row.card_ref], ensure_ascii=False).encode("utf-8")).hexdigest()
        self.vault.store_card_reference(
            asdict(row), handle=f"vault://cards/{key}", grant_id=f"local-card-{key}",
            principal=principal, profile=profile, account=row.card_ref, origin="https://local-vault.invalid",
            ttl_seconds=30 * 86400,
        )

    def delete_card(self, card_ref, *, principal, profile):
        key = sha256(json.dumps([principal, profile, card_ref], ensure_ascii=False).encode("utf-8")).hexdigest()
        handle = f"vault://cards/{key}"
        with self.vault._lock:
            rec = self.vault._records.get(handle)
            if (rec is None or (rec.principal, rec.profile) != (principal, profile)
                    or rec.scope != "card.reference"):
                return False
            return self.vault.delete_handle(handle, principal=principal, profile=profile, account=rec.account)


def _reject_payment_fields(value):
    if isinstance(value, Mapping):
        for key, child in value.items():
            if isinstance(key, str) and re.sub(r"[^a-z0-9]", "", key.lower()) in _PAYMENT_FIELDS:
                raise ApiError(400, "SENSITIVE_PAYMENT_FIELD_FORBIDDEN", "Only card references are accepted")
            _reject_payment_fields(child)
    elif isinstance(value, list):
        for child in value:
            _reject_payment_fields(child)


def _card(body):
    invalid = ApiError(400, "INVALID_CARD_REFERENCE", "Valid card reference metadata is required")
    if not isinstance(body, Mapping) or set(body) != CardReference.__dataclass_fields__.keys():
        raise invalid
    row = CardReference(**body)
    for ref in (row.card_ref, row.token_ref):
        if (not isinstance(ref, str) or not (
                re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", ref)
                or (ref == row.token_ref and is_vault_handle(ref)))
                or re.search(r"[0-9]{13,}", ref) or redact_secret_text(ref) != ref):
            raise invalid
    if (not isinstance(row.network, str) or row.network.lower() not in _NETWORKS
            or not isinstance(row.status, str) or row.status.lower() not in _CARD_STATES
            or not isinstance(row.last4, str) or not re.fullmatch(r"[0-9]{4}", row.last4)
            or type(row.exp_month) is not int or not 1 <= row.exp_month <= 12
            or type(row.exp_year) is not int or not 2000 <= row.exp_year <= 9999):
        raise invalid
    return CardReference(row.card_ref, row.network.lower(), row.last4, row.exp_month,
                         row.exp_year, row.token_ref, row.status.lower())


def _identity(request):
    auth = request.auth
    if (auth.get("authenticated") is not True
            or not all(isinstance(auth.get(k), str) and auth[k].strip() for k in ("principal", "profile"))):
        raise ApiError(401, "AUTH_REQUIRED", "Verified principal and profile are required")
    return {key: auth[key] for key in ("principal", "profile")}


def _response(body):
    return Response(json.dumps(body, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8", headers={"Cache-Control": "no-store"})


def register(app):
    """Mount the routes with app.services['local_vault'] supplied by the authenticated host."""
    def service_method(name):
        backend = app.services.get("local_vault")
        if isinstance(backend, MimiVault):
            dependency = {
                "delete_entry": ("delete_handle",),
                "list_cards": ("resolve_card_reference",),
                "store_card": ("store_card_reference",),
                "delete_card": ("delete_handle",),
            }.get(name, ())
            if any(not callable(getattr(backend, method, None)) for method in dependency):
                return None
            backend = LocalVaultService(backend)
        return getattr(backend, name, None)

    def vault_method(name):
        method = service_method(name)
        if not callable(method):
            raise ApiError(503, "FEATURE_UNAVAILABLE", "Local Vault is unavailable")
        return method

    def entries_for(identity):
        for entry in vault_method("list_entries")(**identity):
            row = entry if isinstance(entry, Mapping) else entry.to_dict()
            if all(row.get(key) == val for key, val in identity.items()) and is_vault_handle(row.get("handle")):
                yield row

    @app.route("GET", f"{BASE}/entries")
    def entries(request):
        identity = _identity(request)
        safe = []
        for row in entries_for(identity):
            safe.append({
                field: row[field] if field == "handle" else redact_secret_text(row[field])
                for field in _ENTRY_FIELDS if isinstance(row.get(field), str)
            })
        return _response({"entries": safe})

    def mutate(request, operation):
        identity = _identity(request)
        handle = request.params["handle"]
        if not is_vault_handle(handle) or not any(row["handle"] == handle for row in entries_for(identity)):
            raise ApiError(404, "NOT_FOUND", "Vault entry was not found")
        try:
            changed = vault_method(operation)(handle, **identity)
        except PluginContractError:
            raise ApiError(404, "NOT_FOUND", "Vault entry was not found") from None
        if changed is not True:
            raise ApiError(404, "NOT_FOUND", "Vault entry was not found")
        return _response({"ok": True})

    @app.route("POST", f"{BASE}/entries/<handle>/revoke")
    def revoke(request):
        return mutate(request, "revoke_entry")

    @app.route("POST", f"{BASE}/entries/<handle>/delete")
    def delete(request):
        return mutate(request, "delete_entry")

    @app.route("GET", f"{BASE}/cards")
    @app.route("POST", f"{BASE}/cards")
    def cards(request):
        identity = _identity(request)
        _reject_payment_fields(request.query)
        _reject_payment_fields(request.json)
        if request.method == "POST":
            row = _card(request.json)
            try:
                vault_method("store_card")(row, **identity)
            except PluginContractError as exc:
                if exc.code in {"E_BAD_MANIFEST", "E_GRANT_DENIED", "E_GRANT_REVOKED", "E_STALE_GENERATION"}:
                    raise ApiError(400, "INVALID_CARD_REFERENCE", "Card reference rejected by Local Vault") from None
                raise ApiError(503, "FEATURE_UNAVAILABLE", "Local Vault card storage failed") from None
            return _response({"card": asdict(row)})
        fields = CardReference.__dataclass_fields__
        rows = [{key: row[key] for key in fields if key in row}
                for row in vault_method("list_cards")(**identity)]
        return _response({"cards": rows})

    @app.route("POST", f"{BASE}/cards/<card_ref>/delete")
    def delete_card(request):
        identity = _identity(request)
        card_ref = str(request.params.get("card_ref") or "").strip()
        if not card_ref or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", card_ref):
            raise ApiError(404, "NOT_FOUND", "Card reference was not found")
        changed = vault_method("delete_card")(card_ref, **identity)
        if changed is not True:
            raise ApiError(404, "NOT_FOUND", "Card reference was not found")
        return _response({"ok": True})

    @app.route("GET", f"{BASE}/status")
    def status(request):
        _identity(request)
        return _response({
            "entries_available": callable(service_method("list_entries")),
            "delete_available": callable(service_method("delete_entry")),
            "cards_available": callable(service_method("list_cards")),
            "reveal_requires_user_auth": True,
        })
