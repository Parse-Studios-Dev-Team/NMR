"""Refuse login and bearer tokens when the Host is on the home network and the scheme is not HTTPS.

X-Forwarded-Proto is not consulted. A client can set that header, and the LAN
server would then treat plain HTTP as TLS.
"""

from __future__ import annotations

import ipaddress

from starlette.requests import Request

CLEARTEXT_LAN_DETAIL = "Sign-in over plain HTTP is refused on the home network."

_LOGIN_PATHS = frozenset({
    "/api/auth/login",
    "/api/auth/register",
    "/api/agent/auth",
})

_NAME_SUFFIXES = (".local", ".lan", ".home", ".internal")


def host_name(host_header: str) -> str:
    value = host_header.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end != -1 else value
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def is_lan_host(host_header: str) -> bool:
    name = host_name(host_header)
    if not name or name == "localhost":
        return False
    if any(name.endswith(suffix) for suffix in _NAME_SUFFIXES):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if address.is_loopback:
        return False
    return address.is_private or address.is_link_local


def refuses_cleartext_credentials(
    *,
    host: str,
    scheme: str,
    method: str,
    path: str,
    authorization: str | None,
) -> bool:
    if scheme == "https" or not is_lan_host(host):
        return False
    if authorization:
        return True
    normalized = path[:-1] if path.endswith("/") and path != "/" else path
    return method.upper() == "POST" and normalized in _LOGIN_PATHS


def request_refuses_cleartext_credentials(request: Request) -> bool:
    return refuses_cleartext_credentials(
        host=request.headers.get("host") or request.url.netloc,
        scheme=request.url.scheme,
        method=request.method,
        path=request.url.path,
        authorization=request.headers.get("authorization"),
    )
