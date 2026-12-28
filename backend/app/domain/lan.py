"""LAN reach helpers. Home wifi only — not a public internet tunnel."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

DOCKER_BRIDGE = ipaddress.ip_network("172.17.0.0/16")
# Compose user networks are allocated from 172.17.0.0/16 through 172.31.0.0/16.
# 172.16.0.0/16 stays a real private LAN.
DOCKER_NETWORKS = ipaddress.ip_network("172.16.0.0/12")
LAN_POSTURE = (
    "Anyone on this wifi can open NMR. Sign-in still required. Not exposed to the internet."
)
LOCAL_POSTURE = (
    "NMR listens on this computer only. Set NMR_BIND_HOST=0.0.0.0 to open it on home wifi. "
    "Sign-in still required."
)


def posture_for_bind(bind_host: str) -> str:
    if bind_host in {"0.0.0.0", "::", "::0"}:
        return LAN_POSTURE
    return LOCAL_POSTURE


DEFAULT_FRONTEND_PORT = 3010

_LOCAL_NAME_SUFFIXES = (".local", ".internal", ".localhost")


@dataclass(frozen=True)
class PublicInternetAssessment:
    """Best-effort only. NMR does not probe NAT, tunnels, or the public DNS."""

    exposed: bool
    check: str
    basis: str


def classify_host(host: str) -> str:
    """loopback, unspecified, private, public, local-name, public-name, or unknown."""
    value = (host or "").strip().lower().rstrip(".")
    if not value:
        return "unknown"
    if value in {"localhost", "localhost.localdomain"} or any(
        value.endswith(suffix) for suffix in _LOCAL_NAME_SUFFIXES
    ):
        return "local-name"
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return "public-name"
    if ip.is_loopback:
        return "loopback"
    if ip.is_unspecified:
        return "unspecified"
    if ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        return "private"
    return "public"


def host_from_url(url: str | None) -> str | None:
    if url is None:
        return None
    raw = url.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "//" + raw
    return urlparse(raw).hostname


def assess_public_internet(*, bind_host: str, urls: list[str | None]) -> PublicInternetAssessment:
    """True when the bind address or a configured URL host looks public.

    0.0.0.0 and private addresses are not treated as the public internet.
    A missing public URL is not proof that a router forward is absent.
    """
    reasons: list[str] = []
    exposed = False
    bind_label = (bind_host or "").strip() or "127.0.0.1"
    bind_class = classify_host(bind_label)
    reasons.append(f"bind {bind_label} is {bind_class}")
    if bind_class in {"public", "public-name"}:
        exposed = True
    saw_url = False
    for url in urls:
        host = host_from_url(url)
        if host is None:
            continue
        saw_url = True
        kind = classify_host(host)
        reasons.append(f"url host {host} is {kind}")
        if kind in {"public", "public-name"}:
            exposed = True
    if not saw_url:
        reasons.append("no configured public URL")
    return PublicInternetAssessment(
        exposed=exposed,
        check="best-effort",
        basis="best-effort: " + "; ".join(reasons),
    )


def is_container_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if not isinstance(ip, ipaddress.IPv4Address) or ip not in DOCKER_NETWORKS:
        return False
    return ip not in ipaddress.ip_network("172.16.0.0/16")


def is_lan_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if ip.is_loopback or is_container_ip(value):
        return False
    return bool(ip.is_private)


def parse_host(host: str) -> tuple[str, int | None]:
    value = (host or "").strip()
    if not value:
        return "", None
    if value.startswith("[") and "]" in value:
        name, rest = value[1:].split("]", 1)
        if rest.startswith(":") and rest[1:].isdigit():
            return name, int(rest[1:])
        return name, None
    if ":" in value:
        name, port = value.rsplit(":", 1)
        if port.isdigit():
            return name, int(port)
    return value, None


def _url(host: str, port: int) -> str:
    return f"http://{host}:{port}"


def lan_urls(
    *,
    advertised_url: str | None,
    advertised_host: str | None,
    request_host: str | None,
    frontend_port: int,
    discovered_ips: list[str],
) -> list[str]:
    if advertised_url:
        host = host_from_url(advertised_url)
        if not is_container_ip(host or ""):
            return [advertised_url.rstrip("/")]
    host_name, _request_port = parse_host(request_host or "")
    # Request Host is often the API via the Vite proxy (:8010). Always advertise the UI.
    port = frontend_port
    if advertised_host and not is_container_ip(advertised_host):
        return [_url(advertised_host, port)]
    urls: list[str] = []
    if is_lan_ip(host_name):
        urls.append(_url(host_name, port))
    for ip in discovered_ips:
        if not is_lan_ip(ip):
            continue
        candidate = _url(ip, port)
        if candidate not in urls:
            urls.append(candidate)
    return urls


def discover_ips() -> list[str]:
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 1))
            found.append(sock.getsockname()[0])
    except OSError:
        pass
    try:
        found.append(socket.gethostbyname(socket.gethostname()))
    except OSError:
        pass
    return found
