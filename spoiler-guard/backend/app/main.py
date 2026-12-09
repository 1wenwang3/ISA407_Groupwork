import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.v1.annotation_page import WEB_DIR
from app.api.v1.annotation_page import router as annotation_page_router
from app.api.v1.auth import router as auth_router
from app.api.v1.danmaku import router as danmaku_router
from app.api.v1.danmaku_annotation import router as danmaku_annotation_router
from app.api.v1.danmaku_workbench import router as danmaku_workbench_router
from app.api.v1.detection import router as detection_router
from app.api.v1.health import router as health_router
from app.api.v1.story import router as story_router
from app.api.v1.story_review import router as story_review_router
from app.api.v1.story_review_page import WEB_DIR as STORY_REVIEW_WEB_DIR
from app.api.v1.story_review_page import router as story_review_page_router
from app.api.v1.subtitles import router as subtitles_router
from app.core.config import settings
from app.core.security import load_or_create_local_token
from app.db.session import init_db

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # T2: ensure local token exists (or fail loudly if existing token file is invalid/unreadable).
    load_or_create_local_token()
    logger.info("Local service token ready.")
    # Create local SQLite tables on first run. No external database is required.
    init_db()
    logger.info("Database ready.")
    yield


app = FastAPI(title="Spoiler Guard Backend", version="0.1.0", lifespan=lifespan)

# CORS is convenience only; not a complete security boundary.
allow_origins = [o.strip() for o in settings.cors_allow_origins.split(",") if o.strip()]
if allow_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

app.include_router(health_router)
app.include_router(annotation_page_router)
app.include_router(story_review_page_router)
app.mount("/annotation/static", StaticFiles(directory=Path(WEB_DIR)), name="annotation-static")
app.mount(
    "/story-review/static",
    StaticFiles(directory=Path(STORY_REVIEW_WEB_DIR)),
    name="story-review-static",
)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(danmaku_router, prefix="/api/v1")
app.include_router(danmaku_annotation_router, prefix="/api/v1")
app.include_router(danmaku_workbench_router, prefix="/api/v1")
app.include_router(detection_router, prefix="/api/v1")
app.include_router(subtitles_router, prefix="/api/v1")
app.include_router(story_router, prefix="/api/v1")
app.include_router(story_review_router, prefix="/api/v1")
