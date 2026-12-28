"""Home-network reachability for Settings. Auth required."""

from typing import Any

from fastapi import APIRouter, Depends, Request

from app.auth.deps import get_current_user
from app.config import get_settings
from app.domain.lan import assess_public_internet, discover_ips, lan_urls, posture_for_bind

router = APIRouter()


@router.get("/api/connection")
def get_connection(
    request: Request,
    _current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, object]:
    settings = get_settings()
    urls = lan_urls(
        advertised_url=settings.nmr_lan_url,
        advertised_host=settings.nmr_lan_host,
        request_host=request.headers.get("host"),
        frontend_port=settings.nmr_lan_port,
        discovered_ips=discover_ips(),
    )
    internet = assess_public_internet(
        bind_host=settings.nmr_bind_host,
        urls=[settings.nmr_public_url, settings.nmr_lan_url],
    )
    return {
        "lan_url": urls[0] if urls else "",
        "lan_urls": urls,
        "bind": settings.nmr_bind_host,
        "frontend_port": settings.nmr_lan_port,
        "auth_required": True,
        "public_internet": internet.exposed,
        "public_internet_check": internet.check,
        "public_internet_basis": internet.basis,
        "posture": posture_for_bind(settings.nmr_bind_host),
    }
