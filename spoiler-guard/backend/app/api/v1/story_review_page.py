"""Serve the local story-event review workbench.

Same-origin page. The local token is delivered as an HttpOnly SameSite=Strict
cookie, exactly like ``/annotation``; the token is never embedded in the page.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.security import TokenSecurityError, load_or_create_local_token

WEB_DIR = Path(__file__).resolve().parents[2] / "web" / "story_review"
INDEX_FILE = WEB_DIR / "index.html"

router = APIRouter()


@router.get("/story-review", include_in_schema=False)
@router.get("/story-review/", include_in_schema=False)
def story_review_page() -> FileResponse:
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
            detail="Story review page is missing.",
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
