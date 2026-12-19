import asyncio
import logging
from weakref import WeakValueDictionary

import httpx

from app.features.chat_overlay.broadcaster import chat_overlay_broadcaster

from app.features.chat_overlay.chzzk_raw_client import ChzzkRawChatClient

logger = logging.getLogger("OverlayManager")


class OverlayRawClientManager:
    def __init__(self):
        self._clients: dict[str, ChzzkRawChatClient] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._http: httpx.AsyncClient | None = None

    def _cleanup_done(self, channel_id: str) -> None:
        task = self._tasks.get(channel_id)
        if task and task.done():
            self._tasks.pop(channel_id, None)
            self._clients.pop(channel_id, None)

    async def ensure_raw_client_if_connected(self, channel_id: str) -> None:
        lock = self._locks.setdefault(channel_id, asyncio.Lock())
        async with lock:
            if not chat_overlay_broadcaster.has_connections(channel_id):
                return
            self._cleanup_done(channel_id)
            existing_task = self._tasks.get(channel_id)
            if existing_task and not existing_task.done():
                return

            logger.info("[%s] raw WS 클라이언트 생성", channel_id)
            if self._http is None:
                self._http = httpx.AsyncClient(timeout=10.0)
            client = ChzzkRawChatClient(channel_id, self._http)
            self._clients[channel_id] = client

            task = asyncio.create_task(client.run_forever(), name=f"raw-ws-{channel_id}")
            self._tasks[channel_id] = task

    async def stop_if_unused(self, channel_id: str) -> None:
        await self.stop_raw_client(channel_id, only_if_unused=True)

    async def stop_raw_client(self, channel_id: str, *, only_if_unused: bool = False) -> None:
        lock = self._locks.setdefault(channel_id, asyncio.Lock())
        async with lock:
            if only_if_unused and chat_overlay_broadcaster.has_connections(channel_id):
                return
            task = self._tasks.pop(channel_id, None)
            self._clients.pop(channel_id, None)
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                logger.info("[%s] 오버레이 raw WS 클라이언트 종료", channel_id)

    async def close_all(self) -> None:
        for channel_id in list(self._tasks):
            await self.stop_raw_client(channel_id)
        if self._http is not None:
            await self._http.aclose()
            self._http = None


overlay_manager = OverlayRawClientManager()
