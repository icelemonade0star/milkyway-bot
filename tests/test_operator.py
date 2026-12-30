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
from playwright.sync_api import Route, expect
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core import config, security
from app.core.database import get_async_db
from app.features.operator.cards import initialize_deck
from app.features.operator.router import operator_router
from app.features.operator.tarot import tarot_router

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
                         ("PATCH", "/operator/tarot/cups-12"), ("POST", "/operator/tarot/activate")]:
        assert client.request(method, path, headers=HEADERS).status_code == 403
    client.cookies.set("dashboard_session", operator)
    with pytest.raises(HTTPException):
        security.verify_dashboard_session_token(operator)
    assert client.put(IMAGE_URL + "?version=1", headers={**HEADERS, "Origin": "https://other.test"}).status_code == 403
    assert client.put(IMAGE_URL + "?version=1", headers={"Origin": SITE}).status_code == 403
    assert client.post("/operator/tarot/activate", headers={"Origin": SITE}).status_code == 403
    monkeypatch.setattr(config, "OPERATOR_CHANNEL_IDS", frozenset())
    assert client.get("/operator").status_code == 403


def test_bot_registration_state_cookie_is_protected(monkeypatch):
    from app.features.auth.platforms import chzzk
    monkeypatch.setattr(chzzk, "DASHBOARD_COOKIE_SECURE", True)
    app = FastAPI()
    app.include_router(chzzk.chzzk_auth_router)
    app.dependency_overrides[chzzk.get_chzzk_auth] = lambda: SimpleNamespace(
        get_auth_url=lambda: ("https://chzzk.example/login", "state"),
    )
    cookie = TestClient(app, base_url=SITE, follow_redirects=False).get("/chzzk").headers["set-cookie"]
    assert {"HttpOnly", "Secure", "SameSite=lax"} <= set(cookie.split("; "))


def test_dashboard_oauth_allows_operator_without_registering_bot(operator, monkeypatch):
    monkeypatch.setattr(config, "CLIENT_SECRET", "test-client-secret")
    from app.features.auth.platforms import chzzk
    provider = SimpleNamespace(get_access_token=AsyncMock(return_value=True), get_user_info=AsyncMock(return_value=True),
                               channel_id="owner", channel_name="operator")
    monkeypatch.setattr(chzzk, "get_chzzk_auth", lambda db: provider)
    monkeypatch.setattr(chzzk.AuthService, "get_v2_channel_by_platform_id", AsyncMock(return_value=None))
    create_bot = AsyncMock()
    monkeypatch.setattr(chzzk.AuthService, "save_default_platform_auth", create_bot)
    app = FastAPI()
    app.include_router(chzzk.chzzk_auth_router)
    app.dependency_overrides[get_async_db] = lambda: SimpleNamespace(commit=AsyncMock())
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
    monkeypatch.setattr(chzzk.AuthService, "get_v2_channel_by_platform_id",
                        AsyncMock(return_value=SimpleNamespace(is_active=True)))
    registered = login(state)
    assert registered.headers["location"] == "/auth/dashboard"
    assert security.verify_dashboard_session_token(registered.cookies["dashboard_session"])["channel_id"] == "other"
    create_bot.assert_not_awaited()
    reconnect = AsyncMock()
    monkeypatch.setattr(chzzk.session_manager, "get_or_create_session", reconnect)
    monkeypatch.setattr(chzzk.AuthService, "get_v2_channel_by_platform_id",
                        AsyncMock(return_value=SimpleNamespace(is_active=False)))
    assert login(state).headers["location"] == "/auth/dashboard"
    create_bot.assert_awaited_once_with(provider)
    reconnect.assert_awaited_once_with("other", force_recreate=True)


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
    app.include_router(tarot_router)
    app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)))
    with TestClient(app, base_url=SITE) as client:
        client.cookies.set("dashboard_session", operator)
        yield client


def png(width=60):
    return pyvips.Image.black(width, 90, bands=3).pngsave_buffer()


def test_image_failure_preserves_card_and_reseed_keeps_changes(client):
    card = {"name": "수정본", "english": "Knight", "active": True, "version": 1}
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


def test_first_upload_and_atomic_activation(client):
    path = "/operator/tarot/activate"
    for key in ["cups-12", "major-00"]:
        url = f"/operator/tarot/images/{key}"
        assert client.put(url + "?version=1", headers=HEADERS, content=png()).json()["active"]
        body = {"name": "카드", "english": "Card", "active": False, "version": 2}
        assert client.patch(f"/operator/tarot/{key}", headers=HEADERS, json=body).status_code == 200
        assert not client.put(url + "?version=3", headers=HEADERS, content=png()).json()["active"]

    def activate(**versions):
        return client.post(path, headers=HEADERS, json={"versions": versions})

    assert activate(back=1).status_code == 422
    assert activate(**{"cups-12": 4, "major-01": 1}).status_code == 409
    assert activate(**{"cups-12": 4, "major-00": 3}).status_code == 409
    result = activate(**{"cups-12": 4, "major-00": 4})
    assert {row["id"] for row in result.json() if row["active"] and row["version"] == 5} == {"cups-12", "major-00"}
    assert not client.get("/operator").context["back"]["active"]


def test_operator_browser_batch_retry_and_edit(client, browser):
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

    with browser.new_page(viewport={"width": 390, "height": 840}) as page:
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
        page.locator("[name=name]").fill("컵 나이트 수정")
        page.locator("#active").uncheck()
        page.get_by_role("button", name="저장").click()
        expect(page.locator("#editor")).not_to_be_visible()
        page.reload()
        expect(page.locator("#imageCount")).to_have_text("2 / 78")
        expect(page.get_by_text("컵 나이트 수정", exact=True)).to_be_visible()
        expect(page.locator("#activeCount")).to_have_text("1 / 78")
        page.locator("#missing").select_option("off")
        expect(page.locator(".card")).to_have_count(77)
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.locator("#activateAll").click()
        expect(page.locator("#activeCount")).to_have_text("1 / 78")
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#activateAll").click()
        expect(page.locator("#activeCount")).to_have_text("2 / 78")
        expect(page.locator("#activateAll")).to_be_disabled()
        page.locator(".card").first.click()
        expect(page.locator("#active")).not_to_be_visible()
        page.locator("#single").set_input_files({"name": "card.png", "mimeType": "image/png", "buffer": png()})
        expect(page.locator("#activeCount")).to_have_text("2 / 78")
        page.get_by_role("button", name="저장").click()
        expect(page.locator("#activeCount")).to_have_text("3 / 78")
        page.reload()
        expect(page.locator("#activeCount")).to_have_text("3 / 78")


def publish(client, keys):
    for key in [*keys, "back"]:
        response = client.put(f"/operator/tarot/images/{key}?version=1", headers=HEADERS, content=png())
        assert response.status_code == 200
        if key == "back":
            assert not response.json()["active"]
    assert not client.get("/tarot").context["deck"]
    body = {"name": "공통 뒷면", "english": "CARD BACK", "version": 2, "active": True}
    assert client.patch("/operator/tarot/back", headers=HEADERS, json=body).status_code == 200


def test_public_table_only_serves_published_versions(client):
    publish(client, ["major-00"])
    assert client.put(IMAGE_URL + "?version=1", headers=HEADERS, content=png()).status_code == 200
    assert [row["id"] for row in client.get("/tarot").context["deck"]] == ["major-00", "cups-12"]
    inactive = {"name": "컵 나이트", "english": "Knight", "version": 2, "active": False}
    assert client.patch("/operator/tarot/cups-12", headers=HEADERS, json=inactive).status_code == 200
    art = "/tarot/art/major-00/2"
    headers = {"X-Tarot-Table": "1"}
    session = client.cookies.get("dashboard_session")
    client.cookies.clear()
    page = client.get("/tarot")
    assert page.context["deck"] == [{"id": "major-00", "name": "바보", "english": "THE FOOL", "version": 2}]
    assert client.get("/operator").status_code == 401
    assert client.get(art).status_code == 404
    assert client.get(art, headers={**headers, "Sec-Fetch-Site": "cross-site"}).status_code == 404
    assert client.get("/tarot/art/cups-12/2", headers=headers).status_code == 404
    assert client.get("/tarot/art/cups-12/3", headers=headers).status_code == 404
    assert client.get("/tarot/art/major-00/1", headers=headers).status_code == 404
    response = client.get(art, headers=headers)
    assert response.headers["content-type"] == "image/webp"
    assert "no-store" in response.headers["cache-control"]
    assert session
    client.cookies.set("dashboard_session", session)
    body = {"name": "공통 뒷면", "english": "CARD BACK", "version": 3, "active": False}
    assert client.patch("/operator/tarot/back", headers=HEADERS, json=body).status_code == 200
    assert client.get(art, headers=headers).status_code == 404
    assert not client.get("/tarot").context["deck"]


def open_table(browser, client, fetched):
    client.cookies.clear()

    def handle(route: Route):
        request = route.request
        if not request.url.startswith(SITE + "/"):
            route.abort()
            return
        if "/art/" in request.url:
            fetched.append(request.url)
        response = client.get(request.url, headers=request.headers)
        route.fulfill(status=response.status_code, body=response.content,
                      content_type=response.headers["content-type"])

    page = browser.new_page(viewport={"width": 1280, "height": 720}, reduced_motion="reduce")
    page.route("**/*", handle)
    return page


def test_browser_partial_deck_without_cover(client, browser):
    publish(client, ["major-00"])
    fetched = []
    with open_table(browser, client, fetched) as page:
        page.goto(SITE + "/tarot")
        expect(page.get_by_role("radio", name="마이너")).to_be_disabled()
        expect(page.get_by_role("button", name="3장", exact=True)).to_be_disabled()
        page.locator("#shuffle").click()
        expect(page.locator(".slot")).to_have_count(1)
        assert len(fetched) == 1 and "/back/" in fetched[0]
        page.locator(".slot").click()
        page.locator("#next").click()
        page.locator("#reveal").click()
        expect(page.locator(".draw.open")).to_contain_text("바보")


def test_browser_copies_reading_prompt(client, browser):
    publish(client, ["major-00", "major-17"])
    with open_table(browser, client, []) as page:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=SITE)
        # 첫 카드는 정방향, 두 번째 카드는 역방향으로 고정한다.
        page.add_init_script("""(() => {
            const values = [0.99, 0.9, 0.1];
            window.fixDraw = () => { Math.random = () => values.shift() ?? 0.9; };
        })()""")
        page.goto(SITE + "/tarot")
        page.locator("#amount").fill("2")
        page.evaluate("fixDraw()")
        page.locator("#shuffle").click()
        # 번호순이 아닌 고른 순서대로 적히는지 확인한다.
        page.get_by_role("button", name="2번 카드", exact=True).click()
        page.get_by_role("button", name="1번 카드", exact=True).click()
        page.locator("#next").click()
        panel = page.locator("#prompt")
        page.locator(".draw").first.click()
        expect(page.locator(".hidden-card")).to_have_count(1)
        expect(panel).to_be_hidden()
        page.locator(".draw").last.click()
        expect(panel).to_be_visible()

        page.get_by_label("보고 싶은 운세").fill(" 이번 달\n연애운 ")
        reading = ("[새 리딩]\n보고 싶은 운세: 이번 달 연애운\n뽑은 카드:\n"
                   "1. 별 (THE STAR) / 역방향\n2. 바보 (THE FOOL) / 정방향")
        status = page.locator("#copyStatus")
        page.get_by_role("button", name="카드만 복사").click()
        expect(status).to_contain_text("복사했어요")
        assert page.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n") == reading
        page.get_by_role("button", name="전체 복사").click()
        expect(status).to_contain_text("복사했어요")
        full = page.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n")
        assert full.startswith("당신은 타로 마스터입니다.") and full.endswith("\n\n" + reading)

        page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error()); }")
        page.get_by_role("button", name="카드만 복사").click()
        expect(page.get_by_label("복사할 내용")).to_have_value(reading)
        assert page.evaluate("getSelection().toString()") == reading

        page.locator("#again").click()
        page.locator("#random").click()
        page.locator("#next").click()
        expect(panel).to_be_hidden()
        page.locator("#reveal").click()
        expect(page.get_by_label("보고 싶은 운세")).to_have_value("")
        expect(page.get_by_label("복사할 내용")).to_be_hidden()


def test_browser_draw_and_reveal(client, browser):
    from app.features.operator.deck import DECK
    publish(client, DECK)
    fetched = []
    with open_table(browser, client, fetched) as page:
        with page.expect_response(SITE + "/tarot/art/major-17/2") as cover:
            page.goto(SITE + "/tarot")
        assert cover.value.ok
        with page.expect_response(SITE + "/tarot/art/cups-01/2") as minor_cover:
            page.get_by_role("radio", name="마이너").check()
        assert minor_cover.value.ok
        with page.expect_response(SITE + "/tarot/art/major-17/2"):
            page.get_by_role("radio", name="전체").check()
        assert len(fetched) == 4 and "/back/" in fetched[0]
        fetched.clear()
        expect(page.locator("#reverse")).to_be_checked()
        page.locator("#shuffle").click()
        expect(page.locator(".row")).to_have_count(3)
        numbers = page.get_by_role("switch", name="카드 번호 표시")
        first_number = page.locator(".slot span").first
        expect(numbers).not_to_be_checked()
        expect(first_number).to_have_css("opacity", "0")
        numbers.click()
        expect(first_number).to_have_css("opacity", "1")
        page.locator(".slot").first.click()
        undo = page.get_by_role("button", name="모두 취소", exact=True)
        undo.click()
        expect(page.locator(".slot[aria-pressed=true]")).to_have_count(0)
        expect(page.locator("#next")).to_be_disabled()
        page.locator("#random").click()
        page.emulate_media(reduced_motion="no-preference")
        page.locator("#reshuffle").click()
        expect(page.locator("#dock")).to_be_visible()
        expect(page.locator("#setup")).to_be_hidden()
        expect(page.locator("#picked button")).to_have_count(0)
        page.emulate_media(reduced_motion="reduce")
        expect(page.locator(".slot")).to_have_count(78)
        expect(first_number).to_have_css("opacity", "1")
        numbers.click()
        expect(first_number).to_have_css("opacity", "0")
        page.locator(".slot").first.hover()
        expect(first_number).to_have_css("opacity", "1")
        page.locator("#progress").hover()
        expect(first_number).to_have_css("opacity", "0")
        for number in (7, 24, 37):
            page.get_by_role("button", name=f"{number}번 카드", exact=True).click()
        page.locator("#progress").hover()
        expect(page.locator(".slot[aria-pressed=true] span").first).to_have_css("opacity", "1")
        expect(page.locator("#picked button")).to_have_text(["7", "24", "37"])
        card24 = page.get_by_role("button", name="24번 카드", exact=True)
        expect(page.locator(".slot").first).to_be_disabled()
        card24.click()
        expect(page.locator("#picked button")).to_have_text(["7", "37"])
        expect(card24).to_have_attribute("aria-pressed", "false")
        expect(page.locator("#next")).to_be_disabled()
        expect(page.locator(".slot").first).to_be_enabled()
        card24.click()
        expect(page.locator("#picked button")).to_have_text(["7", "37", "24"])
        expect(card24).to_have_attribute("aria-pressed", "true")
        cancel37 = page.get_by_role("button", name="37번 카드 선택 취소")
        card37 = page.get_by_role("button", name="37번 카드", exact=True)
        face37 = card37.locator("canvas")
        cancel37.hover()
        expect(cancel37).to_have_text("×")
        expect(face37).to_have_css("filter", "brightness(1.35)")
        page.locator("#progress").hover()
        expect(cancel37).to_have_text("37")
        expect(face37).to_have_css("filter", "none")
        cancel37.click()
        page.locator("#progress").hover()
        expect(page.locator("#picked button")).to_have_text(["7", "24"])
        expect(card37).to_have_attribute("aria-pressed", "false")
        expect(page.locator("#next")).to_be_disabled()
        expect(page.locator("#random")).to_be_enabled()
        undo.click()
        expect(page.locator("#picked button")).to_have_count(0)
        expect(page.locator(".slot[aria-pressed=true]")).to_have_count(0)
        expect(undo).to_be_disabled()
        expect(page.locator("#next")).to_be_disabled()
        page.locator("#random").click()
        page.locator("#next").click()
        assert not fetched
        expect(page.locator(".hidden-card")).to_have_count(3)
        page.locator(".draw").first.click()
        expect(page.locator(".hidden-card")).to_have_count(2)
        page.locator(".draw").first.click()
        expect(page.locator("#zoom")).to_be_visible()
        expect(page.locator("#following")).to_be_disabled()
        page.keyboard.press("Escape")
        page.locator("#reveal").click()
        expect(page.locator(".hidden-card")).to_have_count(0)
        assert len(set(fetched)) == len(fetched) == 3
        opened = page.locator(".draw.open")
        opened.first.click()
        expect(page.locator("#prev")).to_be_disabled()
        page.locator("#following").click()
        expect(page.locator("#caption")).to_have_text(opened.nth(1).text_content() or "")
        page.keyboard.press("ArrowLeft")
        expect(page.locator("#caption")).to_have_text(opened.first.text_content() or "")
        page.keyboard.press("Escape")
        page.locator("#reset").click()
        page.get_by_role("radio", name="메이저").check()
        page.get_by_role("button", name="1장", exact=True).click()
        expect(page.locator("#amount")).to_have_value("1")
        page.locator("#shuffle").click()
        expect(page.locator(".row")).to_have_count(1)
        expect(page.locator(".slot")).to_have_count(22)
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator(".row")).to_have_count(3)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(".slot").first.click()
        page.locator("#next").click()
        expect(page.locator(".draw")).to_have_count(1)
        page.locator(".draw").first.click()
        expect(page.locator(".hidden-card")).to_have_count(0)
        page.locator("#again").click()
        expect(page.locator("#picked button")).to_have_count(0)
        expect(page.locator(".slot")).to_have_count(22)
        expect(page.locator("#progress")).to_have_text("0 / 1")
