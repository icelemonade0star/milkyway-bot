from datetime import datetime, timezone

import discord
import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import config
from app.db.models import V2Channel, V2YouTubeNotification
from app.features.discord_bot.cogs.discord_service import DiscordService
from app.features.youtube_notifications.client import YouTubeApiError, YouTubeClient, parse_channel_reference

# 동시에 등록해도 전체 상한을 넘지 않도록 등록 저장을 한 줄로 세우는 잠금 번호.
REGISTRATION_LOCK = 7_318_501


class YouTubeNotificationError(Exception):
    """사용자에게 그대로 보여줄 수 있는 설정 오류."""

    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status = status


async def _confirm_discord_channel(discord_channel_id: str, name: str) -> None:
    if not await DiscordService().send_message(
        discord_channel_id,
        f"🔔 [MilkywayBot] '{name}' 유튜브 새 영상 알림이 이 채널로 설정되었습니다.",
        allowed_mentions=discord.AllowedMentions.none(),
    ):
        raise YouTubeNotificationError(
            "디스코드 채널에 확인 메시지를 보낼 수 없습니다. 봇이 초대되었는지, 채널 ID가 맞는지 확인해주세요."
        )


class YouTubeNotificationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _channel(self, platform: str, platform_channel_id: str) -> V2Channel:
        channel = await self.db.scalar(select(V2Channel).where(
            V2Channel.platform == platform, V2Channel.platform_channel_id == platform_channel_id,
        ))
        if not channel:
            raise YouTubeNotificationError("채널 정보를 찾을 수 없습니다.", 403)
        return channel

    async def list(self, platform: str, platform_channel_id: str):
        return (await self.db.scalars(
            select(V2YouTubeNotification)
            .join(V2Channel, V2YouTubeNotification.channel_id == V2Channel.id)
            .where(V2Channel.platform == platform, V2Channel.platform_channel_id == platform_channel_id)
            .order_by(V2YouTubeNotification.id)
        )).all()

    async def _check_streamer_limit(self, channel: V2Channel) -> None:
        count = await self.db.scalar(select(func.count()).where(V2YouTubeNotification.channel_id == channel.id)) or 0
        if count >= config.MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL:
            raise YouTubeNotificationError(
                f"유튜브 알림은 최대 {config.MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL}개까지 등록할 수 있습니다."
            )

    async def _check_registration(self, channel: V2Channel, youtube_channel_id: str) -> None:
        await self._check_streamer_limit(channel)
        owners = (await self.db.scalars(
            select(V2YouTubeNotification.channel_id).where(V2YouTubeNotification.youtube_channel_id == youtube_channel_id)
        )).all()
        if channel.id in owners:
            raise YouTubeNotificationError("이미 등록된 유튜브 채널입니다.")
        # 다른 스트리머가 이미 등록한 채널은 조회 횟수가 늘지 않으므로 상한에 도달해도 받는다.
        if owners:
            return
        total = await self.db.scalar(select(func.count(V2YouTubeNotification.youtube_channel_id.distinct()))) or 0
        if total >= config.MAX_YOUTUBE_CHANNELS_TOTAL:
            raise YouTubeNotificationError("현재 유튜브 알림 등록이 모두 찼습니다. 봇 운영자에게 문의해주세요.")

    async def create(
        self, platform: str, platform_channel_id: str, youtube_channel: str, discord_channel_id: str,
        mention: str | None, message: str | None = None,
    ) -> None:
        reference = parse_channel_reference(youtube_channel)
        if not reference:
            raise YouTubeNotificationError("유튜브 채널 주소(youtube.com/@핸들), @핸들 또는 UC로 시작하는 채널 ID를 입력해주세요.")
        channel = await self._channel(platform, platform_channel_id)
        await self._check_streamer_limit(channel)
        # 외부 응답을 기다리는 동안 DB 연결을 점유하지 않는다.
        await self.db.commit()

        try:
            async with YouTubeClient() as client:
                found = await client.find_channel(reference)
        except (YouTubeApiError, httpx.HTTPError) as exc:
            raise YouTubeNotificationError("유튜브 채널을 조회하지 못했습니다. 잠시 후 다시 시도해주세요.", 502) from exc
        if not found:
            raise YouTubeNotificationError("유튜브 채널을 찾을 수 없습니다.")
        await self._check_registration(channel, found.id)
        await self.db.commit()
        await _confirm_discord_channel(discord_channel_id, found.name)

        await self.db.execute(select(func.pg_advisory_xact_lock(REGISTRATION_LOCK)))
        await self._check_registration(channel, found.id)
        self.db.add(V2YouTubeNotification(
            channel_id=channel.id,
            youtube_channel_id=found.id,
            youtube_channel_name=found.name,
            uploads_playlist_id=found.uploads_playlist_id,
            discord_channel_id=discord_channel_id,
            mention=mention,
            message=message,
            notify_after=datetime.now(timezone.utc),
        ))
        await self.db.commit()

    async def update(
        self, platform: str, platform_channel_id: str, youtube_channel_id: str,
        discord_channel_id: str, mention: str | None, message: str | None, is_active: bool,
    ) -> None:
        channel = await self._channel(platform, platform_channel_id)
        notification = await self.db.scalar(select(V2YouTubeNotification).where(
            V2YouTubeNotification.channel_id == channel.id,
            V2YouTubeNotification.youtube_channel_id == youtube_channel_id,
        ))
        if not notification:
            raise YouTubeNotificationError("유튜브 알림을 찾을 수 없습니다.", 404)
        await self.db.commit()
        if notification.discord_channel_id != discord_channel_id:
            await _confirm_discord_channel(discord_channel_id, notification.youtube_channel_name)
        if is_active and not notification.is_active:
            notification.notify_after = datetime.now(timezone.utc)
        notification.discord_channel_id = discord_channel_id
        notification.mention = mention
        notification.message = message
        notification.is_active = is_active
        await self.db.commit()

    async def delete(self, platform: str, platform_channel_id: str, youtube_channel_id: str) -> None:
        channel = await self._channel(platform, platform_channel_id)
        deleted = await self.db.scalar(delete(V2YouTubeNotification).where(
            V2YouTubeNotification.channel_id == channel.id,
            V2YouTubeNotification.youtube_channel_id == youtube_channel_id,
        ).returning(V2YouTubeNotification.id))
        await self.db.commit()
        if deleted is None:
            raise YouTubeNotificationError("유튜브 알림을 찾을 수 없습니다.", 404)
