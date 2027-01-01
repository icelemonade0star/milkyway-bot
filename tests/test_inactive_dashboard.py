"""대시보드 로그인과 비활성 채널 안내를 실제 PostgreSQL에서 검증한다."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import httpx
from fastapi import FastAPI
from sqlalchemy import event, select, update

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.core import config, security
from app.core.database import get_async_db
from app.db.models import V2Channel, V2ChannelLiveState
from app.exception_handlers import register_exception_handlers
from app.features.auth.platforms import chzzk
from app.features.dashboard.router import dashboard_router
from app.features.dashboard.service import DashboardService
from app.features.drawing_donation.router import drawing_router
from app.features.live_state_poller import LiveStatePoller
from test_channel_settings_postgres import channel_database
from test_drawing_postgres import postgres_url  # noqa: F401

RECOVERY = "봇을 다시 활성화했습니다"


def client_for(sessions, monkeypatch) -> httpx.AsyncClient:
    monkeypatch.setattr(config, "ADMIN_TOKEN", "test-session-secret")
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(chzzk.chzzk_auth_router)
    app.include_router(dashboard_router)
    app.include_router(drawing_router)

    async def database():
        async with sessions() as db:
            yield db
    app.dependency_overrides[get_async_db] = database
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test")


def test_policy_and_one_time_recovery_notice(monkeypatch):
    provider = NS(channel_id="channel", channel_name="test",
                  get_access_token=AsyncMock(return_value=True), get_user_info=AsyncMock(return_value=True))
    channel = NS(is_active=True, channel_name="test", platform_channel_id="channel")
    monkeypatch.setattr(config, "OPERATOR_CHANNEL_IDS", frozenset())
    monkeypatch.setattr(chzzk, "get_chzzk_auth", lambda db: provider)
    monkeypatch.setattr(chzzk.AuthService, "get_v2_channel_by_platform_id", AsyncMock(return_value=channel))
    async def save_auth(self, provider):
        channel.is_active = True
        return provider

    monkeypatch.setattr(chzzk.AuthService, "save_default_platform_auth", save_auth)
    monkeypatch.setattr(chzzk.session_manager, "get_or_create_session", AsyncMock())
    monkeypatch.setattr(DashboardService, "get_dashboard_data", AsyncMock(return_value={"channel": channel, "stats": {}}))

    async def run():
        async with client_for(MagicMock(), monkeypatch) as client:
            async def login(state):
                client.cookies.set("oauth_state", state)
                return await client.get("/callback", params={"code": "test", "state": state}, follow_redirects=True)

            assert "30일" in (await login("registration")).text
            state = security.create_oauth_state_token(security.OAUTH_STATE_PURPOSE_DASHBOARD)
            normal = await login(state)
            assert "30일" in normal.text and RECOVERY not in normal.text
            channel.is_active = False
            assert RECOVERY in (await login(state)).text
            refreshed = await client.get("/auth/dashboard")
            assert "30일" in refreshed.text and RECOVERY not in refreshed.text
            monkeypatch.setattr(config, "OPERATOR_CHANNEL_IDS", frozenset({"channel"}))
            assert "30일" not in (await client.get("/auth/dashboard")).text

    asyncio.run(run())


async def age_channel(sessions, **values):
    old = datetime.now(timezone.utc) - timedelta(days=60)
    async with sessions() as db:
        await db.execute(update(V2Channel).values(created_at=old, updated_at=old, **values))
        await db.commit()


async def is_active(sessions) -> bool:
    async with sessions() as db:
        return (await db.execute(select(V2Channel.is_active))).scalar_one()


def test_dashboard_login_restarts_idle_grace_period(postgres_url, monkeypatch):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            await age_channel(sessions)
            provider = NS(channel_id="channel", channel_name="test",
                          get_access_token=AsyncMock(return_value=True), get_user_info=AsyncMock(return_value=True))
            monkeypatch.setattr(chzzk, "get_chzzk_auth", lambda db: provider)
            reconnect = AsyncMock()
            monkeypatch.setattr(chzzk.session_manager, "get_or_create_session", reconnect)
            now = datetime.now(timezone.utc)
            async with sessions() as db:
                channel_id = (await db.execute(select(V2Channel.id))).scalar_one()
                db.add(V2ChannelLiveState(channel_id=channel_id, status="CLOSE", last_checked_at=now))
                await db.commit()

            async with client_for(sessions, monkeypatch) as client:
                state = security.create_oauth_state_token(security.OAUTH_STATE_PURPOSE_DASHBOARD)
                client.cookies.set("oauth_state", state)
                response = await client.get("/callback", params={"code": "code", "state": state})
            assert response.headers["location"] == "/auth/dashboard"
            reconnect.assert_not_awaited()

            await LiveStatePoller(sessions)._deactivate_idle_channels(now)
            assert await is_active(sessions)
            # 로그인 이후 다시 30일이 지나면 기존 정책대로 비활성화한다.
            await age_channel(sessions)
            await LiveStatePoller(sessions)._deactivate_idle_channels(now)
            assert not await is_active(sessions)
    asyncio.run(run())


def test_dashboard_reads_channel_once_without_credentials(postgres_url, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "YOUTUBE_API_KEY", "test-only")

    async def run():
        async with channel_database(postgres_url) as sessions, client_for(sessions, monkeypatch) as client:
            client.cookies.set("dashboard_session", security.create_dashboard_session_token("missing"))
            assert (await client.get("/auth/dashboard")).status_code == 403
            client.cookies.set("dashboard_session", security.create_dashboard_session_token("channel"))
            statements = []

            @event.listens_for(sessions.kw["bind"].sync_engine, "before_cursor_execute")
            def record_query(conn, cursor, statement, parameters, context, executemany):
                statements.append(statement)

            page = await client.get("/auth/dashboard")
            assert page.status_code == 200 and "test · channel" in page.text
            assert sum("v2_channels" in sql for sql in statements) == 1
            assert not any("v2_platform_credentials" in sql for sql in statements)

    asyncio.run(run())


def test_inactive_channel_is_guided_to_log_in_again(postgres_url, monkeypatch):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions, client_for(sessions, monkeypatch) as client:
            client.cookies.set("dashboard_session", security.create_dashboard_session_token("channel"))
            html = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
            assert RECOVERY not in (await client.get("/auth/dashboard", headers=html)).text
            assert (await client.get("/auth/dashboard/drawing", headers=html)).status_code == 200

            await age_channel(sessions, is_active=False)
            page = await client.get("/auth/dashboard", headers=html)
            assert page.status_code == 200 and RECOVERY not in page.text and 'role="alert"' not in page.text
            assert 'href="/auth/dashboard/login"' in page.text
            for path in ["overlay", "drawing", "drawing/playback"]:
                response = await client.get(f"/auth/dashboard/{path}", headers=html)
                assert (response.status_code, response.headers["location"]) == (303, "/auth/dashboard")

            # 이미 열어 둔 화면의 저장·조회 요청은 이동 대신 안내 문구를 받는다.
            for response in [
                await client.post("/auth/dashboard/greetings", json={"keyword": "안녕", "response": "응답"}),
                await client.get("/auth/dashboard/drawing/queue"),
            ]:
                assert response.status_code == 403 and "다시 로그인" in response.json()["error"]
    asyncio.run(run())
