from fastapi import APIRouter, Depends

from app.core.security import require_local_token
from app.schemas.auth import AuthStatusResponse

router = APIRouter(dependencies=[Depends(require_local_token)])


@router.get("/auth/status", response_model=AuthStatusResponse)
def auth_status() -> AuthStatusResponse:
    # Intentionally returns no token or sensitive config.
    return AuthStatusResponse(authenticated=True)
