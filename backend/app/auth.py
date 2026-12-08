import base64
import hashlib
import logging
import os
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)

_CLAIM_NAMES = {
    "tid": "tid",
    "http://schemas.microsoft.com/identity/claims/tenantid": "tid",
    "oid": "oid",
    "http://schemas.microsoft.com/identity/claims/objectidentifier": "oid",
    "scp": "scp",
    "http://schemas.microsoft.com/identity/claims/scope": "scp",
}


class _Claim(BaseModel):
    typ: str
    val: str


class _Principal(BaseModel):
    auth_typ: Literal["aad"]
    claims: list[_Claim]


@dataclass(frozen=True)
class User:
    tenant_id: str
    object_id: str

    @property
    def storage_prefix(self) -> str:
        return hashlib.sha256(f"{self.tenant_id}:{self.object_id}".encode()).hexdigest()


def _easy_auth_user(request: Request) -> User:
    encoded = request.headers.get("x-ms-client-principal")
    if not encoded:
        raise HTTPException(
            401, "Sign-in is required.", headers={"WWW-Authenticate": "Bearer"}
        )
    # Only App Service's authentication proxy may supply this unsigned header.
    if not os.environ.get("WEBSITE_SITE_NAME"):
        logger.error("Easy Auth identity headers require Azure App Service hosting.")
        raise HTTPException(503, "Backend Easy Auth hosting is not configured.")
    try:
        principal = _Principal.model_validate_json(base64.b64decode(encoded, validate=True))
        claims: dict[str, str] = {}
        for claim in principal.claims:
            name = _CLAIM_NAMES.get(claim.typ)
            if name is not None:
                if name in claims:
                    raise ValueError("Ambiguous Easy Auth claim.")
                claims[name] = claim.val
        user = User(str(UUID(claims["tid"])), str(UUID(claims["oid"])))
    except (ValueError, KeyError):
        raise HTTPException(
            401, "Easy Auth did not supply a valid Microsoft user identity.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    if "access_as_user" not in claims.get("scp", "").split():
        raise HTTPException(
            403, "The access_as_user delegated permission is required."
        )
    return user


def current_user(
    request: Request,
    _credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> User:
    bypass = os.environ.get("DEV_AUTH_BYPASS", "false").lower()
    if bypass not in {"true", "false"}:
        logger.error("DEV_AUTH_BYPASS must be true or false.")
        raise HTTPException(503, "DEV_AUTH_BYPASS must be true or false.")
    if bypass == "true":
        local_hosts = {"localhost", "127.0.0.1", "::1"}
        try:
            origin = urlsplit(request.headers.get("origin", "")).hostname
        except ValueError:
            raise HTTPException(403, "Invalid origin for local development.") from None
        if (
            os.environ.get("WEBSITE_SITE_NAME")
            or request.client is None
            or request.client.host not in {"127.0.0.1", "::1"}
            or request.url.hostname not in local_hosts
            or ("origin" in request.headers and origin not in local_hosts)
        ):
            logger.warning("Rejected a non-local development authentication bypass request.")
            raise HTTPException(403, "Development authentication bypass is local-only.")
        logger.warning("Authentication bypass active: using the shared local development user.")
        return User("local-development", "shared-user")
    return _easy_auth_user(request)
