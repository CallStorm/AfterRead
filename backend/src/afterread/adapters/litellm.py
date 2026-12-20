"""Read B's trusted catalog. Model IDs alone cannot establish a recipient."""

import base64
import json
import os
from pathlib import Path
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit


class GatewayUnavailable(Exception):
    pass


class UnverifiedBinding(Exception):
    pass


def endpoint():
    try:
        url = urlsplit(os.getenv("AFTERREAD_GATEWAY_CATALOG_URL", ""))
        docker_local = (
            url.hostname == "host.docker.internal"
            and url.port == 8080
            and os.getenv("AFTERREAD_BIFROST_LOCAL") == "1"
            and url.path == "/v1/models"
        )
        if (
            not url.hostname
            or url.scheme not in ("http", "https")
            or url.username is not None
            or url.query
            or url.fragment
            or (
                url.scheme == "http"
                and url.hostname not in ("127.0.0.1", "::1")
                and not docker_local
            )
        ):
            raise GatewayUnavailable
        return url
    except ValueError:
        raise GatewayUnavailable from None


def auth_headers():
    mode = os.getenv("AFTERREAD_GATEWAY_AUTH", "bearer")
    path = os.getenv("AFTERREAD_GATEWAY_KEY_FILE")
    try:
        key = (
            Path(path).read_text(encoding="utf-8-sig")
            if path
            else os.getenv("AFTERREAD_GATEWAY_KEY", "")
        ).strip()
    except (OSError, UnicodeError):
        raise GatewayUnavailable from None
    if not key or not key.isprintable():
        raise GatewayUnavailable
    if mode == "basic" and all(key.partition(":")[::2]):
        return {
            "Authorization": "Basic " + base64.b64encode(key.encode()).decode("ascii")
        }
    if mode == "bifrost" and key.isascii():
        return {"x-bf-vk": key}
    if mode == "bearer" and key.isascii():
        return {"Authorization": "Bearer " + key}
    raise GatewayUnavailable


def _catalog():
    try:
        url = endpoint()
        transport = HTTPSConnection if url.scheme == "https" else HTTPConnection
        conn = transport(url.hostname, url.port, timeout=3)
        try:
            conn.request("GET", url.path or "/", headers=auth_headers())
            response = conn.getresponse()
            if response.status != 200:
                raise GatewayUnavailable
            payload = response.read(1_048_577)
            if len(payload) > 1_048_576:
                raise GatewayUnavailable
            rows = json.loads(payload)["data"]
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise GatewayUnavailable
            return rows
        finally:
            conn.close()
    except (OSError, HTTPException, ValueError, TypeError, KeyError, RecursionError):
        raise GatewayUnavailable from None


def resolve(alias: str, purpose: str, dimensions: int | None) -> tuple[str, str, int]:
    catalog = _catalog()
    # Standard /v1/models omits routing policy. Require an operator-pinned
    # mapping AND an exact live ID, rejecting conflicts rather than guessing.
    path = os.getenv("AFTERREAD_GATEWAY_BINDINGS_FILE")
    if path:
        try:
            policy = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if not isinstance(policy, list) or not all(
                isinstance(r, dict) for r in policy
            ):
                raise GatewayUnavailable
        except (ValueError, OSError, RecursionError):
            raise GatewayUnavailable from None
        entries = [r for r in catalog if r.get("id") == alias]
        catalog = [
            r for r in policy if r.get("id") == alias and r.get("purpose") == purpose
        ]
        if len(entries) != 1 or len(catalog) != 1:
            raise UnverifiedBinding
        live, pin = entries[0], catalog[0]
        if any(
            k in live and live[k] != pin.get(k)
            for k in ("recipient", "revision", "purpose", "dimensions")
        ):
            raise UnverifiedBinding
        if (
            live.get("alias", alias) != alias
            or live.get("owned_by", pin.get("recipient")) != pin.get("recipient")
            or live.get("provider", pin.get("recipient")) != pin.get("recipient")
        ):
            raise UnverifiedBinding
    matches = []
    for row in catalog:
        if alias not in (row.get("alias"), row.get("id")):
            continue
        if (
            "id" in row and "alias" in row and row["id"] != row["alias"]
        ) or not row.get("purpose"):
            raise UnverifiedBinding
        if row["purpose"] == purpose:
            matches.append(row)
    if len(matches) != 1:
        raise UnverifiedBinding
    row = matches[0]
    recipient, revision = row.get("recipient"), row.get("revision")
    if (
        not isinstance(recipient, str)
        or not recipient.strip()
        or type(revision) is not int
        or not 0 < revision <= 2147483647
        or row.get("dimensions") != dimensions
        or (dimensions is not None and type(row.get("dimensions")) is not int)
    ):
        raise UnverifiedBinding
    return purpose, recipient, revision
