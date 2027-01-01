"""대시보드 메뉴 전환과 저장 요청을 실제 템플릿과 스크립트로 검증한다."""

import os
from datetime import datetime
from types import SimpleNamespace as NS

import pytest
from fastapi.templating import Jinja2Templates
from playwright.sync_api import expect

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.core.config import STATIC_DIR, TEMPLATE_DIR

URL = "http://test/auth/dashboard"
DISCORD_ID = "1" * 18
VIEWS = ["home", "chat", "notifications"]


def render() -> str:
    responses = {"checked": "출석", "already_checked": "중복", "not_streaming": ""}
    dashboard = {
        "channel": NS(channel_name="테스트", platform_channel_id="channel"), "config": None,
        "notification": NS(is_active=True, destination_channel_id=DISCORD_ID),
        "commands": [NS(command="규칙", response="서로 존중해주세요", cooldown_seconds=5, is_active=True)],
        "attendance_command": NS(command="출석", cooldown_seconds=5, is_active=True), "attendance_responses": responses,
        "greetings": [NS(keyword="안녕", response="반가워요", created_at=datetime(2026, 1, 1))],
        "attendance_rank": [NS(user_name="시청자", platform_user_id="u", streak_count=3, attendance_count=10,
                               last_attendance_at=datetime(2026, 1, 1))],
        "stats": NS(attendance_users=1, attendance_total=10),
    }
    youtube = NS(youtube_channel_id="UC" + "0" * 22, youtube_channel_name="밀키 유튜브", is_active=True,
                 discord_channel_id=DISCORD_ID, mention="@everyone", message="새 영상! [제목]")
    return Jinja2Templates(directory=str(TEMPLATE_DIR)).env.get_template("dashboard.html").render(
        dashboard=dashboard, restored=False, is_operator=True, youtube_enabled=True, youtube_notifications=[youtube],
        limits={"max_chat_response_chars": 100, "max_youtube_notifications": 2},
    )


def open_dashboard(browser, width: int, fragment: str = ""):
    page = browser.new_page(viewport={"width": width, "height": 800})
    saved = []

    def respond(route):
        path = route.request.url.removeprefix("http://test")
        if path.startswith("/static/"):
            route.fulfill(path=STATIC_DIR / path.removeprefix("/static/"))
        elif route.request.method != "GET":
            saved.append((route.request.method, path.rsplit("/", 1)[1], route.request.post_data_json))
            route.fulfill(json={"status": "success"})
        else:
            route.fulfill(body=render(), content_type="text/html; charset=utf-8")
    page.route("**/*", respond)
    page.goto(URL + fragment)
    return page, saved


def visible_views(page) -> list[str]:
    return page.eval_on_selector_all(".view", "views => views.filter(v => v.checkVisibility()).map(v => v.id)")


@pytest.mark.parametrize("width", [375, 1280])
def test_menu_shows_one_view_without_overflow_and_keeps_it_after_saving(browser, width):
    page, saved = open_dashboard(browser, width, "#unknown")
    assert visible_views(page) == ["home"]
    for view in VIEWS:
        page.locator(f".menu a[href='#{view}']").click()
        assert visible_views(page) == [view]
        expect(page.locator(".menu [aria-current]")).to_have_attribute("href", f"#{view}")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        clipped = page.eval_on_selector_all(
            f"#{view} :is(input:not([type=checkbox], [type=hidden]), textarea, button)",
            "items => items.filter(i => i.getBoundingClientRect().width < 40).length")
        assert clipped == 0

    # 홈의 카드는 채팅 관리 안의 해당 항목으로 바로 이동한다.
    page.goto(URL + "#home")
    page.locator(".tile[href='#greetings']").click()
    assert visible_views(page) == ["chat"]
    expect(page.locator(".menu [aria-current]")).to_have_attribute("href", "#chat")
    expect(page.locator("#greetings")).to_be_in_viewport()
    page.locator(".menu a[href='#notifications']").click()

    # 추가하면 화면을 새로고침하지만 보고 있던 메뉴는 유지된다.
    form = page.locator("#notifications form")
    form.locator("[name=youtube_channel]").fill("@milky")
    with page.expect_navigation():
        form.locator("button").click()
    assert visible_views(page) == ["notifications"]
    page.locator("#notifications [data-action=save]").click()
    page.wait_for_function("document.querySelector('[data-status=youtube-notifications]').textContent === '저장되었습니다.'")
    target = {"discord_channel_id": DISCORD_ID, "mention": "@everyone"}
    assert saved == [
        ("POST", "youtube-notifications", {"youtube_channel": "@milky", **target, "message": ""}),
        ("PUT", "youtube-notifications",
         {"key": "UC" + "0" * 22, **target, "message": "새 영상! [제목]", "is_active": True}),
    ]
    page.close()
