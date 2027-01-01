import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import models
from app.features.chat.service import ChatService
from app.redis.redis_service import RedisConfigService


def parse_attendance_response(response: str | None) -> dict[str, str]:
    parsed = {
        "checked": "",
        "already_checked": "",
        "not_streaming": "",
    }
    if not response:
        return parsed

    try:
        payload = json.loads(response)
    except (TypeError, json.JSONDecodeError):
        parsed["checked"] = response
        return parsed

    if not isinstance(payload, dict):
        return parsed

    for key in parsed:
        value = payload.get(key)
        if isinstance(value, str):
            parsed[key] = value
    return parsed


class DashboardService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.chat_service = ChatService(db)
        self.redis_service = RedisConfigService()

    async def get_dashboard_data(self, channel: models.V2Channel):
        config = await self.db.get(models.V2ChannelConfig, channel.id)
        attendance_model = models.V2ViewerAttendance

        attendance_stats = (await self.db.execute(
            select(
                func.count(attendance_model.id),
                func.coalesce(func.sum(attendance_model.attendance_count), 0),
            )
            .where(attendance_model.channel_id == channel.id)
        )).one()
        attendance_users, attendance_total = attendance_stats

        notification = (await self.db.execute(
            select(models.V2LiveNotification).where(
                models.V2LiveNotification.channel_id == channel.id,
                models.V2LiveNotification.destination_platform == "discord",
            ).limit(1)
        )).scalar_one_or_none()

        # 비활성 명령어도 대시보드에서는 다시 켤 수 있어야 한다.
        command_model = models.V2ChannelChatCommand
        rows = await self.db.scalars(select(command_model).where(command_model.channel_id == channel.id))
        all_commands = sorted(rows, key=lambda command: command.command)
        commands = [command for command in all_commands if command.type != "attendance"]
        attendance_commands = [command for command in all_commands if command.type == "attendance"]
        attendance_command = attendance_commands[0] if attendance_commands else None

        greeting_model = models.V2ChannelGreeting
        greeting_rows = await self.db.scalars(select(greeting_model).where(
            greeting_model.channel_id == channel.id, greeting_model.is_active.is_(True),
        ))
        greetings = sorted(greeting_rows, key=lambda greeting: greeting.keyword)

        attendance_rank = (await self.db.execute(
            select(attendance_model)
            .where(attendance_model.channel_id == channel.id)
            .order_by(attendance_model.attendance_count.desc(), attendance_model.streak_count.desc())
            .limit(10)
        )).scalars().all()

        return {
            "channel": channel,
            "config": config,
            "notification": notification,
            "commands": commands,
            "attendance_command": attendance_command,
            "attendance_responses": parse_attendance_response(attendance_command.response if attendance_command else None),
            "greetings": greetings,
            "attendance_rank": attendance_rank,
            "stats": {
                "attendance_users": attendance_users,
                "attendance_total": attendance_total,
            },
        }

    async def save_command(self, platform: str, channel_id: str, command: str, response: str, cooldown_seconds: int, is_active: bool = True, command_type: str = "text") -> tuple[bool, str | None]:
        status, _ = await self.chat_service.add_chat_command(
            channel_id,
            command,
            response,
            platform,
            cooldown_seconds,
            is_active,
            command_type,
        )
        if status in ("created", "updated"):
            return True, None
        return False, status

    async def delete_command(self, platform: str, channel_id: str, command: str) -> bool:
        return await self.chat_service.delete_chat_command(channel_id, command.strip(), platform)

    async def save_greeting(self, platform: str, channel_id: str, keyword: str, response: str) -> tuple[bool, str | None]:
        status, actual_keyword = await self.chat_service.add_greeting(
            channel_id,
            keyword.strip(),
            response.strip(),
            platform,
        )
        if status in ("created", "updated") and actual_keyword:
            await self.redis_service.refresh_greetings_cache(channel_id, platform)
            return True, None
        return False, status

    async def delete_greeting(self, platform: str, channel_id: str, keyword: str) -> bool:
        if not await self.chat_service.delete_greeting(channel_id, keyword, platform):
            return False

        await self.redis_service.refresh_greetings_cache(channel_id, platform)
        return True
