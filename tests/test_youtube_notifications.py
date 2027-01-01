"""유튜브 알림의 등록 제한, 영상 선별과 중복 방지를 실제 PostgreSQL에서 검증한다."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.core import config, security
from app.db.models import V2Channel, V2YouTubeNotification
from app.features.discord_bot.cogs.discord_service import DiscordService
from app.features.youtube_notifications import service as service_module
from app.features.youtube_notifications.client import YouTubeApiError, YouTubeClient, parse_channel_reference
from app.features.youtube_notifications.poller import YouTubeNotificationPoller, seconds_until_next_check
from app.features.youtube_notifications.service import YouTubeNotificationError, YouTubeNotificationService
from test_channel_settings_postgres import channel_database
from test_drawing_postgres import postgres_url  # noqa: F401
from test_inactive_dashboard import client_for

NOW = datetime.now(timezone.utc)
DISCORD_ID = "1" * 18


def youtube_id(name: str) -> str:
    return "UC" + name.ljust(22, "0")


class FakeYouTube:
    """실제 API 응답 형식으로 답하는 가짜 서버."""

    def __init__(self):
        self.videos: dict[str, dict] = {}
        self.requests: list[str] = []
        self.quota_exceeded = False
        self.titles: dict[str, str] = {}
        self.removed: set[str] = set()

    def add(self, video_id: str, published: datetime, broadcast: str = "none", started: datetime | None = None):
        self.videos[video_id] = {
            "id": video_id,
            "contentDetails": {"duration": "PT1H2M3S"},
            "snippet": {"title": video_id, "publishedAt": published.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "liveBroadcastContent": broadcast, "thumbnails": {}},
            **({"liveStreamingDetails": {"actualStartTime": started.strftime("%Y-%m-%dT%H:%M:%SZ")}} if started else {}),
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        resource = request.url.path.rsplit("/", 1)[1]
        self.requests.append(resource)
        if self.quota_exceeded:
            return httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
        if resource == "channels":
            wanted = request.url.params.get("id") or youtube_id(request.url.params["forHandle"][1:])
            items = [{"id": found, "contentDetails": {"relatedPlaylists": {"uploads": "UU" + found[2:]}},
                      "snippet": {"title": self.titles.get(found, "@everyone 채널"), "thumbnails": {"high": {"url": "https://example.com/me.jpg"}}}}
                     for found in wanted.split(",") if found not in self.removed]
        elif resource == "playlistItems":
            items = [{"contentDetails": {"videoId": video_id}} for video_id in self.videos]
        else:
            items = [self.videos[video_id] for video_id in request.url.params["id"].split(",")]
        return httpx.Response(200, json={"items": items})

    def client(self) -> YouTubeClient:
        return YouTubeClient(httpx.MockTransport(self.handle))


@pytest.fixture
def youtube(monkeypatch):
    fake = FakeYouTube()
    monkeypatch.setattr(service_module, "YouTubeClient", fake.client)
    return fake


@pytest.fixture
def discord_send(monkeypatch):
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(DiscordService, "send_message", send)
    return send


async def register(sessions, name: str = "a", owner: str = "channel", mention: str | None = None,
                   message: str | None = None):
    async with sessions() as db:
        await YouTubeNotificationService(db).create("chzzk", owner, youtube_id(name), DISCORD_ID, mention, message)


async def set_notify_after(sessions, value: datetime):
    async with sessions() as db:
        await db.execute(update(V2YouTubeNotification).values(notify_after=value))
        await db.commit()


def sent_titles(send: AsyncMock) -> list[str]:
    return [call.args[2].title for call in send.await_args_list if len(call.args) > 2]


@pytest.mark.parametrize(("value", "expected"), [
    ("@milky", {"forHandle": "@milky"}),
    ("youtube.com/@%EB%B0%80%ED%82%A4/videos", {"forHandle": "@밀키"}),
    (f"https://www.youtube.com/channel/{youtube_id('a')}", {"id": youtube_id("a")}),
    ("https://youtube.com.example.com/@milky", None),
    ("https://www.youtube.com/watch?v=abc", None),
    ("milky", None),
])
def test_channel_reference(value, expected):
    assert parse_channel_reference(value) == expected


def test_checks_run_two_minutes_after_the_hour_and_half_hour():
    start = datetime(2026, 1, 1, 9, 10, tzinfo=timezone.utc)
    assert seconds_until_next_check(start) == 22 * 60
    assert seconds_until_next_check(start.replace(minute=1, second=30)) == 30
    # 확인을 마친 직후에는 같은 시각을 다시 확인하지 않는다.
    assert seconds_until_next_check(start.replace(minute=32)) == 30 * 60


def test_only_new_watchable_videos_are_sent_once(postgres_url, youtube, discord_send):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            await register(sessions, mention="<@&987654321098765432>", message="새 영상! [채널명] - [제목]")
            await set_notify_after(sessions, NOW - timedelta(days=3))
            youtube.add("too-old", NOW - timedelta(days=2))
            youtube.add("before-registration", NOW - timedelta(days=4))
            youtube.add("second", NOW - timedelta(minutes=5))
            youtube.add("first", NOW - timedelta(minutes=10))
            youtube.add("premiere", NOW - timedelta(days=5), "upcoming")
            poller = YouTubeNotificationPoller(sessions, client_factory=youtube.client)

            assert await poller.poll_once() == 2
            assert sent_titles(discord_send) == ["first", "second"]
            message, allowed = discord_send.await_args.args[1], discord_send.await_args.kwargs["allowed_mentions"]
            assert message == "<@&987654321098765432> 새 영상! @\u200beveryone 채널 - second"
            embed = discord_send.await_args.args[2]
            assert embed.author.icon_url == "https://example.com/me.jpg"
            uploaded = int((NOW - timedelta(minutes=5)).timestamp())
            assert embed.description == f"<t:{uploaded}:f> · 1:02:03"
            assert allowed.everyone is False and [role.id for role in allowed.roles] == [987654321098765432]

            # 등록 전에 예약한 최초 공개도 시작하면 알리고, 끝난 뒤에는 다시 알리지 않는다.
            youtube.add("premiere", NOW - timedelta(days=5), "live", NOW - timedelta(minutes=1))
            assert await poller.poll_once() == 1
            started = int((NOW - timedelta(minutes=1)).timestamp())
            assert discord_send.await_args.args[2].description == f"🔴 라이브 · <t:{started}:f>"
            youtube.add("premiere", NOW - timedelta(days=5), "none", NOW - timedelta(minutes=1))
            assert await poller.poll_once() == 0
            assert sent_titles(discord_send) == ["first", "second", "premiere"]
    asyncio.run(run())


def test_failed_send_is_retried_and_reenabling_skips_missed_videos(postgres_url, youtube, discord_send):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            await register(sessions)
            await set_notify_after(sessions, NOW - timedelta(hours=1))
            youtube.add("retry", NOW - timedelta(minutes=10))
            poller = YouTubeNotificationPoller(sessions, client_factory=youtube.client)
            discord_send.return_value = False
            assert await poller.poll_once() == 0
            discord_send.return_value = True
            assert await poller.poll_once() == 1
            assert await poller.poll_once() == 0

            async def toggle(active):
                async with sessions() as db:
                    await YouTubeNotificationService(db).update(
                        "chzzk", "channel", youtube_id("a"), DISCORD_ID, None, None, active)
            await toggle(False)
            youtube.add("while-off", NOW - timedelta(minutes=1))
            assert await poller.poll_once() == 0
            await toggle(True)
            assert await poller.poll_once() == 0
    asyncio.run(run())


def test_shared_channel_is_fetched_once_and_idle_streamers_are_excluded(postgres_url, youtube, discord_send):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            async with sessions() as db:
                db.add_all(V2Channel(id=uuid4(), platform="chzzk", platform_channel_id=name, channel_name=name)
                           for name in ["other", "idle"])
                await db.commit()
            for owner in ["channel", "other", "idle"]:
                await register(sessions, owner=owner)
            async with sessions() as db:
                await db.execute(update(V2Channel).where(V2Channel.platform_channel_id == "idle").values(is_active=False))
                await db.commit()
            await set_notify_after(sessions, NOW - timedelta(hours=1))
            youtube.add("video", NOW - timedelta(minutes=1))
            youtube.requests.clear()
            poller = YouTubeNotificationPoller(sessions, client_factory=youtube.client)
            youtube.quota_exceeded = True
            assert await poller.poll_once() == 0
            youtube.quota_exceeded = False
            youtube.requests.clear()
            assert await poller.poll_once() == 2
            assert youtube.requests == ["playlistItems", "videos", "channels"]
    asyncio.run(run())


def test_channel_names_are_refreshed_daily_even_when_disabled(postgres_url, youtube, discord_send):  # noqa: F811
    async def run():
        async with channel_database(postgres_url) as sessions:
            await register(sessions, "a")
            await register(sessions, "b")
            async with sessions() as db:
                await db.execute(update(V2YouTubeNotification).values(is_active=False))
                await db.execute(update(V2Channel).values(is_active=False))
                await db.commit()

            async def names():
                async with sessions() as db:
                    return list(await db.scalars(
                        select(V2YouTubeNotification.youtube_channel_name).order_by(V2YouTubeNotification.id)))

            poller = YouTubeNotificationPoller(sessions, client_factory=youtube.client)
            youtube.titles = {youtube_id("a"): "새 이름", youtube_id("b"): "다른 채널"}
            youtube.quota_exceeded = True
            with pytest.raises(YouTubeApiError):
                await poller.refresh_channel_names(NOW)
            assert await names() == ["@everyone 채널"] * 2
            # 실패한 갱신은 하루를 기다리지 않고 다시 시도한다.
            youtube.quota_exceeded = False
            await poller.refresh_channel_names(NOW + timedelta(minutes=30))
            assert await names() == ["새 이름", "다른 채널"]

            youtube.removed.add(youtube_id("b"))
            youtube.requests.clear()
            await poller.refresh_channel_names(NOW + timedelta(hours=23))
            assert youtube.requests == []
            await poller.refresh_channel_names(NOW + timedelta(hours=25))
            assert youtube.requests == ["channels"]
            assert await names() == ["새 이름", youtube_id("b")]
    asyncio.run(run())


def test_registration_limits(postgres_url, youtube, discord_send, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL", 2)
    monkeypatch.setattr(config, "MAX_YOUTUBE_CHANNELS_TOTAL", 2)

    async def run():
        async with channel_database(postgres_url) as sessions:
            async with sessions() as db:
                db.add_all(V2Channel(id=uuid4(), platform="chzzk", platform_channel_id=name, channel_name=name)
                           for name in ["other", "third"])
                await db.commit()
            await register(sessions, "a")
            with pytest.raises(YouTubeNotificationError, match="이미 등록된"):
                await register(sessions, "a")
            # 마지막 한 자리를 동시에 요청해도 하나만 등록된다.
            results = await asyncio.gather(
                register(sessions, "b"), register(sessions, "c", "other"), return_exceptions=True)
            assert sorted(type(result).__name__ for result in results) == ["NoneType", "YouTubeNotificationError"]
            # 전체 상한에 도달해도 이미 조회 중인 채널은 다른 스트리머가 등록할 수 있다.
            await register(sessions, "a", "third")
            with pytest.raises(YouTubeNotificationError, match="모두 찼습니다"):
                await register(sessions, "d", "third")
            monkeypatch.setattr(config, "MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL", 1)
            with pytest.raises(YouTubeNotificationError, match="최대 1개"):
                await register(sessions, "b", "third")
    asyncio.run(run())


def test_dashboard_api_requires_login_key_and_reachable_discord_channel(
    postgres_url, youtube, discord_send, monkeypatch,  # noqa: F811
):
    url = "/auth/dashboard/youtube-notifications"
    payload = {"youtube_channel": "@milky", "discord_channel_id": DISCORD_ID, "mention": "@here", "message": "보러 와요"}

    async def run():
        async with channel_database(postgres_url) as sessions:
            async with sessions() as db:
                db.add(V2Channel(id=uuid4(), platform="chzzk", platform_channel_id="other", channel_name="other"))
                await db.commit()

            async def saved():
                async with sessions() as db:
                    return [(row.mention, row.message, row.is_active)
                            for row in await db.scalars(select(V2YouTubeNotification))]

            async with client_for(sessions, monkeypatch) as client:
                def login(channel_id):
                    client.cookies.set(security.DASHBOARD_SESSION_COOKIE,
                                       security.create_dashboard_session_token(channel_id, channel_id))
                monkeypatch.setattr(config, "YOUTUBE_API_KEY", "test-key")
                assert (await client.post(url, json=payload)).status_code == 401
                login("channel")
                monkeypatch.setattr(config, "YOUTUBE_API_KEY", None)
                assert (await client.post(url, json=payload)).status_code == 503
                monkeypatch.setattr(config, "YOUTUBE_API_KEY", "test-key")
                assert (await client.post(url, json={**payload, "mention": "<@1>"})).status_code == 422
                too_long = await client.post(url, json={**payload, "message": "가" * 201})
                assert too_long.status_code == 422
                discord_send.return_value = False
                assert (await client.post(url, json=payload)).status_code == 400
                assert await saved() == []
                discord_send.return_value = True
                assert (await client.post(url, json=payload)).status_code == 200
                assert await saved() == [("@here", "보러 와요", True)]

                key = youtube_id("milky")
                change = {"key": key, "discord_channel_id": DISCORD_ID, "mention": "", "message": " ", "is_active": False}
                login("other")
                assert (await client.put(url, json=change)).status_code == 404
                assert (await client.request("DELETE", url, json={"key": key})).status_code == 404
                assert await saved() == [("@here", "보러 와요", True)]
                login("channel")
                assert (await client.put(url, json=change)).status_code == 200
                assert await saved() == [(None, None, False)]
                assert (await client.request("DELETE", url, json={"key": key})).status_code == 200
                assert await saved() == []
    asyncio.run(run())
