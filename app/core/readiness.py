"""시작 시 활성 채널 조회와 실행 중 필수 서비스 확인."""
import asyncio
import logging

from asyncpg import PostgresError
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import V2Channel
from app.platforms.constants import PLATFORM_CHZZK
from app.redis.redis_service import redis_client

logger = logging.getLogger(__name__)
router = APIRouter()


async def load_active_channels(session_factory) -> list[str]:
    """DB가 늦게 시작돼도 조회 실패를 등록 채널 0개로 처리하지 않는다."""
    statement = select(V2Channel.platform_channel_id).where(
        V2Channel.platform == PLATFORM_CHZZK, V2Channel.is_active.is_(True),
    )
    delay = 1
    while True:
        try:
            async with asyncio.timeout(5), session_factory() as db:
                return list((await db.scalars(statement)).all())
        except (OSError, SQLAlchemyError, PostgresError) as exc:
            logger.warning("활성 채널 조회 실패 (%s), %d초 후 재시도", type(exc).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)


@router.get("/health", tags=["status"], summary="DB와 Redis 연결 상태 확인")
async def health_check(request: Request):
    try:
        async with asyncio.timeout(3):
            async with request.app.state.SessionLocal() as db:
                await db.scalar(select(1))
            ready = await redis_client.execute_command("PING")
    except Exception:
        ready = False
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "healthy" if ready else "unavailable", "service": "milkywaybot"},
    )
