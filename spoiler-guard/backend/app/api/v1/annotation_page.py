"""Serve the local browser annotation workbench.

The page is served on the same origin as the API. On first load the server sets
an HttpOnly, SameSite=Strict cookie containing the existing local token. The
token never appears in the HTML or JavaScript, and the normal X-Local-Token
header remains supported for API clients and the browser extension.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.security import TokenSecurityError, load_or_create_local_token

WEB_DIR = Path(__file__).resolve().parents[2] / "web" / "annotation"
INDEX_FILE = WEB_DIR / "index.html"

router = APIRouter()


@router.get("/annotation", include_in_schema=False)
@router.get("/annotation/", include_in_schema=False)
def annotation_page() -> FileResponse:
    try:
        token = load_or_create_local_token()
    except TokenSecurityError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local service token unavailable.",
        ) from exc

    if not INDEX_FILE.exists():
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Annotation page is missing.",
        )

    response = FileResponse(INDEX_FILE, media_type="text/html")
    response.set_cookie(
        key=settings.local_token_cookie_name,
        value=token,
        max_age=settings.local_token_cookie_max_age_seconds,
        httponly=True,
        samesite="strict",
        secure=False,
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
