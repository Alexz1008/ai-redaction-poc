import base64
import json
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth import User, current_user


def principal_headers(principal):
    return {
        "X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps(principal).encode()).decode()
    }


@pytest.fixture
def local_auth_app(monkeypatch):
    monkeypatch.delenv("DEV_AUTH_BYPASS", raising=False)
    monkeypatch.delenv("WEBSITE_SITE_NAME", raising=False)
    app = FastAPI()

    @app.get("/user")
    def user_identity(user: User = Depends(current_user)):
        return {"prefix": user.storage_prefix}

    return app


@pytest.fixture
def easy_auth(local_auth_app, monkeypatch):
    monkeypatch.setenv("WEBSITE_SITE_NAME", "test-backend")
    principal = {
        "auth_typ": "aad",
        "claims": [
            {"typ": "tid", "val": str(uuid4())},
            {"typ": "oid", "val": str(uuid4())},
            {"typ": "scp", "val": "other_scope access_as_user"},
        ],
    }
    return TestClient(local_auth_app), principal


@pytest.mark.parametrize("mapped", [False, True])
def test_easy_auth_identity_preserves_document_owner(easy_auth, mapped):
    client, principal = easy_auth
    tenant, user = (claim["val"] for claim in principal["claims"][:2])
    if mapped:
        for claim, name in zip(principal["claims"], [
            "tenantid", "objectidentifier", "scope",
        ]):
            claim["typ"] = f"http://schemas.microsoft.com/identity/claims/{name}"
    response = client.get("/user", headers=principal_headers(principal))
    assert response.status_code == 200
    assert response.json() == {"prefix": User(tenant, user).storage_prefix}


@pytest.mark.parametrize("encoded", [
    "not base64!",
    base64.b64encode(b"not json").decode(),
    base64.b64encode(b"\xff").decode(),
    base64.b64encode(b"[]").decode(),
    base64.b64encode(b'{"auth_typ":"aad","claims":[null]}').decode(),
])
def test_malformed_platform_principal_is_rejected(easy_auth, encoded):
    client, _ = easy_auth
    response = client.get("/user", headers={"X-MS-CLIENT-PRINCIPAL": encoded})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("claim_type,value", [
    ("tid", None),
    ("oid", None),
    ("tid", "invalid"),
    ("oid", "invalid"),
    ("oid", 123),
])
def test_missing_or_invalid_platform_user_is_rejected(easy_auth, claim_type, value):
    client, principal = easy_auth
    principal["claims"] = [
        claim for claim in principal["claims"] if claim["typ"] != claim_type
    ]
    if value is not None:
        principal["claims"].append({"typ": claim_type, "val": value})
    assert client.get("/user", headers=principal_headers(principal)).status_code == 401


def test_non_microsoft_identity_is_rejected(easy_auth):
    client, principal = easy_auth
    principal["auth_typ"] = "google"
    assert client.get("/user", headers=principal_headers(principal)).status_code == 401


def test_conflicting_mapped_identity_is_rejected(easy_auth):
    client, principal = easy_auth
    principal["claims"].append({
        "typ": "http://schemas.microsoft.com/identity/claims/objectidentifier",
        "val": str(uuid4()),
    })
    assert client.get("/user", headers=principal_headers(principal)).status_code == 401


@pytest.mark.parametrize("scope", [None, "other_scope", "not_access_as_user"])
def test_delegated_api_scope_is_still_required(easy_auth, scope):
    client, principal = easy_auth
    principal["claims"] = [
        claim for claim in principal["claims"] if claim["typ"] != "scp"
    ]
    if scope is not None:
        principal["claims"].append({"typ": "scp", "val": scope})
    assert client.get("/user", headers=principal_headers(principal)).status_code == 403


def test_principal_headers_are_not_trusted_outside_app_service(easy_auth, monkeypatch):
    client, principal = easy_auth
    monkeypatch.delenv("WEBSITE_SITE_NAME")
    assert client.get("/user", headers=principal_headers(principal)).status_code == 503


def test_bearer_token_without_platform_identity_is_not_accepted(easy_auth):
    client, _ = easy_auth
    response = client.get("/user", headers={"Authorization": "Bearer unverified"})
    assert response.status_code == 401


def test_local_bypass_is_disabled_by_default(local_auth_app):
    client = TestClient(local_auth_app, client=("127.0.0.1", 1234))
    assert client.get("/user").status_code == 401


def test_identity_id_and_name_alone_are_not_enough(local_auth_app):
    client = TestClient(local_auth_app)
    response = client.get("/user", headers={
        "X-MS-CLIENT-PRINCIPAL-ID": str(uuid4()),
        "X-MS-CLIENT-PRINCIPAL-NAME": "untrusted",
    })
    assert response.status_code == 401


@pytest.mark.parametrize("peer,base_url,origin", [
    ("127.0.0.1", "http://localhost", "http://localhost:4200"),
    ("::1", "http://[::1]", "http://[::1]:4200"),
])
def test_local_bypass_uses_a_stable_shared_identity(
    local_auth_app, monkeypatch, peer, base_url, origin
):
    monkeypatch.setenv("DEV_AUTH_BYPASS", "true")
    client = TestClient(local_auth_app, base_url=base_url, client=(peer, 1234))
    response = client.get("/user", headers={"origin": origin})
    assert response.status_code == 200
    assert response.json() == {"prefix": User("local-development", "shared-user").storage_prefix}
    assert client.get("/user").json() == response.json()


@pytest.mark.parametrize("peer,base_url,origin,hosted", [
    ("192.0.2.1", "http://localhost", "http://localhost:4200", False),
    ("127.0.0.1", "https://public.example", "http://localhost:4200", False),
    ("127.0.0.1", "http://localhost", "https://public.example", False),
    ("127.0.0.1", "http://localhost", "null", False),
    ("127.0.0.1", "http://localhost", "http://localhost:4200", True),
])
def test_local_bypass_rejects_non_local_use(
    local_auth_app, monkeypatch, peer, base_url, origin, hosted
):
    monkeypatch.setenv("DEV_AUTH_BYPASS", "true")
    if hosted:
        monkeypatch.setenv("WEBSITE_SITE_NAME", "hosted-dev")
    client = TestClient(local_auth_app, base_url=base_url, client=(peer, 1234))
    assert client.get("/user", headers={"origin": origin}).status_code == 403


def test_invalid_bypass_configuration_fails_explicitly(local_auth_app, monkeypatch):
    monkeypatch.setenv("DEV_AUTH_BYPASS", "yes")
    client = TestClient(local_auth_app, client=("127.0.0.1", 1234))
    assert client.get("/user").status_code == 503
