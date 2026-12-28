"""Read-only backup status and household system info. The sidecar writes status.json; this does not dump."""

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.deps import require_backup, require_system
from app.config import get_settings
from app.domain.build_info import get_system_info

router = APIRouter()


@router.get("/api/ops/backup")
def get_backup_status(
    current_user: dict[str, Any] = Depends(require_backup),
) -> dict[str, Any]:
    del current_user
    path = Path(get_settings().backup_status_path)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="backup has not run")
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/api/ops/build")
def get_build(
    current_user: dict[str, Any] = Depends(require_system),
) -> dict[str, Any]:
    del current_user
    return get_system_info()
