import asyncio
import json

import httpx
import pytest
import socketio
from aiohttp import web

from scripts import probe_chzzk_user_session as probe


@pytest.mark.parametrize("status", [200, 401])
def test_session_uses_user_bearer_without_client_fallback(status):
    calls = []

    def respond(request: httpx.Request):
        calls.append(request.url.path)
        if request.url.path == "/auth/v1/token":
            assert request.method == "POST"
            body = json.loads(request.content)
            assert body["redirectUri"] == probe.REDIRECT
            assert body["code"] == "example-code" and body["state"] == "example-state"
            return httpx.Response(200, json={"content": {"accessToken": "example-token"}})
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer example-token"
        assert "Client-Secret" not in request.headers
        return httpx.Response(status, json={"content": {"url": "wss://example.test"}})

    async def run():
        async with httpx.AsyncClient(base_url=probe.OPEN_API, transport=httpx.MockTransport(respond)) as http:
            request = probe.user_socket_url(http, "example-id", "example-secret", "example-code", "example-state")
            if status == 200:
                assert await request == "wss://example.test"
            else:
                with pytest.raises(probe.ProbeError, match="HTTP 401"):
                    await request
        assert calls == ["/auth/v1/token", "/open/v1/sessions/auth"]

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["connect", "success", "denied", "revoked"])
def test_socket_requires_session_key_and_disconnects(mode):
    async def run():
        sio = socketio.AsyncServer(async_mode="aiohttp")
        app = web.Application()
        sio.attach(app)
        connected = asyncio.get_running_loop().create_future()
        closed = asyncio.Event()
        requests = []

        async def subscribe(request: httpx.Request):
            sid = connected.result()
            assert request.url.params["sessionKey"] == sid
            assert request.method == "POST"
            assert request.headers["Authorization"] == "Bearer example-token"
            event = request.url.path.split("/")[-1].upper()
            requests.append(event)
            if mode == "denied" and event == "DONATION":
                return httpx.Response(403)
            kind = "revoked" if mode == "revoked" and event == "DONATION" else "subscribed"
            await sio._emit_internal(sid, "SYSTEM", json.dumps({
                "type": kind, "data": {"eventType": event, "channelId": "example-channel"},
            }), namespace="/")
            return httpx.Response(200)

        @sio.event
        async def connect(sid, environ):
            connected.set_result(sid)

        @sio.event
        async def disconnect(sid):
            closed.set()

        runner = web.AppRunner(app)
        await runner.setup()
        api = httpx.AsyncClient(base_url=probe.OPEN_API, transport=httpx.MockTransport(subscribe),
                                headers={"Authorization": "Bearer example-token"})
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            address = runner.addresses[0]
            assert isinstance(address, tuple)
            task = asyncio.create_task(probe.verify_socket(
                f"http://127.0.0.1:{address[1]}", None if mode == "connect" else api,
            ))
            sid = await asyncio.wait_for(connected, 3)
            assert not task.done()
            await sio._emit_internal(sid, "SYSTEM", json.dumps({
                "type": "connected", "data": {"sessionKey": sid},
            }), namespace="/")
            if mode in ("denied", "revoked"):
                with pytest.raises(probe.ProbeError, match="DONATION"):
                    await task
            else:
                await task
            assert requests == ([] if mode == "connect" else ["CHAT", "DONATION", "SUBSCRIPTION"])
            await asyncio.wait_for(closed.wait(), 3)
        finally:
            await api.aclose()
            await runner.cleanup()

    asyncio.run(run())
