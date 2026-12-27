from fastapi import Depends

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, func
from fastapi import HTTPException
import asyncio
import json
import logging
import httpx
from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import models
from app.core.config import MAX_CHAT_RESPONSE_CHARS, MAX_COMMAND_NAME_CHARS, MAX_COMMANDS_PER_CHANNEL, MAX_GREETINGS_PER_CHANNEL
from app.core.database import get_async_db
from app.platforms.registry import get_live_provider
from app.features.chat.handling.helpers import SYSTEM_COMMANDS
from datetime import datetime, timedelta, timezone

logger = logging.getLogger("ChatService")

class LiveStatusUnavailableError(Exception):
    """방송 상태를 확인하지 못했으며 방송 종료로 판단할 수 없습니다."""


class ChatService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _get_v2_channel(self, platform_channel_id: str, platform: str):
        stmt = select(models.V2Channel).where(
            models.V2Channel.platform == platform,
            models.V2Channel.platform_channel_id == platform_channel_id,
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    def is_response_within_chat_limit(response: str) -> bool:
        parts = [part.strip() for part in response.split('|') if part.strip()]
        targets = parts or [response.strip()]
        return all(len(part) <= MAX_CHAT_RESPONSE_CHARS for part in targets)

    @staticmethod
    def is_attendance_response_within_chat_limit(response: str) -> bool:
        try:
            payload = json.loads(response)
        except (TypeError, json.JSONDecodeError):
            return False

        if not isinstance(payload, dict):
            return False

        required_keys = ("checked", "already_checked")
        if any(not isinstance(payload.get(key), str) or not payload[key].strip() for key in required_keys):
            return False

        optional_keys = {"not_streaming"}
        if any(key not in {*required_keys, *optional_keys} for key in payload):
            return False

        # not_streaming is optional, but when present it must be a valid chat response.
        for value in payload.values():
            if not isinstance(value, str):
                return False
            if value.strip() and len(value.strip()) > MAX_CHAT_RESPONSE_CHARS:
                return False
        return True

    def is_command_response_within_chat_limit(self, response: str, command_type: str | None = None) -> bool:
        if command_type == "attendance":
            return self.is_attendance_response_within_chat_limit(response)
        return self.is_response_within_chat_limit(response)

    async def update_channel_config(self, channel_id: str, command_prefix: str, language: str, is_active: bool, platform: str):
        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return None

            config = await self.db.get(models.V2ChannelConfig, v2_channel.id)
            if not config:
                config = models.V2ChannelConfig(channel_id=v2_channel.id)
                self.db.add(config)
            config.command_prefix = command_prefix
            config.language = language
            config.is_active = is_active
            await self.db.commit()
            return config
        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            raise HTTPException(status_code=500, detail="DB update failed.")


    async def get_channel_config(self, channel_id: str, platform: str):
        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return None
            return await self.db.get(models.V2ChannelConfig, v2_channel.id)
        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            raise HTTPException(status_code=500, detail="DB lookup failed.")
        

    async def get_global_commands(self, command: str):
        """
        특정 글로벌 명령어를 DB에서 조회하는 메서드
        """
        try:
            # ORM Select
            # 1. 정확히 일치하는 명령어 조회
            stmt = select(models.V2GlobalChatCommand).where(models.V2GlobalChatCommand.command == command)
            result = await self.db.execute(stmt)
            exact = result.scalar_one_or_none()
            if exact:
                return exact

            # 2. '|' 구분자가 포함된 명령어 조회 (별칭 지원) — LIKE로 DB에서 선필터링
            stmt = select(models.V2GlobalChatCommand).where(
                or_(
                    models.V2GlobalChatCommand.command.like(f'{command}|%'),
                    models.V2GlobalChatCommand.command.like(f'%|{command}'),
                    models.V2GlobalChatCommand.command.like(f'%|{command}|%'),
                )
            )
            result = await self.db.execute(stmt)
            for cmd_obj in result.scalars().all():
                if command in cmd_obj.command.split('|'):
                    return cmd_obj
            
            return None

        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            raise HTTPException(status_code=500, detail="DB 조회 중 오류가 발생했습니다.")

    async def get_global_command(self, command: str):
        return await self.get_global_commands(command)
        
    async def get_all_global_commands(self):
        """
        활성화된 모든 글로벌 명령어를 조회합니다.
        """
        try:
            # display_order가 0인 명령어는 목록 조회에서 제외
            stmt = select(models.V2GlobalChatCommand).where(
                models.V2GlobalChatCommand.is_active == True,
                models.V2GlobalChatCommand.display_order != 0
            ).order_by(models.V2GlobalChatCommand.display_order.asc())
            result = await self.db.execute(stmt)
            return result.scalars().all()
        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            return []
            
    async def get_channel_commands(self, channel_id: str, platform: str, *, include_inactive: bool = False):
        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return []

            stmt = select(models.V2ChannelChatCommand).where(
                models.V2ChannelChatCommand.channel_id == v2_channel.id,
            )
            if not include_inactive:
                stmt = stmt.where(models.V2ChannelChatCommand.is_active == True)
            result = await self.db.execute(stmt)
            return result.scalars().all()
        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            return []
            

    async def get_chat_command(self, channel_id: str, command: str, platform: str):
        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return None

            model = models.V2ChannelChatCommand
            channel_key = v2_channel.id

            stmt = select(model).where(
                model.channel_id == channel_key,
                model.command == command,
            )
            result = await self.db.execute(stmt)
            exact = result.scalar_one_or_none()
            if exact:
                return exact

            stmt = select(model).where(
                model.channel_id == channel_key,
                or_(
                    model.command.like(f'{command}|%'),
                    model.command.like(f'%|{command}'),
                    model.command.like(f'%|{command}|%'),
                )
            )
            result = await self.db.execute(stmt)
            for cmd_obj in result.scalars().all():
                if command in cmd_obj.command.split('|'):
                    return cmd_obj
            return None
        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            return None


    async def add_chat_command(self, channel_id: str, command: str, response: str, platform: str, cooldown_seconds: int | None = None, is_active: bool | None = None, command_type: str | None = None):
        try:
            aliases = [part.strip() for part in command.strip().split('|')]
            if any(not part or any(char.isspace() for char in part) for part in aliases):
                return "empty", None
            command = '|'.join(dict.fromkeys(aliases))
            alias_set = set(aliases)
            response = response.strip()
            if not command or not response:
                return "empty", None
            if len(command) > MAX_COMMAND_NAME_CHARS:
                return "command_too_long", None
            if not self.is_command_response_within_chat_limit(response, command_type):
                return "response_too_long", None
            if command_type is not None and command_type not in {"text", "attendance"}:
                return "invalid_type", None

            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return None, None

            # 채널별 등록을 직렬화하여 동시 요청의 별칭 중복도 막습니다.
            await self.db.execute(select(models.V2Channel).where(
                models.V2Channel.id == v2_channel.id,
            ).with_for_update())

            for alias in aliases:
                if alias in SYSTEM_COMMANDS or await self.get_global_commands(alias):
                    return "reserved", None

            # 비활성 명령어도 별칭을 유지해 조회 및 재활성화 시 충돌을 방지합니다.
            rows = (await self.db.execute(select(models.V2ChannelChatCommand).where(
                models.V2ChannelChatCommand.channel_id == v2_channel.id,
            ))).scalars().all()
            overlapping = [row for row in rows if alias_set & {
                part.strip() for part in row.command.split('|')
            }]
            existing = overlapping[0] if len(overlapping) == 1 else None
            if overlapping and (
                existing is None or (
                    alias_set != {part.strip() for part in existing.command.split('|')}
                    and len(alias_set) != 1
                )
            ):
                return "reserved", None
            if existing:
                update_status = await self.update_chat_command(channel_id, existing.command, response, platform, cooldown_seconds, is_active, command_type)
                if update_status == "updated":
                    return "updated", existing.command
                return update_status, None

            model = models.V2ChannelChatCommand
            channel_key = v2_channel.id

            if command_type == "attendance":
                attendance_stmt = select(model).where(
                    model.channel_id == channel_key,
                    model.type == "attendance",
                ).limit(1)
                attendance_cmd = (await self.db.execute(attendance_stmt)).scalar_one_or_none()
                if attendance_cmd:
                    return "attendance_limit_exceeded", None

            count_stmt = select(func.count()).select_from(model).where(model.channel_id == channel_key)
            count = (await self.db.execute(count_stmt)).scalar_one()
            if count >= MAX_COMMANDS_PER_CHANNEL:
                return "limit_exceeded", None

            new_cmd = model(
                channel_id=channel_key,
                command=command,
                response=response,
                type="text" if command_type is None else command_type,
                cooldown_seconds=5 if cooldown_seconds is None else cooldown_seconds,
                is_active=True if is_active is None else is_active,
            )
            self.db.add(new_cmd)
            await self.db.commit()
            return "created", command
        except Exception as e:
            await self.db.rollback()
            logger.error("채팅 명령어 추가 실패: %s", e)
            return "db_error", None


    async def update_chat_command(self, channel_id: str, command: str, response: str, platform: str, cooldown_seconds: int | None = None, is_active: bool | None = None, command_type: str | None = None):
        try:
            command = command.strip()
            response = response.strip()
            if not command or not response:
                return "empty"

            if not self.is_command_response_within_chat_limit(response, command_type):
                return "response_too_long"
            if command_type is not None and command_type not in {"text", "attendance"}:
                return "invalid_type"

            cmd_obj = await self.get_chat_command(channel_id, command, platform)
            if not cmd_obj:
                return "not_found"

            if command_type == "attendance":
                model = models.V2ChannelChatCommand
                attendance_stmt = select(model).where(
                    model.channel_id == cmd_obj.channel_id,
                    model.type == "attendance",
                    model.id != cmd_obj.id,
                ).limit(1)
                if (await self.db.execute(attendance_stmt)).scalar_one_or_none():
                    return "attendance_limit_exceeded"
            
            cmd_obj.response = response
            if command_type is not None:
                cmd_obj.type = command_type
            if cooldown_seconds is not None:
                cmd_obj.cooldown_seconds = cooldown_seconds
            if is_active is not None:
                cmd_obj.is_active = is_active
            await self.db.commit()
            return "updated"
        except Exception as e:
            await self.db.rollback()
            logger.error("채팅 명령어 수정 실패: %s", e)
            return "db_error"

    async def delete_chat_command(self, channel_id: str, command: str, platform: str):
        try:
            cmd_obj = await self.get_chat_command(channel_id, command, platform)
            if not cmd_obj:
                return False

            await self.db.delete(cmd_obj)
            await self.db.commit()
            return True
        except Exception as e:
            await self.db.rollback()
            logger.error("DB 작업 실패: %s", e)
            return False

    # --- 인사말(Greeting) 관련 메서드 ---

    async def get_channel_greetings(self, channel_id: str, platform: str):
        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return []

            stmt = select(models.V2ChannelGreeting).where(
                models.V2ChannelGreeting.channel_id == v2_channel.id,
                models.V2ChannelGreeting.is_active == True,
            )
            result = await self.db.execute(stmt)
            return result.scalars().all()
        except Exception as e:
            logger.error("인사말 목록 조회 실패: %s", e)
            return []


    async def get_greeting(self, channel_id: str, keyword: str, platform: str):
        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return None

            model = models.V2ChannelGreeting
            channel_key = v2_channel.id

            stmt = select(model).where(
                model.channel_id == channel_key,
                model.keyword == keyword,
            )
            result = await self.db.execute(stmt)
            exact = result.scalar_one_or_none()
            if exact:
                return exact

            stmt = select(model).where(
                model.channel_id == channel_key,
                or_(
                    model.keyword.like(f'{keyword}|%'),
                    model.keyword.like(f'%|{keyword}'),
                    model.keyword.like(f'%|{keyword}|%'),
                )
            )
            result = await self.db.execute(stmt)
            for greet_obj in result.scalars().all():
                if keyword in [k.strip() for k in greet_obj.keyword.split('|')]:
                    return greet_obj
            return None
        except Exception as e:
            logger.error("인사말 조회 실패: %s", e)
            return None


    async def add_greeting(self, channel_id: str, keyword: str, response: str, platform: str):
        try:
            aliases = [part.strip() for part in keyword.split('|')]
            response = response.strip()
            if any(not part for part in aliases) or not response:
                return "empty", None
            keyword = '|'.join(dict.fromkeys(aliases))
            if not self.is_response_within_chat_limit(response):
                return "response_too_long", None

            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                return None, None

            # 채널별 등록을 직렬화하여 동시 요청의 별칭 중복도 막습니다.
            await self.db.execute(select(models.V2Channel).where(
                models.V2Channel.id == v2_channel.id,
            ).with_for_update())

            model = models.V2ChannelGreeting
            channel_key = v2_channel.id

            # 인사말은 대소문자를 구분하지 않고 반응하므로 별칭도 같은 기준으로 비교합니다.
            alias_set = {part.casefold() for part in aliases}
            rows = (await self.db.execute(select(model).where(model.channel_id == channel_key))).scalars().all()
            overlapping = []
            existing = None
            for row in rows:
                row_aliases = {part.strip().casefold() for part in row.keyword.split('|')}
                if alias_set & row_aliases:
                    overlapping.append(row)
                # 과거에 겹치게 등록된 인사말도 자기 키워드로는 계속 수정할 수 있어야 합니다.
                if row.keyword == keyword or (existing is None and alias_set == row_aliases):
                    existing = row
            if existing is None and len(alias_set) == 1 and len(overlapping) == 1:
                existing = overlapping[0]
            if existing:
                existing.response = response
                await self.db.commit()
                return "updated", existing.keyword
            if overlapping:
                return "reserved", None

            count_stmt = select(func.count()).select_from(model).where(model.channel_id == channel_key)
            count = (await self.db.execute(count_stmt)).scalar_one()
            if count >= MAX_GREETINGS_PER_CHANNEL:
                return "limit_exceeded", None

            new_greeting = model(channel_id=channel_key, keyword=keyword, response=response)
            self.db.add(new_greeting)
            await self.db.commit()
            return "created", keyword
        except Exception as e:
            await self.db.rollback()
            logger.error("인사말 추가 실패: %s", e)
            return None, None


    async def delete_greeting(self, channel_id: str, keyword: str, platform: str):
        try:
            target = await self.get_greeting(channel_id, keyword, platform)

            if not target:
                return False

            await self.db.delete(target)
            await self.db.commit()
            return True
        except Exception as e:
            await self.db.rollback()
            logger.error("인사말 삭제 실패: %s", e)
            return False

    # --- 출석 체크 관련 메서드 ---

    async def process_attendance(self, channel_id: str, user_id: str, user_name: str, platform: str):
        for attempt in range(3):
            try:
                return await self._process_attendance_once(
                    channel_id, user_id, user_name, platform, force_refresh=attempt > 0,
                )
            except (LiveStatusUnavailableError, httpx.TransportError, DBAPIError, RedisError) as e:
                await self.db.rollback()
                if attempt == 2:
                    logger.error("출석 체크 재시도 소진 [%s/%s]: %s", channel_id, user_id, e)
                    return None
                logger.warning("출석 체크 재시도 [%s/%s]: 시도=%s, 오류=%s", channel_id, user_id, attempt + 1, e)
                if not isinstance(e, IntegrityError):
                    await asyncio.sleep(0.5 * (attempt + 1))
            except Exception as e:
                await self.db.rollback()
                logger.error("출석 체크 실패 [%s/%s]: %s", channel_id, user_id, e)
                return None

    async def _process_attendance_once(self, channel_id, user_id, user_name, platform, *, force_refresh=False):
        latest_session = await self.sync_stream_session(
            channel_id, platform, raise_errors=True, force_refresh=force_refresh,
        )
        if not latest_session:
            return {"status": "not_streaming"}

        current_opened_at = latest_session.opened_at
        v2_channel = await self._get_v2_channel(channel_id, platform)

        if not v2_channel:
            return None

        previous_session = (await self.db.execute(
            select(models.V2StreamSession).where(
                models.V2StreamSession.channel_id == v2_channel.id,
                models.V2StreamSession.opened_at < current_opened_at,
            ).order_by(models.V2StreamSession.opened_at.desc()).limit(1)
        )).scalar_one_or_none()

        attendance = (await self.db.execute(
            select(models.V2ViewerAttendance).where(
                models.V2ViewerAttendance.channel_id == v2_channel.id,
                models.V2ViewerAttendance.platform_user_id == user_id,
            ).with_for_update()
        )).scalar_one_or_none()

        if not attendance:
            attendance = models.V2ViewerAttendance(
                channel_id=v2_channel.id,
                platform_user_id=user_id,
                user_name=user_name,
                attendance_count=1,
                streak_count=1,
                last_attendance_at=current_opened_at,
            )
            self.db.add(attendance)
            await self.db.commit()
            return {"status": "checked", "streak": 1, "total": 1, "is_new": True}

        if attendance.last_attendance_at == current_opened_at:
            return {
                "status": "already_checked",
                "streak": attendance.streak_count,
                "total": attendance.attendance_count,
                "is_new": False,
            }

        if previous_session and attendance.last_attendance_at == previous_session.opened_at:
            attendance.streak_count += 1
        else:
            attendance.streak_count = 1

        attendance.attendance_count += 1
        attendance.last_attendance_at = current_opened_at
        attendance.user_name = user_name
        await self.db.commit()
        return {
            "status": "checked",
            "streak": attendance.streak_count,
            "total": attendance.attendance_count,
            "is_new": False,
        }

    async def _mark_stream_closed(self, channel_id: str, platform: str, raw_status: dict | None = None):
        now = datetime.now(timezone.utc)

        v2_channel = await self._get_v2_channel(channel_id, platform)
        if not v2_channel:
            return

        latest_v2 = (await self.db.execute(
            select(models.V2StreamSession)
            .where(
                models.V2StreamSession.channel_id == v2_channel.id,
                models.V2StreamSession.closed_at.is_(None),
            )
            .order_by(models.V2StreamSession.opened_at.desc())
            .limit(1)
        )).scalar_one_or_none()
        if latest_v2:
            latest_v2.closed_at = now

        live_state = await self.db.get(models.V2ChannelLiveState, v2_channel.id)
        if not live_state:
            live_state = models.V2ChannelLiveState(channel_id=v2_channel.id)
            self.db.add(live_state)
        live_state.status = "CLOSE"
        live_state.current_stream_session_id = None
        live_state.last_checked_at = now
        live_state.raw_status = raw_status

        try:
            from app.features.chat_overlay.overlay_manager import overlay_manager
            await overlay_manager.stop_raw_client(channel_id)
        except Exception as e:
            logger.warning("오버레이 raw WS 종료 실패: %s", e)

    @staticmethod
    def _parse_live_datetime(value: str | datetime | None) -> datetime | None:
        if not value:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            try:
                kst_tz = timezone(timedelta(hours=9))
                return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=kst_tz)
            except ValueError:
                return None

    @classmethod
    def _normalize_live_payload(cls, payload: dict | None) -> dict | None:
        if not isinstance(payload, dict):
            return None

        raw_value = payload.get("raw")
        raw = raw_value if isinstance(raw_value, dict) else payload
        opened_at = cls._parse_live_datetime(payload.get("opened_at") or raw.get("openDate"))
        closed_at = cls._parse_live_datetime(payload.get("closed_at") or raw.get("closeDate"))
        normalized_status = payload.get("status")
        raw_status = raw.get("status")
        return {
            "status": normalized_status or raw_status or "UNKNOWN",
            "opened_at": opened_at,
            "closed_at": closed_at,
            "title": payload.get("title") or raw.get("liveTitle"),
            "category": payload.get("category") or raw.get("liveCategoryValue") or raw.get("liveCategory"),
            "thumbnail_url": payload.get("thumbnail_url") or raw.get("liveImageUrl"),
            "raw": raw,
        }

    @staticmethod
    def _live_payload_from_status(live_status) -> dict:
        return {
            "status": live_status.status,
            "opened_at": live_status.opened_at,
            "closed_at": live_status.closed_at,
            "title": live_status.title,
            "category": live_status.category,
            "thumbnail_url": live_status.thumbnail_url,
            "raw": live_status.raw or {},
        }


    @staticmethod
    def _validate_live_payload(payload: dict | None) -> dict:
        if not payload or payload["status"] not in {"OPEN", "CLOSE"}:
            raise LiveStatusUnavailableError("방송 상태 조회 실패")
        if payload["status"] == "OPEN" and not payload["opened_at"]:
            raise LiveStatusUnavailableError("방송 시작 시각 누락")
        return payload

    async def sync_stream_session(
        self,
        channel_id: str,
        platform: str,
        live_status_content: dict | None = None,
        notify_discord: bool = True,
        *,
        raise_errors: bool = False,
        force_refresh: bool = False,
    ):
        """Sync the current live stream session through the platform live provider."""
        from app.redis.redis_service import RedisChannelKey, RedisConfigService, redis_client

        try:
            v2_channel = await self._get_v2_channel(channel_id, platform)
            if not v2_channel:
                if raise_errors:
                    raise LiveStatusUnavailableError("채널 정보를 찾을 수 없습니다")
                return None

            redis_channel = RedisChannelKey(platform, channel_id, str(v2_channel.id))
            cache_key = RedisConfigService.get_live_status_key(redis_channel)
            cached_status = None if live_status_content or force_refresh else await redis_client.get(cache_key)
            payload = None
            should_cache = False
            if live_status_content:
                payload = self._normalize_live_payload(live_status_content)
                should_cache = True
            elif cached_status and cached_status != "CLOSE":
                try:
                    payload = self._normalize_live_payload(json.loads(cached_status))
                except (ValueError, TypeError):
                    payload = None

            if not live_status_content and (
                not payload or payload["status"] not in {"OPEN", "CLOSE"}
                or (payload["status"] == "OPEN" and not payload["opened_at"])
            ):
                provider = get_live_provider(platform)
                live_status = await provider.get_live_status(channel_id)
                payload = self._live_payload_from_status(live_status) if live_status else None
                should_cache = True

            payload = self._validate_live_payload(payload)
            if payload["status"] == "CLOSE":
                await redis_client.set(cache_key, "CLOSE", ex=60)
                await self._mark_stream_closed(channel_id, platform, payload["raw"])
                await self.db.commit()
                return None

            if should_cache:
                await redis_client.set(
                    cache_key,
                    json.dumps(RedisConfigService.serialize_live_payload(
                        status=payload["status"],
                        platform=platform,
                        platform_channel_id=channel_id,
                        opened_at=payload["opened_at"],
                        closed_at=payload["closed_at"],
                        title=payload["title"],
                        category=payload["category"],
                        thumbnail_url=payload["thumbnail_url"],
                        raw=payload["raw"],
                    )),
                    ex=300,
                )
            content = payload["raw"]
            current_opened_at = payload["opened_at"]
            stream_title = payload["title"]
            stream_category = payload["category"]
            thumbnail_url = payload["thumbnail_url"]

            live_state = await self.db.get(models.V2ChannelLiveState, v2_channel.id)
            previous_status = live_state.status if live_state else None
            previous_session_id = live_state.current_stream_session_id if live_state else None

            v2_session = (await self.db.execute(
                select(models.V2StreamSession).where(
                    models.V2StreamSession.channel_id == v2_channel.id,
                    models.V2StreamSession.opened_at == current_opened_at,
                )
            )).scalar_one_or_none()
            if not v2_session:
                v2_session = models.V2StreamSession(
                    channel_id=v2_channel.id,
                    opened_at=current_opened_at,
                    stream_title=stream_title,
                    category=stream_category,
                    thumbnail_url=thumbnail_url,
                    raw_live_response=content,
                )
                self.db.add(v2_session)
                await self.db.flush()

            if not live_state:
                live_state = models.V2ChannelLiveState(channel_id=v2_channel.id)
                self.db.add(live_state)
            live_state.status = "OPEN"
            live_state.current_stream_session_id = v2_session.id
            live_state.last_checked_at = datetime.now(timezone.utc)
            live_state.raw_status = content

            await self.db.commit()

            try:
                from app.features.chat_overlay.overlay_manager import overlay_manager
                await overlay_manager.ensure_raw_client_if_connected(channel_id)
            except Exception as e:
                logger.warning("오버레이 raw WS 재시작 실패: %s", e)

            if notify_discord and (
                previous_status != "OPEN" or previous_session_id != v2_session.id
            ):
                try:
                    from app.features.discord_bot.cogs.chzzk_notifications import trigger_live_notification_check

                    await trigger_live_notification_check(platform, channel_id)
                except Exception as e:
                    logger.warning("스트림 동기화 중 방송 알림 트리거 실패: %s", e)

            return v2_session
        except Exception as e:
            if raise_errors:
                raise
            await self.db.rollback()
            logger.error("스트림 세션 동기화 실패: %s", e)
            return None

async def get_chat_service(db: AsyncSession = Depends(get_async_db)):
    return ChatService(db)

   
