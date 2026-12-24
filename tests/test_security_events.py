import logging
from unittest.mock import Mock

from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from app.core import security_events


def test_rejection_counts_are_bounded_and_responses_unchanged(monkeypatch, caplog):
    events = security_events.SecurityEvents(threshold=2)
    clock = Mock()
    clock.time.return_value = 0
    monkeypatch.setattr(security_events, "time", clock)
    app = FastAPI()

    @app.get("/api/{code}")
    async def respond(request: Request, code: int):
        events.record(request, code)
        return Response("private", status_code=code)

    with TestClient(app) as client:
        for code in [200, 200, 401, 403, 429]:
            response = client.get(f"/api/{code}?token=private")
            assert (response.status_code, response.text) == (code, "private")
        assert not caplog.records
        for code in [401, 401, 403, 429]:
            client.get(f"/api/{code}")
        clock.time.return_value = 60
        client.get("/api/401")
        assert len(caplog.records) == 3
        client.get("/api/401")
        warnings = [r for r in caplog.records if r.name == "security"]
        assert [r.args for r in warnings] == [(401, 2), (403, 2), (429, 2), (401, 2)]
        assert all("security_http_threshold" in r.getMessage() for r in warnings)


def test_management_trail_uses_route_template_and_preserves_errors(caplog):
    app = FastAPI()
    app.middleware("http")(security_events.observe_http)

    @app.patch("/operator/cards/{key}")
    async def update(key: str):
        if key == "private-failure":
            raise RuntimeError("private")
        return Response(status_code=204)

    @app.post("/admin/refresh/{channel}")
    async def refresh():
        return Response(status_code=409)

    with caplog.at_level(logging.INFO, logger="security"), TestClient(app, raise_server_exceptions=False) as http:
        assert http.patch("/operator/cards/private?token=private", content="private").status_code == 204
        assert http.patch("/operator/cards/private-failure").status_code == 500
        assert http.post("/admin/refresh/private").status_code == 409
        assert http.post("/admin/private").status_code == 404
    logged = [r for r in caplog.records if r.name == "security"]
    assert [r.args for r in logged] == [
        ("PATCH", "/operator/cards/{key}", 204),
        ("PATCH", "/operator/cards/{key}", 500),
        ("POST", "/admin/refresh/{channel}", 409),
    ]
    assert all("management_access" in r.getMessage() and "private" not in r.getMessage() for r in logged)
