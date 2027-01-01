import asyncio
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import discord
import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import V2Channel, V2YouTubeNotification, V2YouTubeNotificationDelivery
from app.features.discord_bot.cogs.discord_service import DiscordService
from app.features.discord_bot.main import bot
from app.features.youtube_notifications.client import YouTubeApiError, YouTubeChannel, YouTubeClient, YouTubeVideo

logger = logging.getLogger("YouTubeNotificationPoller")

CHECK_INTERVAL = timedelta(minutes=30)
# 정각과 30분에 공개되는 영상이 많아, API에 반영될 시간을 두고 확인한다.
CHECK_DELAY = timedelta(minutes=2)
# 봇이 오래 멈췄거나 쉬던 채널이 다시 켜져도 지난 영상을 한꺼번에 알리지 않는다.
MAX_VIDEO_AGE = timedelta(hours=24)
# 전송 중에 프로세스가 끝난 기록은 이 시간이 지나면 다시 시도한다.
STALE_PENDING = timedelta(minutes=5)
UNFINISHED = ("pending", "failed")
# YouTube API 정책(III.E.4)은 저장한 채널 정보를 30일 안에 갱신하거나 지우도록 정한다.
NAME_REFRESH_INTERVAL = timedelta(days=1)


def seconds_until_next_check(now: datetime) -> float:
    """다음 확인 시각(매시 2분 또는 32분)까지 남은 시간."""
    interval = CHECK_INTERVAL.total_seconds()
    return interval - (now - CHECK_DELAY).timestamp() % interval


DEFAULT_MESSAGE = "[채널명] 유튜브에 새 영상이 올라왔습니다!"
DEFAULT_LIVE_MESSAGE = "[채널명] 유튜브 라이브 또는 최초 공개가 시작되었습니다!"


def _without_mentions(text: str) -> str:
    return text.replace("@", "@\u200b")


def build_message(notification: V2YouTubeNotification, video: YouTubeVideo, channel: YouTubeChannel | None):
    """알림 문구와 임베드, 실제로 호출할 멘션 범위를 만든다."""
    name = channel.name if channel else notification.youtube_channel_name
    image_url = channel.image_url if channel else None
    live = video.broadcast == "live"

    # 유튜브에서 온 제목과 이름의 멘션 문구는 스트리머의 @everyone 설정으로도 호출하지 않는다.
    text = notification.message or (DEFAULT_LIVE_MESSAGE if live else DEFAULT_MESSAGE)
    values = {"[채널명]": _without_mentions(name), "[제목]": _without_mentions(video.title)}
    text = re.sub(r"\[채널명\]|\[제목\]", lambda match: values[match[0]], text)
    mention = notification.mention
    everyone = mention in {"@everyone", "@here"}
    roles = [discord.Object(int(mention[3:-1]))] if mention and not everyone else False

    # 디스코드가 보는 사람의 언어와 시간대에 맞춰 날짜와 시각을 표시한다.
    details = [discord.utils.format_dt(video.available_at, "f")]
    if live:
        details.insert(0, "🔴 라이브")
    elif video.duration:
        details.append(video.duration)
    embed = discord.Embed(
        title=video.title[:256], url=f"https://www.youtube.com/watch?v={video.id}", color=0xFF0000,
        description=" · ".join(details),
    )
    embed.set_author(
        name=name[:256], url=f"https://www.youtube.com/channel/{notification.youtube_channel_id}", icon_url=image_url,
    )
    embed.set_image(url=video.thumbnail_url)
    embed.set_footer(text="YouTube 알림 · Milkyway Bot")
    return f"{mention or ''} {text}".strip(), embed, discord.AllowedMentions(everyone=everyone, roles=roles, users=False)


class YouTubeNotificationPoller:
    def __init__(self, session_factory, *, client_factory: Callable[[], YouTubeClient] = YouTubeClient):
        self.session_factory = session_factory
        self.client_factory = client_factory
        self.discord = DiscordService()
        self._names_refreshed_at: datetime | None = None

    async def run(self):
        logger.info("유튜브 알림 확인 시작: 매시 2분과 32분")
        while True:
            await asyncio.sleep(seconds_until_next_check(datetime.now(timezone.utc)))
            while not bot.is_ready():
                await asyncio.sleep(5)
            try:
                await self.poll_once()
            except Exception as exc:
                logger.warning("유튜브 알림 확인 실패, 다음 주기에 재시도: %s", exc)
            try:
                await self.refresh_channel_names(datetime.now(timezone.utc))
            except Exception as exc:
                logger.warning("유튜브 채널명 갱신 실패, 다음 주기에 재시도: %s", exc or type(exc).__name__)

    async def refresh_channel_names(self, now: datetime) -> None:
        """꺼둔 알림과 쉬는 스트리머의 설정까지 하루 한 번 최신 채널명으로 바꾼다."""
        if self._names_refreshed_at and now - self._names_refreshed_at < NAME_REFRESH_INTERVAL:
            return
        notification = V2YouTubeNotification
        async with self.session_factory() as db:
            channel_ids = (await db.scalars(select(notification.youtube_channel_id.distinct()))).all()
        if channel_ids:
            async with self.client_factory() as client:
                channels = await client.channels(list(channel_ids))
            async with self.session_factory() as db:
                for channel_id in channel_ids:
                    # 사라진 채널의 이름은 갱신할 수 없으므로 지우고 채널 ID로 표시한다.
                    name = channels[channel_id].name if channel_id in channels else channel_id
                    await db.execute(update(notification).where(
                        notification.youtube_channel_id == channel_id, notification.youtube_channel_name != name,
                    ).values(youtube_channel_name=name))
                await db.commit()
        self._names_refreshed_at = now

    async def poll_once(self) -> int:
        async with self.session_factory() as db:
            notifications = (await db.scalars(
                select(V2YouTubeNotification)
                .join(V2Channel, V2YouTubeNotification.channel_id == V2Channel.id)
                .where(V2YouTubeNotification.is_active.is_(True), V2Channel.is_active.is_(True))
                .order_by(V2YouTubeNotification.id)
            )).all()
        if not notifications:
            return 0

        async with self.client_factory() as client:
            recent: dict[str, list[str]] = {}
            # 여러 스트리머가 같은 유튜브 채널을 등록해도 한 번만 조회한다.
            for playlist_id in dict.fromkeys(item.uploads_playlist_id for item in notifications):
                try:
                    recent[playlist_id] = await client.recent_video_ids(playlist_id)
                except (YouTubeApiError, httpx.HTTPError) as exc:
                    if isinstance(exc, YouTubeApiError) and exc.quota_exceeded:
                        logger.warning("YouTube API 할당량 초과, 이번 확인을 중단합니다.")
                        return 0
                    logger.warning("유튜브 업로드 목록 조회 실패: playlist=%s, %s", playlist_id, exc or type(exc).__name__)

            finished = await self._finished([item.id for item in notifications])
            waiting = {
                item.id: [video_id for video_id in recent.get(item.uploads_playlist_id, [])
                          if (item.id, video_id) not in finished]
                for item in notifications
            }
            videos = await client.videos(list(dict.fromkeys(
                video_id for video_ids in waiting.values() for video_id in video_ids
            )))
            channels = await self._channel_profiles(client, notifications, waiting, videos)

        sent = 0
        for notification in notifications:
            found = [videos[video_id] for video_id in waiting[notification.id] if video_id in videos]
            try:
                sent += await self._notify(notification, found, channels.get(notification.youtube_channel_id))
            except Exception as exc:
                # 확인 도중 삭제된 설정 등 한 건의 실패가 다른 알림을 막지 않게 한다.
                logger.warning("유튜브 알림 처리 실패: id=%s, %s", notification.id, type(exc).__name__)
        return sent

    async def _channel_profiles(self, client: YouTubeClient, notifications, waiting, videos) -> dict[str, YouTubeChannel]:
        """새 영상이 있는 채널만 최신 이름과 프로필 이미지를 읽는다. 실패해도 알림은 보낸다."""
        channel_ids = list(dict.fromkeys(
            item.youtube_channel_id for item in notifications
            if any(video_id in videos and videos[video_id].broadcast != "upcoming" for video_id in waiting[item.id])
        ))
        try:
            return await client.channels(channel_ids)
        except (YouTubeApiError, httpx.HTTPError) as exc:
            logger.warning("유튜브 채널 프로필 조회 실패: %s", exc or type(exc).__name__)
            return {}

    async def _finished(self, notification_ids: list[int]) -> set[tuple[int, str]]:
        delivery = V2YouTubeNotificationDelivery
        async with self.session_factory() as db:
            rows = await db.execute(select(delivery.notification_id, delivery.video_id).where(
                delivery.notification_id.in_(notification_ids), delivery.status.not_in(UNFINISHED),
            ))
            return {(notification_id, video_id) for notification_id, video_id in rows}

    async def _notify(
        self, notification: V2YouTubeNotification, videos: list[YouTubeVideo], channel: YouTubeChannel | None,
    ) -> int:
        now = datetime.now(timezone.utc)
        sent = 0
        for video in sorted(videos, key=lambda item: item.available_at):
            # 예약된 라이브와 최초 공개는 볼 수 있게 된 뒤 알린다.
            if video.broadcast == "upcoming":
                continue
            if video.available_at <= notification.notify_after or now - video.available_at > MAX_VIDEO_AGE:
                await self._record(notification.id, video.id, "skipped")
                continue
            if not await self._claim(notification.id, video.id):
                continue
            message, embed, allowed_mentions = build_message(notification, video, channel)
            success = await self.discord.send_message(
                notification.discord_channel_id, message, embed, allowed_mentions=allowed_mentions,
            )
            await self._record(notification.id, video.id, "success" if success else "failed")
            sent += success
        return sent

    async def _claim(self, notification_id: int, video_id: str) -> bool:
        """보내기 전에 기록을 남겨 재시작이나 중복 실행 때 같은 영상을 두 번 알리지 않는다."""
        now = datetime.now(timezone.utc)
        delivery = V2YouTubeNotificationDelivery
        statement = insert(delivery).values(
            notification_id=notification_id, video_id=video_id, status="pending", updated_at=now,
        ).on_conflict_do_update(
            index_elements=[delivery.notification_id, delivery.video_id],
            set_={"status": "pending", "updated_at": now},
            where=(delivery.status == "failed") | (
                (delivery.status == "pending") & (delivery.updated_at < now - STALE_PENDING)
            ),
        ).returning(delivery.video_id)
        async with self.session_factory() as db:
            claimed = await db.scalar(statement)
            await db.commit()
        return claimed is not None

    async def _record(self, notification_id: int, video_id: str, status: str) -> None:
        values = {"status": status, "updated_at": datetime.now(timezone.utc)}
        delivery = V2YouTubeNotificationDelivery
        async with self.session_factory() as db:
            await db.execute(insert(delivery).values(
                notification_id=notification_id, video_id=video_id, **values,
            ).on_conflict_do_update(index_elements=[delivery.notification_id, delivery.video_id], set_=values))
            await db.commit()
