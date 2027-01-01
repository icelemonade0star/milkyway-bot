"""마지막 출석 방송이 1년 넘게 지난 시청자의 출석 기록을 삭제한다."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from app.db.models import V2ViewerAttendance

logger = logging.getLogger("AttendanceCleanup")

RETENTION = timedelta(days=365)
INTERVAL_SECONDS = 24 * 60 * 60
BATCH_SIZE = 500


class AttendanceCleanup:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def cleanup_once(self) -> int:
        cutoff = datetime.now(timezone.utc) - RETENTION
        # 지금 출석 처리 중인 행은 건너뛴다. 출석이 저장되면 더 이상 삭제 대상이 아니다.
        expired = (
            select(V2ViewerAttendance.id).where(V2ViewerAttendance.last_attendance_at < cutoff)
            .limit(BATCH_SIZE).with_for_update(skip_locked=True)
        )
        deleted = 0
        while True:
            # 오래 잠그지 않도록 나누어 삭제한다.
            async with self.session_factory() as db:
                ids = (await db.execute(expired)).scalars().all()
                if ids:
                    await db.execute(delete(V2ViewerAttendance).where(V2ViewerAttendance.id.in_(ids)))
                await db.commit()
            deleted += len(ids)
            if len(ids) < BATCH_SIZE:
                return deleted

    async def run(self):
        while True:
            try:
                deleted = await self.cleanup_once()
                if deleted:
                    logger.info("보관 기간이 지난 출석 기록 삭제 완료: %d개", deleted)
            except Exception as exc:
                logger.warning("출석 기록 정리 실패, 다음 주기에 재시도: %s", type(exc).__name__)
            await asyncio.sleep(INTERVAL_SECONDS)
