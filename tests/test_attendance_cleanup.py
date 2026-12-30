import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db import models
from app.features import attendance_cleanup
from app.features.attendance_cleanup import AttendanceCleanup


def test_cleanup_deletes_only_expired_attendance(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        if os.environ.get("CI"):
            pytest.fail("CI에 테스트용 PostgreSQL이 필요합니다.")
        pytest.skip("TEST_POSTGRES_URL 미지정")
    monkeypatch.setattr(attendance_cleanup, "BATCH_SIZE", 2)
    asyncio.run(check_cleanup(url))


async def check_cleanup(url: str):
    schema = "attendance_cleanup_test_" + uuid4().hex
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    tables = [models.Base.metadata.tables[name] for name in ("v2_channels", "v2_viewer_attendance")]
    attendance = models.V2ViewerAttendance
    now = datetime.now(timezone.utc)

    async def remaining():
        async with sessions() as db:
            return set((await db.execute(select(attendance.platform_user_id))).scalars())

    try:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
            await conn.run_sync(lambda sync: models.Base.metadata.create_all(sync, tables=tables))
        try:
            async with sessions() as db:
                channel = models.V2Channel(platform="chzzk", platform_channel_id="channel", channel_name="channel")
                db.add(channel)
                await db.flush()
                ages = {f"old{i}": timedelta(days=366) for i in range(5)}
                ages |= {"recent": timedelta(days=364), "returning": timedelta(days=400)}
                for viewer, age in ages.items():
                    # 오래 전에 처음 출석했더라도 마지막 출석을 기준으로 판단한다.
                    db.add(attendance(channel_id=channel.id, platform_user_id=viewer,
                                      last_attendance_at=now - age, created_at=now - timedelta(days=500)))
                await db.commit()

            cleanup = AttendanceCleanup(sessions)
            async with sessions() as db:
                row = (await db.execute(
                    select(attendance).where(attendance.platform_user_id == "returning").with_for_update()
                )).scalar_one()
                # 1년 만에 돌아와 출석을 저장하는 중에 정리가 실행되어도 기록을 지우지 않는다.
                assert await asyncio.wait_for(cleanup.cleanup_once(), 10) == 5
                row.last_attendance_at = now
                await db.commit()
            assert await remaining() == {"recent", "returning"}
            assert await cleanup.cleanup_once() == 0
        finally:
            async with engine.begin() as conn:
                await conn.execute(DropSchema(schema, cascade=True))
    finally:
        await engine.dispose()
