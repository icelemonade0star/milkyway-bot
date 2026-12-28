import asyncio
import sys
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI

from app import lifespan as lifespan_module
from app.core import standby

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="운영 컨테이너의 파일 잠금 동작")


class Connected(Exception):
    pass


def test_new_api_connects_chat_only_after_old_api_releases(monkeypatch, tmp_path):
    monkeypatch.setattr(standby, "LOCK_PATH", tmp_path / "logs" / ".api.lock")
    monkeypatch.setattr(standby, "READY_PATH", tmp_path / "ready")
    channels = AsyncMock(side_effect=[["before"], ["after"]])
    monkeypatch.setattr(lifespan_module, "load_active_channels", channels)
    monkeypatch.setattr(lifespan_module.config, "OPERATOR_CHANNEL_IDS", frozenset())
    connect = AsyncMock(side_effect=Connected)
    monkeypatch.setattr(lifespan_module.session_manager, "restore_sessions", connect)

    async def run():
        old = await standby.wait_until_active()
        assert old and not standby.READY_PATH.exists()
        startup = asyncio.ensure_future(lifespan_module.lifespan(FastAPI()).__aenter__())
        async with asyncio.timeout(5):
            while not standby.READY_PATH.exists():
                assert not startup.done()
                await asyncio.sleep(0.01)
        await asyncio.sleep(standby.POLL_SECONDS * 2)
        connect.assert_not_awaited()

        old.close()
        with pytest.raises(Connected):
            await asyncio.wait_for(startup, 5)
        connect.assert_awaited_once_with(["after"])

    asyncio.run(run())
