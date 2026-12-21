"""로컬 전용 채팅 부하 테스트. python -m scripts.load_chat --channels 50"""

import argparse
import asyncio
import json
import logging
import math
import multiprocessing
import os
import sys
import time
if sys.platform == "win32":
    from multiprocessing.connection import PipeConnection as Connection
else:
    from multiprocessing.connection import Connection

import psutil
import socketio
from aiohttp import web


async def simulate(pipe: Connection, rate: int, count: int):
    sio = socketio.AsyncServer(async_mode="aiohttp")
    app = web.Application()
    sio.attach(app)
    sockets = []

    @sio.event
    async def connect(sid, environ):
        sockets.append(sid)
        # Socket.IO 4.x에서는 단일 수신자 전송을 사용한다 (test_session_events와 동일).
        await sio._emit_internal(sid, "SYSTEM", json.dumps({
            "type": "connected", "data": {"sessionKey": sid},
        }), namespace="/")

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        address = runner.addresses[0]
        assert isinstance(address, tuple)
        pipe.send(address[1])
        if not await asyncio.to_thread(pipe.recv):
            return
        start = time.monotonic()
        for index in range(count):
            target = start + index / rate
            await asyncio.sleep(max(0, target - time.monotonic()))
            payload = {"senderChannelId": str(target), "profile": {"nickname": "viewer"},
                       "content": "sample", "userRoleCode": "common_user"}
            await sio._emit_internal(sockets[index % len(sockets)], "CHAT", json.dumps(payload), namespace="/")
        await asyncio.to_thread(pipe.recv)
    finally:
        await runner.cleanup()


def serve(pipe: Connection, rate: int, count: int):
    asyncio.run(simulate(pipe, rate, count), loop_factory=loop_factory)


# Windows Proactor가 다수의 WebSocket을 동시에 닫을 때 발생하는 shutdown 오류를 피한다.
loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None


class LocalSettings:
    """캐시 적중을 재현하고 실제 Redis 연결을 차단한다."""
    async def get(self, key):
        return "!"

    async def hgetall(self, key):
        return {"hello": "welcome"}


def rss():
    return round(psutil.Process().memory_info().rss / 1048576, 2)


async def benchmark(pipe: Connection, channels: int, rate: int, seconds: int):
    from app.core import database
    from app.features.chat.clients import chat_client
    from app.features.chat.handling import handler
    from app.redis import redis_service
    from app.platforms.chzzk.chat import ChzzkSessions

    if not await asyncio.to_thread(pipe.poll, 15):
        raise TimeoutError("로컬 서버 시작 실패")
    port = pipe.recv()

    def local_only(event, args):
        if event == "socket.connect" and args[1] != ("127.0.0.1", port):
            raise RuntimeError("로컬 부하 테스트 서버 외 연결 금지")

    sys.addaudithook(local_only)
    redis_service.redis_client = LocalSettings()
    database.get_session_factory = lambda: object()
    chat_client.get_channel_logger = lambda name: logging.getLogger("simulation")
    expected = rate * seconds
    latencies: list[float] = []
    completed = asyncio.Event()
    original = handler.on_message

    async def receive(*args, **kwargs):
        await original(*args, **kwargs)
        latencies.append((time.monotonic() - float(kwargs["user_id"])) * 1000)
        if len(latencies) >= expected:
            completed.set()

    handler.on_message = receive
    clients: list[chat_client.ChzzkChatClient] = []
    baseline = rss()
    limit = asyncio.Semaphore(10)

    async def open_socket(index):
        async with limit:
            channel = f"test-{index}"
            await handler._redis_service.get_channel_key(channel, handler.CHAT_PLATFORM, channel)
            session = ChzzkSessions(channel)
            ready = asyncio.get_running_loop().create_future()
            client = chat_client.ChzzkChatClient(channel, channel, ready)
            session.socket_client = client
            clients.append(client)
            await client.connect(f"http://127.0.0.1:{port}")
            session.session_key = await asyncio.wait_for(ready, 5)
            return session

    try:
        sessions = await asyncio.wait_for(asyncio.gather(*(open_socket(i) for i in range(channels))), 60)
        idle = peak = rss()
        start = time.monotonic()
        cpu = time.process_time()
        pipe.send(True)
        while time.monotonic() - start < seconds + 5:
            await asyncio.sleep(0.1)
            peak = max(peak, rss())
            if completed.is_set() and time.monotonic() - start >= seconds:
                break
        elapsed = time.monotonic() - start
        usage = (time.process_time() - cpu) * 100 / elapsed
        connected = sum(c.socketio.connected for c in clients)
        errors = sum(c.metrics.chat.snapshot()["errors_60s"] for c in clients)
        processed = sum(c.metrics.chat.total for c in clients)
        latencies.sort()
        ok = connected == len(sessions) and processed == len(latencies) == expected and not errors
        print(json.dumps({
            "ok": ok, "channels": channels, "connected": connected, "rate": rate,
            "seconds": seconds, "expected": expected, "processed": processed,
            "completed": len(latencies), "errors": errors, "cpu_percent": round(usage, 2),
            "baseline_mib": baseline, "idle_mib": idle, "peak_mib": peak,
            "p95_ms": round(latencies[math.ceil(len(latencies) * .95) - 1], 3) if latencies else None,
        }))
        return 0 if ok else 1
    finally:
        await asyncio.gather(*(client.disconnect() for client in clients))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channels", type=int, default=50)
    parser.add_argument("--rate", type=int, default=100, help="전체 초당 메시지 수")
    parser.add_argument("--seconds", type=int, default=10)
    options = parser.parse_args()
    if not (1 <= options.channels <= 200 and 1 <= options.rate <= 2000 and 1 <= options.seconds <= 60):
        parser.error("채널 1~200, 초당 메시지 1~2000, 시간 1~60초 범위에서 지정하세요.")
    for name in list(os.environ):
        if name.startswith(("DB_", "REDIS_", "SSH_", "CHZZK_", "DISCORD_", "MILKYWAY_", "ADMIN_")):
            del os.environ[name]
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["CLIENT_SECRET"] = "simulation"
    os.environ["BOT_NICKNAMES"] = "simulation-bot"
    logging.disable(logging.CRITICAL)
    ctx = multiprocessing.get_context("spawn")
    pipe, child = ctx.Pipe()
    server = ctx.Process(target=serve, args=(child, options.rate, options.rate * options.seconds))
    server.start()
    child.close()
    try:
        return asyncio.run(benchmark(pipe, **vars(options)), loop_factory=loop_factory)
    finally:
        if server.is_alive():
            try:
                pipe.send(False)
            except OSError:
                pass
        pipe.close()
        server.join(3)
        if server.is_alive():
            server.terminate()
            server.join()


if __name__ == "__main__":
    sys.exit(main())
