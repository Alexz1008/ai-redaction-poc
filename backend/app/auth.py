import hashlib
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from jwt.exceptions import (
    InvalidTokenError,
    PyJWKClientConnectionError,
    PyJWKClientError,
)

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class User:
    tenant_id: str
    object_id: str

    @property
    def storage_prefix(self) -> str:
        return hashlib.sha256(f"{self.tenant_id}:{self.object_id}".encode()).hexdigest()


class TokenVerifier:
    def __init__(
        self,
        tenant_id: str,
        audience: str,
        authority_host: str = "https://login.microsoftonline.com",
    ):
        self.tenant_id = str(UUID(tenant_id))
        self.audience = str(UUID(audience))
        authority_host = authority_host.rstrip("/")
        if authority_host not in {
            "https://login.microsoftonline.com",
            "https://login.microsoftonline.us",
        }:
            raise ValueError("ENTRA_AUTHORITY_HOST must be a supported Entra HTTPS authority.")
        self.issuer = f"{authority_host}/{self.tenant_id}/v2.0"
        self.keys = PyJWKClient(
            f"{authority_host}/{self.tenant_id}/discovery/v2.0/keys",
            timeout=10,
        )

    def verify(self, token: str) -> User:
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "nbf", "iss", "aud", "tid", "oid"]},
                leeway=30,
            )
        except PyJWKClientConnectionError:
            logger.warning("Entra signing keys are unavailable.")
            raise HTTPException(503, "Sign-in verification is temporarily unavailable.") from None
        except (InvalidTokenError, PyJWKClientError):
            raise HTTPException(
                401, "Invalid or expired access token.", headers={"WWW-Authenticate": "Bearer"}
            ) from None

        if claims["tid"] != self.tenant_id or claims.get("ver") != "2.0":
            raise HTTPException(401, "An access token from the configured tenant is required.")
        if "access_as_user" not in claims.get("scp", "").split():
            raise HTTPException(403, "The access_as_user delegated permission is required.")
        try:
            object_id = str(UUID(claims["oid"]))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(401, "The access token has no valid user identity.") from None
        return User(self.tenant_id, object_id)


@lru_cache
def get_token_verifier() -> TokenVerifier:
    tenant = os.environ.get("ENTRA_TENANT_ID", "")
    audience = os.environ.get("ENTRA_API_CLIENT_ID", "")
    authority_host = os.environ.get("ENTRA_AUTHORITY_HOST", "https://login.microsoftonline.com")
    try:
        return TokenVerifier(tenant, audience, authority_host)
    except ValueError:
        logger.error(
            "ENTRA_TENANT_ID and ENTRA_API_CLIENT_ID must be UUIDs, and "
            "ENTRA_AUTHORITY_HOST must be https://login.microsoftonline.com or "
            "https://login.microsoftonline.us."
        )
        raise HTTPException(503, "Backend sign-in settings are not configured.") from None


def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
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
    if credentials is None:
        raise HTTPException(
            401, "Sign-in is required.", headers={"WWW-Authenticate": "Bearer"}
        )
    return get_token_verifier().verify(credentials.credentials)
