# Spoiler Guard Backend (Phase 0)

FastAPI + SQLite skeleton. Core NLP/LLM/timeline logic will be implemented in later phases.

## Setup (Windows PowerShell)

```powershell
cd D:\西浦\NLP\final_work\spoiler-guard\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Health check: `GET http://127.0.0.1:8000/health`

本地服务 token 不随仓库分发。首次启动时后端会自动生成 `data/.local_service_token`（见 `app/core/security.py`）；如需手动指定（macOS / Linux）：

```bash
cd spoiler-guard/backend
mkdir -p data && openssl rand -hex 32 > data/.local_service_token
```

扩展端在选项页填入同一字符串；接口经 `X-Local-Token` 头鉴权。

## Subtitle import (T3-A)

Both routes require the local token header (`X-Local-Token`).

- `POST /api/v1/subtitles/import` — `multipart/form-data` with fields `ep_id` and
  `file` (`.srt` or `.vtt`). Returns valid/imported/skipped counts plus per-block
  parse errors. Uploaded data is stored as `uploaded_srt` / `uploaded_vtt` only.
- `GET /api/v1/subtitles/{ep_id}?limit=200&offset=0` — returns cues for one
  episode ordered by `start_time_ms`, with strict per-episode isolation.

Normalized cues live in the `subtitle_cues` SQLite table. Annotation columns
(`spoiler_label`, `spoiler_type`, target timeline, evidence) are nullable and
are never filled by import. `ep_id`, `source_type`, `source_file_name`, and
`subtitle_id` are retained so future dataset exports/splits can group by
episode/source and avoid leakage.

File uploads require `python-multipart`, declared in `pyproject.toml`.

## Story event extraction (Phase 1)

`POST /api/v1/story/extract` requires the local token and a body such as
`{"series_key": "unnatural_death_s1", "ep_no": 1}`. It only runs when a verified
episode mapping with an explicit `ep_id` and real subtitle cues already exist.
The default API service is intentionally unconfigured and makes no external AI
call; tests inject fake clients. Extracted events are saved as unverified drafts
with null reveal times, and subtitle-backed time candidates remain review-only.

## EP02 manual annotation workbench

Start the backend from the repository root so the default database is
`data/spoiler_guard.db`:

```powershell
cd D:\西浦\NLP\final_work\spoiler-guard
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/annotation> in Edge/Chrome.

- The page defaults to EP02 (`ep_id=204579`), 100 rows per page, sorted by
  video time ascending, with the "unannotated" filter selected.
- EP01 remains available through the API (`episode_no=1`) so its completed
  human reviews can still be viewed and edited later.
- Human decisions are written to `danmaku_human_reviews`; EP01 and EP02 are
  isolated by `episode_no` and never copy each other's reviews.
- Fake/AI rows in `danmaku_ai_annotations` are neither displayed nor changed.
- `danmaku_samples` raw fields are never updated by the workbench.
- The page receives an HttpOnly, SameSite=Strict local-token cookie from
  `GET /annotation`; the token is not embedded in HTML or JavaScript.
- APIs remain token-protected. The `X-Local-Token` header still works for the
  extension and other API clients.

## Story event review workbench

Start the same backend from the repository root and open:

<http://127.0.0.1:8000/story-review>

- The page reviews the 53 imported v5 events, 161 stage candidates and 14
  cross-episode reveal points. `GET /story-review` sets the same HttpOnly
  SameSite=Strict token cookie as `/annotation`.
- The three review areas are the event list, event detail plus stage review,
  and the cross-episode reveal-point panel. Times are edited as `mm:ss` and
  stored as milliseconds.
- Confirming a stage never writes the event's formal `reveal_time_ms`;
  confirming one reveal point never changes another point. A reveal point
  without a basis/trigger cannot be confirmed.
- Every accepted update/confirm/reject/reset writes a row to
  `story_review_audit_logs` in the same transaction, including before/after
  snapshots, changed fields, reviewer, reason and timestamp.
- Imported `raw_evidence` is read-only and cannot be submitted through the API.
  Events/candidates cannot be deleted from the workbench.
- API prefix: `/api/v1/story/review`. It uses the local token header or the
  same-origin cookie and is not available without authentication.

## Notes
- Binds to `127.0.0.1` by default.
- LLM API key must stay in backend env only.
- Local token auth / rate limiting are Phase 0 placeholders, to be hardened in later phases.

## Spoiler detection model module (`app/ml`)

The independent model stack is documented in `app/ml/README.md`. It covers a
read-only human-review dataset reader, configurable preprocessing, a
dependency-free TF-IDF baseline, a lazy MacBERT interface, a gated training
framework, versioned JSON artifacts, and unified inference.

`/api/v1/detect/batch` intentionally remains `pending`; the model adapter is not
registered in the application. The core TF-IDF path uses the Python standard
library only. Optional MacBERT dependencies are listed in `ml_requirements.txt`
and must be installed in a separate, verified environment.
