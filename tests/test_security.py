import base64
import json

import pytest
from fastapi import HTTPException

from app.core import config, security


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000]
    monkeypatch.setattr(config, "ADMIN_TOKEN", "test-session-secret")
    monkeypatch.setattr(security.time, "time", lambda: now[0])
    return now


def tamper_payload(token: str) -> str:
    payload, signature = token.split(".", 1)
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    data["channel_id"] = "other"
    changed = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return changed + "." + signature


@pytest.mark.parametrize("invalid", ["missing", "malformed", "payload", "signature", "expired"])
def test_dashboard_rejects_invalid_or_expired_session(clock, invalid):
    token = security.create_dashboard_session_token("channel", "viewer")
    assert security.verify_dashboard_session_token(token)["channel_id"] == "channel"
    if invalid == "missing":
        token = None
    elif invalid == "malformed":
        token = "invalid"
    elif invalid == "payload":
        token = tamper_payload(token)
    elif invalid == "signature":
        token = token.split(".")[0] + ".invalid"
    else:
        clock[0] += security.DASHBOARD_SESSION_TTL_SECONDS + 1
    with pytest.raises(HTTPException) as error:
        security.verify_dashboard_session_token(token)
    assert error.value.status_code == 401


@pytest.mark.parametrize("invalid", ["malformed", "payload", "signature", "expired"])
def test_oauth_state_rejects_tampering_and_expiry(clock, invalid):
    token = security.create_oauth_state_token(security.OAUTH_STATE_PURPOSE_DASHBOARD)
    verified = security.verify_oauth_state_token(token)
    assert verified is not None and verified["purpose"] == "dashboard" and verified["nonce"]
    if invalid == "malformed":
        token = "invalid"
    elif invalid == "payload":
        token = tamper_payload(token)
    elif invalid == "signature":
        token = token.split(".")[0] + ".invalid"
    else:
        clock[0] += security.OAUTH_STATE_TTL_SECONDS + 1
    assert security.verify_oauth_state_token(token) is None


def test_missing_signing_secret_prevents_session_creation(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", None)
    monkeypatch.setattr(config, "CLIENT_SECRET", None)
    with pytest.raises(HTTPException) as error:
        security.create_dashboard_session_token("channel")
    assert error.value.status_code == 503


def test_invalid_session_renders_login_without_loading_dashboard(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("CLIENT_SECRET", "test-client-secret")
    monkeypatch.setattr(config, "CLIENT_SECRET", "test-client-secret")
    from app.features.dashboard.router import dashboard_router, get_async_db

    app = FastAPI()
    app.include_router(dashboard_router)
    app.dependency_overrides[get_async_db] = lambda: None
    with TestClient(app) as client:
        client.cookies.set(security.DASHBOARD_SESSION_COOKIE, "invalid")
        response = client.get("/auth/dashboard")
        assert response.status_code == 200
        assert 'href="/auth/dashboard/login"' in response.text
