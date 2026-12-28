"""Signed snapshot export and the live household snapshot it copies."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_export
from app.database import get_db
from app.domain.export import (
    build_signed_export,
    household_snapshot,
    render_pdf,
    verify_signed_export,
)
from app.models.export import ExportRequest

router = APIRouter()


@router.get("/api/snapshot")
def get_snapshot(
    as_of: date | None = None,
    account_id: list[int] | None = Query(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return household_snapshot(db, current_user["id"], account_id, as_of)


@router.post("/api/export")
def post_export(
    payload: ExportRequest,
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> Any:
    document = build_signed_export(
        db,
        current_user,
        payload.account_ids,
        payload.as_of,
        date_from=payload.date_from,
        date_to=payload.date_to,
    )
    if payload.format == "pdf":
        return _pdf_response(document)
    return document


@router.post("/api/export/pdf")
def post_export_pdf(
    document: dict[str, Any],
    current_user: dict[str, Any] = Depends(require_export),
    db: Connection = Depends(get_db),
) -> Response:
    del current_user, db
    if not verify_signed_export(document):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="export signature is invalid")
    return _pdf_response(document)


def _pdf_response(document: dict[str, Any]) -> Response:
    filename = f"nmr-snapshot-{document['as_of']}.pdf"
    return Response(
        content=render_pdf(document),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
