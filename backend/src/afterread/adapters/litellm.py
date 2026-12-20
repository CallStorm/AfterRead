"""Read B's trusted catalog. Model IDs alone cannot establish a recipient."""

import json
import os
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit


class GatewayUnavailable(Exception):
    pass


class UnverifiedBinding(Exception):
    pass


def _catalog():
    try:
        url = urlsplit(os.getenv("AFTERREAD_GATEWAY_CATALOG_URL", ""))
        key = os.getenv("AFTERREAD_GATEWAY_KEY", "").strip()
        if (
            not url.hostname
            or url.scheme not in ("http", "https")
            or url.username is not None
            or (url.scheme == "http" and url.hostname not in ("127.0.0.1", "::1"))
            or url.query
            or url.fragment
            or not key
        ):
            raise GatewayUnavailable
        transport = HTTPSConnection if url.scheme == "https" else HTTPConnection
        conn = transport(url.hostname, url.port, timeout=3)
        try:
            conn.request(
                "GET", url.path or "/", headers={"Authorization": f"Bearer {key}"}
            )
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
    matches = []
    for row in _catalog():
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
