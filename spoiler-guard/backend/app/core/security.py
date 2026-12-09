"""Security helpers for local backend.

Phase 1/T2 scope:
- Generate a local service token using cryptographically secure randomness.
- Persist token in a local file (gitignored) and restrict access to the current
  Windows user when possible.
- If token file exists but cannot be read/validated, fail loudly (do not silently regenerate).
- Validate X-Local-Token on protected endpoints.

Do NOT treat CORS as a complete security boundary.
"""

from __future__ import annotations

import logging
import os
import secrets
import stat
import subprocess
from pathlib import Path

from fastapi import Header, HTTPException, Request, status

from app.core.config import settings

logger = logging.getLogger(__name__)

TOKEN_HEADER_NAME = "X-Local-Token"
_MIN_TOKEN_LEN = 32


class TokenSecurityError(RuntimeError):
    """Raised when local token cannot be safely loaded or created."""


def redact_sensitive(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 4:
        return "***"
    return f"{value[:2]}***{value[-2:]}"


def _token_path() -> Path:
    # Resolve relative paths from backend working directory.
    return Path(settings.local_token_path).expanduser().resolve()


def _is_windows() -> bool:
    return os.name == "nt"


def _try_restrict_windows_acl(path: Path) -> None:
    """Best-effort ACL restriction to current user on Windows.

    This is intentionally defensive: failure to tighten ACLs is reported as error because
    token file permissions are a security requirement for this phase.
    """
    if not _is_windows():
        return

    username = os.environ.get("USERNAME")
    if not username:
        raise TokenSecurityError("Cannot determine current Windows username for token ACL.")

    # Remove inheritance and grant read/write to current user only.
    # /inheritance:r removes inherited ACEs; /grant:r replaces granted permissions.
    cmds = [
        ["icacls", str(path), "/inheritance:r"],
        ["icacls", str(path), "/grant:r", f"{username}:(R,W)"],
    ]
    for cmd in cmds:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            stderr = (proc.stderr or "").strip()
            stdout = (proc.stdout or "").strip()
            detail = stderr or stdout or "unknown icacls error"
            raise TokenSecurityError(f"Failed to restrict token file ACL: {detail}")


def _try_restrict_posix_mode(path: Path) -> None:
    if _is_windows():
        return
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError as exc:
        raise TokenSecurityError(f"Failed to restrict token file permissions: {exc}") from exc


def _write_token_file(path: Path, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write atomically where possible.
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(token)
    os.replace(tmp_path, path)
    _try_restrict_posix_mode(path)
    _try_restrict_windows_acl(path)


def _read_token_file(path: Path) -> str:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TokenSecurityError(f"Token file exists but cannot be read: {exc}") from exc
    token = raw.strip()
    if len(token) < _MIN_TOKEN_LEN:
        raise TokenSecurityError("Token file exists but token is invalid or too short.")
    return token


def load_or_create_local_token() -> str:
    """Load token from local file or create it on first run.

    Security rules:
    - existing unreadable/invalid file -> raise (no silent regeneration)
    - generation uses secrets.token_urlsafe
    """
    path = _token_path()
    if path.exists():
        return _read_token_file(path)

    token = secrets.token_urlsafe(48)  # 48 bytes -> ~64 urlsafe chars
    if len(token) < _MIN_TOKEN_LEN:
        raise TokenSecurityError("Generated token does not meet minimum length.")
    _write_token_file(path, token)
    logger.info("Local service token file created at %s", path.name)  # filename only, no token
    return _read_token_file(path)


def get_local_token() -> str:
    # Thin wrapper so callers can be explicit; load/create is idempotent.
    return load_or_create_local_token()


async def require_local_token(
    request: Request,
    x_local_token: str | None = Header(default=None, alias=TOKEN_HEADER_NAME),
) -> None:
    try:
        expected = get_local_token()
    except TokenSecurityError as exc:
        # Do not expose internal path details in response body.
        logger.error("Token verification unavailable: %s", exc.__class__.__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local service token unavailable.",
        ) from exc

    # API clients and the extension use the header. The local browser workbench
    # uses an HttpOnly cookie set by GET /annotation, so the token never appears
    # in page HTML or JavaScript.
    supplied = x_local_token or request.cookies.get(settings.local_token_cookie_name)
    if not supplied:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing local service token.",
        )
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid local service token.",
        )
