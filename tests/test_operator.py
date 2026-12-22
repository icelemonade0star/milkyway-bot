import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
import pyvips
from playwright.sync_api import Route, expect, sync_playwright
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core import config, security
from app.core.database import get_async_db
from app.features.operator.cards import initialize_deck
from app.features.operator.router import operator_router

SITE = "https://test.local"
HEADERS = {"Origin": SITE, "X-Operator-Request": "1"}
IMAGE_URL = "/operator/tarot/images/cups-12"


@pytest.fixture
def operator(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ADMIN_TOKEN", "test-session-secret")
    monkeypatch.setattr(config, "PUBLIC_SITE_URL", SITE)
    monkeypatch.setattr(config, "OPERATOR_CHANNEL_IDS", frozenset({"owner"}))
    monkeypatch.setattr(config, "TAROT_DIR", tmp_path / "cards")
    return security.create_dashboard_session_token("owner", operator_only=True)


def test_operator_checks_every_route_and_rechecks_revocation(operator, monkeypatch):
    app = FastAPI()
    app.include_router(operator_router)
    client = TestClient(app, base_url=SITE)
    assert client.get("/operator").status_code == 401
    client.cookies.set("dashboard_session", security.create_dashboard_session_token("other"))
    for method, path in [("GET", "/operator"), ("GET", IMAGE_URL), ("PUT", IMAGE_URL + "?version=1"),
                         ("PATCH", "/operator/tarot/cups-12")]:
        assert client.request(method, path, headers=HEADERS).status_code == 403
    client.cookies.set("dashboard_session", operator)
    with pytest.raises(HTTPException):
        security.verify_dashboard_session_token(operator)
    assert client.put(IMAGE_URL + "?version=1", headers={**HEADERS, "Origin": "https://other.test"}).status_code == 403
    assert client.put(IMAGE_URL + "?version=1", headers={"Origin": SITE}).status_code == 403
    monkeypatch.setattr(config, "OPERATOR_CHANNEL_IDS", frozenset())
    assert client.get("/operator").status_code == 403


def test_dashboard_oauth_allows_operator_without_registering_bot(operator, monkeypatch):
    monkeypatch.setattr(config, "CLIENT_SECRET", "test-client-secret")
    from app.features.auth.platforms import chzzk
    provider = SimpleNamespace(get_access_token=AsyncMock(return_value=True), get_user_info=AsyncMock(return_value=True),
                               channel_id="owner", channel_name="operator")
    monkeypatch.setattr(chzzk, "get_chzzk_auth", lambda db: provider)
    monkeypatch.setattr(chzzk.AuthService, "get_auth_token_by_id", AsyncMock(return_value=None))
    create_bot = AsyncMock()
    monkeypatch.setattr(chzzk.AuthService, "save_default_platform_auth", create_bot)
    app = FastAPI()
    app.include_router(chzzk.chzzk_auth_router)
    app.dependency_overrides[get_async_db] = lambda: None
    client = TestClient(app, base_url=SITE, follow_redirects=False)

    def login(state):
        client.cookies.set("oauth_state", state)
        return client.get("/callback", params={"state": state, "code": "test"})

    state = security.create_oauth_state_token(security.OAUTH_STATE_PURPOSE_DASHBOARD)
    response = login(state)
    assert response.status_code == 303 and response.headers["location"] == "/operator"
    session = response.cookies["dashboard_session"]
    assert security.verify_dashboard_session_token(session, allow_operator_only=True)["channel_id"] == "owner"
    with pytest.raises(HTTPException):
        security.verify_dashboard_session_token(session)
    provider.channel_id = "other"
    assert login(state).status_code == 403
    assert login(state + "invalid").status_code == 400
    monkeypatch.setattr(chzzk.AuthService, "get_auth_token_by_id", AsyncMock(return_value=True))
    registered = login(state)
    assert registered.headers["location"] == "/auth/dashboard"
    assert security.verify_dashboard_session_token(registered.cookies["dashboard_session"])["channel_id"] == "other"
    create_bot.assert_not_awaited()


@pytest.fixture
def client(operator):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI에 테스트용 PostgreSQL이 필요합니다.")
        pytest.skip("TEST_POSTGRES_URL 미지정")

    @asynccontextmanager
    async def lifespan(app):
        schema = "operator_test_" + uuid4().hex
        admin = create_async_engine(url)
        engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
        async with admin.begin() as conn:
            await conn.execute(CreateSchema(schema))
        try:
            await initialize_deck(engine)
            app.state.SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
            app.state.engine = engine
            yield
        finally:
            await engine.dispose()
            async with admin.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
            await admin.dispose()

    app = FastAPI(lifespan=lifespan)
    app.include_router(operator_router)
    app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)))
    with TestClient(app, base_url=SITE) as client:
        client.cookies.set("dashboard_session", operator)
        yield client


def png(width=60):
    return pyvips.Image.black(width, 90, bands=3).pngsave_buffer()


def test_image_failure_preserves_card_and_reseed_keeps_changes(client):
    card = {"name": "수정본", "english": "Knight", "upright": "하나", "reversed": "둘", "active": True, "version": 1}
    path = "/operator/tarot/cups-12"
    assert client.patch(path, headers=HEADERS, json=card).status_code == 200
    assert client.patch(path, headers=HEADERS, json=card).status_code == 409
    result = client.put(IMAGE_URL + "?version=2", headers=HEADERS, content=png())
    assert result.status_code == 200
    saved = client.get(IMAGE_URL).content
    image = pyvips.Image.webpload_buffer(saved)
    assert (image.width, image.height) == (60, 90)
    assert not image.get_typeof("exif-data")
    frame = pyvips.Image.black(60, 90, bands=3)
    animation = frame.join(frame.invert(), "vertical").webpsave_buffer(page_height=90)
    for data, code in [(b"bad", 422), (png(80), 422), (animation, 422), (b"x" * (5 * 1024 * 1024 + 1), 413)]:
        assert client.put(IMAGE_URL + "?version=3", headers=HEADERS, content=data).status_code == code
    assert client.put(IMAGE_URL + "?version=2", headers=HEADERS, content=png()).status_code == 409
    client.portal.call(initialize_deck, client.app.state.engine)
    assert client.get(IMAGE_URL).content == saved
    assert client.get("/operator").context["cards"][47]["name"] == "수정본"
    assert client.put(IMAGE_URL + "?version=3", headers=HEADERS, content=png()).status_code == 200
    assert len(list(config.TAROT_DIR.glob("*.webp"))) == 1


def test_operator_browser_batch_retry_and_edit(client):
    failed_once = False

    def handle(route: Route):
        nonlocal failed_once
        request = route.request
        if request.method == "PUT" and "cups-12" in request.url and not failed_once:
            failed_once = True
            route.fulfill(status=429, json={"detail": "재시도"})
            return
        response = client.request(request.method, request.url, content=request.post_data_buffer,
                                  headers=request.headers)
        route.fulfill(status=response.status_code, body=response.content,
                      content_type=response.headers["content-type"])

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 840})
        page.route("**/*", handle)
        page.goto(SITE + "/operator")
        expect(page.locator(".card")).to_have_count(78)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        files = ["major-00.png", "cups-12.png", "swords-13.png", "swords-13.jpg", "invalid.png"]
        page.locator("#batch").set_input_files([
            {"name": name, "mimeType": "image/png", "buffer": png()} for name in files
        ])
        expect(page.locator("#queue .bad")).to_have_count(3)
        page.locator("#send").click()
        expect(page.locator("#queue .ok")).to_have_count(1)
        page.locator("#send").click()
        expect(page.locator("#queue .ok")).to_have_count(2)
        page.get_by_role("button", name="닫기", exact=True).last.click()
        page.locator("#groups button[data-group=cups]").click()
        page.locator("#query").fill("나이트")
        expect(page.locator(".card")).to_have_count(1)
        page.locator(".card").click()
        page.locator("[name=upright]").fill("테스트 정방향")
        page.locator("[name=reversed]").fill("테스트 역방향")
        page.locator("#active").check()
        page.get_by_role("button", name="저장").click()
        expect(page.locator("#editor")).not_to_be_visible()
        page.reload()
        expect(page.locator("#imageCount")).to_have_text("2 / 78")
        expect(page.locator("#textCount")).to_have_text("1 / 78")
        expect(page.locator("#activeCount")).to_have_text("1 / 78")
        page.locator("#missing").select_option("text")
        expect(page.locator(".card")).to_have_count(77)
        browser.close()
