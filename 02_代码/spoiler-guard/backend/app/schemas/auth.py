from pydantic import BaseModel


class AuthStatusResponse(BaseModel):
    authenticated: bool = True
    service: str = "spoiler-guard-backend"
