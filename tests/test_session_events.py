import asyncio
import json
import logging
import os
from types import SimpleNamespace as NS
from typing import cast
from unittest.mock import AsyncMock, MagicMock, Mock

import httpx
import pytest
import socketio
from aiohttp import ClientWebSocketResponse, web
from sqlalchemy.exc import IntegrityError

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.features.chat.clients import chat_client
from app.features.chat.handling import events
from app.features.chat import session_manager, session_watchdog
from app.features.drawing_donation import service as drawing_service
from app.core import database
from app.platforms.chzzk import chat


@pytest.fixture(autouse=True)
def no_log_files(monkeypatch):
    monkeypatch.setattr(chat_client, "get_channel_logger", lambda name: Mock())
    monkeypatch.setattr(events, "get_channel_logger", lambda name: Mock())


async def emit(client, event, payload):
    await client.socketio.handlers["/"][event](payload)


def system(kind, event="CHAT", channel="channel"):
    return {"type": kind, "data": {"eventType": event, "channelId": channel}}


def make_session():
    session = chat.ChzzkSessions("channel")
    session.access_token = "test-access-token"
    session.session_key = "session-key"
    session.socket_client = chat_client.ChzzkChatClient("name", "channel", on_reconnect=session._on_reconnect)
    session.socket_client.session_key = session.session_key
    return session


@pytest.mark.parametrize("event", ["DONATION", "SUBSCRIPTION"])
@pytest.mark.parametrize("as_json", [False, True])
def test_events_reach_separate_handlers_without_losing_fields(monkeypatch, event, as_json):
    donation, subscription, message = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(events, "on_donation", donation)
    monkeypatch.setattr(events, "on_subscription", subscription)
    monkeypatch.setattr(chat_client.handler, "on_message", message)
    payload = {
        "channelId": "channel", "donatorChannelId": None, "donatorNickname": "익명",
        "payAmount": "1000", "donationText": "그림", "donationType": "CHAT",
        "subscriberChannelId": "viewer", "subscriberNickname": "시청자",
        "tierNo": 2, "tierName": "브랜드", "month": 3, "extra": {"future": True},
    }
    asyncio.run(emit(make_session().socket_client, event, json.dumps(payload) if as_json else payload))
    selected = donation if event == "DONATION" else subscription
    other = subscription if event == "DONATION" else donation
    selected.assert_awaited_once_with("channel", payload)
    other.assert_not_awaited()
    message.assert_not_awaited()


@pytest.mark.parametrize("event", ["DONATION", "SUBSCRIPTION", "DB_FAILURE"])
def test_event_logs_leave_out_personal_data(monkeypatch, caplog, event):
    monkeypatch.setattr(events, "get_channel_logger", lambda name: logging.getLogger("test-events"))
    payload = {
        "donationType": "CHAT", "donatorChannelId": "donor-id", "donatorNickname": "후원자이름",
        "payAmount": "98765", "donationText": "비밀메시지 #그림1234",
        "subscriberChannelId": "subscriber-id", "subscriberNickname": "구독자이름",
        "tierNo": 2, "tierName": "브랜드이름", "month": 77,
    }
    if event == "DB_FAILURE":
        # SQLAlchemy 오류 문구에는 저장하려던 값이 함께 들어간다.
        error = IntegrityError("INSERT", {"nickname": "후원자이름", "amount": 98765}, Exception("db"))
        assert "후원자이름" in str(error)
        context = MagicMock()
        context.__aenter__ = AsyncMock(side_effect=error)
        monkeypatch.setattr(database, "get_session_factory", lambda: lambda: context)
        monkeypatch.setattr(drawing_service, "drawing_tags", lambda text: ["tag"])
    else:
        monkeypatch.setattr(drawing_service, "drawing_tags", lambda text: [])
    receive = events.on_subscription if event == "SUBSCRIPTION" else events.on_donation
    with caplog.at_level(logging.DEBUG, logger="test-events"):
        asyncio.run(receive("channel", payload))
    assert len(caplog.records) == (2 if event == "DB_FAILURE" else 1)
    for private in ("donor-id", "후원자이름", "98765", "비밀메시지", "subscriber-id", "구독자이름", "브랜드이름", "77"):
        assert private not in caplog.text


@pytest.mark.parametrize("event", ["SYSTEM", "CHAT", "DONATION", "SUBSCRIPTION"])
@pytest.mark.parametrize("payload", ["{", "[]", None, {"type": [], "data": {}}, {"channelId": "other"}])
def test_bad_payloads_and_other_channels_are_ignored(monkeypatch, event, payload):
    donation, subscription, message = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(events, "on_donation", donation)
    monkeypatch.setattr(events, "on_subscription", subscription)
    monkeypatch.setattr(chat_client.handler, "on_message", message)
    asyncio.run(emit(make_session().socket_client, event, payload))
    donation.assert_not_awaited()
    subscription.assert_not_awaited()
    message.assert_not_awaited()


@pytest.mark.parametrize("encoding", ["dict", "json", "bytes"])
@pytest.mark.parametrize("role_location", ["root", "profile"])
def test_chat_still_routes_with_official_and_legacy_role_fields(monkeypatch, encoding, role_location):
    message = AsyncMock()
    monkeypatch.setattr(chat_client.handler, "on_message", message)
    payload = {"channelId": "channel", "senderChannelId": "viewer", "content": "!타이머",
               "profile": {"nickname": "시청자"}}
    (payload if role_location == "root" else payload["profile"])["userRoleCode"] = "streamer"
    data = payload if encoding == "dict" else json.dumps(payload, ensure_ascii=False)
    if encoding == "bytes":
        assert isinstance(data, str)
        data = data.encode("utf-8")
    asyncio.run(emit(make_session().socket_client, "CHAT", data))
    message.assert_awaited_once_with("channel", "!타이머", "streamer", user_id="viewer", user_name="시청자")


def test_chat_filters_configured_bots_and_keeps_receiving_after_bad_data(monkeypatch):
    message = AsyncMock()
    monkeypatch.setattr(chat_client.handler, "on_message", message)
    monkeypatch.setattr(chat_client.config, "BOT_NICKNAMES", ["테스트봇"])
    async def run():
        client = make_session().socket_client
        await emit(client, "CHAT", "{")
        await emit(client, "CHAT", {"content": "!명령어", "profile": None})
        await emit(client, "CHAT", {"content": "!명령어", "profile": {"nickname": "테스트봇"}})
        await emit(client, "CHAT", {"content": "안녕하세요", "senderChannelId": "viewer",
                                   "profile": {"nickname": "시청자"}})
    asyncio.run(run())
    message.assert_awaited_once_with("channel", "안녕하세요", None, user_id="viewer", user_name="시청자")


@pytest.mark.parametrize("force_recreate", [False, True])
def test_chat_command_is_available_while_optional_subscriptions_are_pending(monkeypatch, force_recreate):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        manager = session_manager.SessionManager()
        old_session = NS(socket_client=NS(disconnect=AsyncMock()))
        if force_recreate:
            manager.add_session("channel", old_session)
        session.create_session = AsyncMock()
        session.socket_url = "https://example.test/socket"
        monkeypatch.setattr(session_manager, "ChzzkSessions", lambda channel: session)
        monkeypatch.setattr(session_manager, "session_manager", manager)
        monkeypatch.setattr(chat_client.handler, "_redis_service", NS(get_command_prefix=AsyncMock(return_value="!")))
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value="db")
        context.__aexit__ = AsyncMock(return_value=False)
        monkeypatch.setattr(database, "get_session_factory", lambda: lambda: context)
        command = AsyncMock()
        monkeypatch.setattr(chat_client.handler, "on_command", command)
        async def respond(request):
            event = request.url.path.rsplit("/", 1)[1].upper()
            if event == "DONATION":
                if force_recreate:
                    old_session.socket_client.disconnect.assert_awaited_once()
                await emit(session.socket_client, "CHAT", {
                    "channelId": "channel", "senderChannelId": "viewer", "content": "!명령어",
                    "userRoleCode": "common_user", "profile": {"nickname": "시청자"},
                })
            await emit(session.socket_client, "SYSTEM", system("subscribed", event))
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            await manager.get_or_create_session("channel", force_recreate=force_recreate)
        command.assert_awaited_once()
        assert command.await_args is not None
        assert command.await_args.args[1] is session
    asyncio.run(run())


def test_system_tracks_confirmation_unsubscribe_and_revocation():
    async def run():
        client = make_session().socket_client
        assert client is not None
        await emit(client, "SYSTEM", system("subscribed", "DONATION", "other"))
        assert not client.subscribed_events
        for event in chat_client.EVENT_TYPES:
            await emit(client, "SYSTEM", json.dumps(system("subscribed", event)))
        assert client.subscribed_events == set(chat_client.EVENT_TYPES)
        await emit(client, "SYSTEM", system("unsubscribed", "DONATION"))
        await emit(client, "SYSTEM", system("revoked", "SUBSCRIPTION"))
        assert client.subscribed_events == {"CHAT"}
        assert client.denied_events == {"SUBSCRIPTION"}
        await emit(client, "SYSTEM", system("subscribed", "SUBSCRIPTION"))
        assert not client.denied_events
        await client.socketio.handlers["/"]["disconnect"]()
        assert not client.subscribed_events
    asyncio.run(run())


def test_initial_connection_resolves_future_and_reconnect_calls_restore():
    async def run():
        ready, restore = asyncio.Future(), AsyncMock()
        client = chat_client.ChzzkChatClient("name", "channel", ready, restore)
        await emit(client, "SYSTEM", {"type": "connected", "data": {"sessionKey": "first"}})
        assert await ready == "first"
        restore.assert_not_awaited()
        client.subscribed_events.add("CHAT")
        await emit(client, "SYSTEM", {"type": "connected", "data": {"sessionKey": "second"}})
        restore.assert_awaited_once_with("second")
        assert client.session_key == "second"
        assert not client.subscribed_events
    asyncio.run(run())


def test_all_subscriptions_use_same_session_and_user_token(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        requests = []
        async def respond(request):
            requests.append(request)
            event = request.url.path.rsplit("/", 1)[1].upper()
            await emit(session.socket_client, "SYSTEM", system("subscribed", event))
            return httpx.Response(200, json={})
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            assert await session.subscribe_events() == dict.fromkeys(chat_client.EVENT_TYPES, True)
            assert await session.subscribe_events() == dict.fromkeys(chat_client.EVENT_TYPES, True)
        assert [r.url.path for r in requests] == [
            f"/open/v1/sessions/events/subscribe/{event.lower()}" for event in chat_client.EVENT_TYPES]
        assert all(r.method == "POST" and r.url.params["sessionKey"] == "session-key" for r in requests)
        assert all(r.headers["Authorization"] == "Bearer test-access-token" for r in requests)
    asyncio.run(run())


@pytest.mark.parametrize("failure", [403, 500, "network"])
def test_optional_failure_preserves_chat_and_other_event(monkeypatch, failure):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        requests = []
        async def respond(request):
            event = request.url.path.rsplit("/", 1)[1].upper()
            requests.append(event)
            if event == "DONATION":
                if failure == "network":
                    raise httpx.ConnectError("offline", request=request)
                return httpx.Response(failure)
            await emit(session.socket_client, "SYSTEM", system("subscribed", event))
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            assert await session.subscribe_events() == {"CHAT": True, "DONATION": False, "SUBSCRIPTION": True}
            await session.subscribe_events()
        assert session.socket_client.subscribed_events == {"CHAT", "SUBSCRIPTION"}
        assert requests.count("DONATION") == (1 if failure == 403 else 2)
    asyncio.run(run())


def test_401_refreshes_token_and_retries_same_event(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        tokens = []
        async def refresh():
            session.access_token = "renewed"
            return True
        session._refresh_token = AsyncMock(side_effect=refresh)
        async def respond(request):
            tokens.append(request.headers["Authorization"])
            if len(tokens) == 1:
                return httpx.Response(401)
            await emit(session.socket_client, "SYSTEM", system("subscribed", "DONATION"))
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            assert await session.subscribe_donation()
        assert tokens == ["Bearer test-access-token", "Bearer renewed"]
        session._refresh_token.assert_awaited_once()
    asyncio.run(run())


def test_http_success_without_system_confirmation_is_not_subscribed(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        wait = session.socket_client.wait_for_subscription
        async def short_wait(event: str, timeout: float = 5):
            return await wait(event, timeout=0.001)
        monkeypatch.setattr(session.socket_client, "wait_for_subscription", short_wait)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(
            lambda request: httpx.Response(200))) as http:
            monkeypatch.setattr(chat, "_client", http)
            assert not await session.subscribe_donation()
        assert "DONATION" not in session.socket_client.subscribed_events
    asyncio.run(run())


def test_delayed_confirmation_and_concurrent_restore_do_not_duplicate_requests(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        client = session.socket_client
        requests, confirmations = [], []
        wait_for_subscription = client.wait_for_subscription

        async def confirm_when_waiting(event, timeout=5.0):
            assert event in requests
            assert event not in client.subscribed_events
            confirmations.append(asyncio.create_task(emit(client, "SYSTEM", system("subscribed", event))))
            return await wait_for_subscription(event, timeout)

        monkeypatch.setattr(client, "wait_for_subscription", confirm_when_waiting)

        async def respond(request):
            event = request.url.path.rsplit("/", 1)[1].upper()
            requests.append(event)
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            results = await asyncio.gather(session.subscribe_events(), session.subscribe_events())
            await asyncio.gather(*confirmations)
        assert results == [dict.fromkeys(chat_client.EVENT_TYPES, True)] * 2
        assert requests == list(chat_client.EVENT_TYPES)
    asyncio.run(run())


def test_revoked_event_is_not_retried_but_cancelled_event_is_recovered(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        client = session.socket_client
        for event in chat_client.EVENT_TYPES:
            await emit(client, "SYSTEM", system("subscribed", event))
        await emit(client, "SYSTEM", system("revoked", "DONATION"))
        await emit(client, "SYSTEM", system("unsubscribed", "SUBSCRIPTION"))
        requested = []
        async def respond(request):
            event = request.url.path.rsplit("/", 1)[1].upper()
            requested.append(event)
            await emit(client, "SYSTEM", system("subscribed", event))
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            assert await session.subscribe_events() == {"CHAT": True, "DONATION": False, "SUBSCRIPTION": True}
        assert requested == ["SUBSCRIPTION"]
    asyncio.run(run())


def test_response_for_old_session_key_is_not_treated_as_success(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        async def respond(request):
            session.session_key = "new-key"
            assert session.socket_client is not None
            session.socket_client.session_key = "new-key"
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            assert not await session.subscribe_donation()
        assert not session.socket_client.subscribed_events
    asyncio.run(run())


def test_reconnect_resubscribes_all_events_with_new_key(monkeypatch):
    async def run():
        session = make_session()
        assert session.socket_client is not None
        keys = []
        async def respond(request):
            keys.append(request.url.params["sessionKey"])
            await emit(session.socket_client, "SYSTEM", system("subscribed", request.url.path.rsplit("/", 1)[1].upper()))
            return httpx.Response(200)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            await session.subscribe_events()
            await emit(session.socket_client, "SYSTEM", {"type": "connected", "data": {"sessionKey": "new-key"}})
        assert keys == ["session-key"] * 3 + ["new-key"] * 3
        assert session.session_key == "new-key"
        assert session.socket_client.subscribed_events == set(chat_client.EVENT_TYPES)
    asyncio.run(run())


def test_refresh_reuses_new_credentials_for_concurrent_401(monkeypatch):
    from app.platforms.chzzk import auth

    async def run():
        record = NS(access_token="expired", refresh_token="test-refresh")
        service = MagicMock()
        service.get_auth_token_by_id = AsyncMock(return_value=record)

        async def update(platform, channel_id, data):
            record.access_token = data["accessToken"]
            return record.access_token

        service.update_auth_token = AsyncMock(side_effect=update)
        provider = auth.ChzzkAuthProvider(service)
        async def exchange(*args, **kwargs):
            # 갱신 중 다른 요청이 같은 이전 토큰으로 들어오는 상황을 재현한다.
            await asyncio.sleep(0)
            return httpx.Response(200, json={"content": {"accessToken": "fresh"}})

        post = AsyncMock(side_effect=exchange)
        monkeypatch.setattr(auth._http_client, "post", post)
        results = await asyncio.gather(*(provider.refresh_access_token("channel", rejected_token="expired") for _ in range(2)))
        assert results == [("fresh", None), ("fresh", None)]
        post.assert_awaited_once()

    asyncio.run(run())


def test_session_counts_require_admin_and_exclude_disconnected(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.features.chat import router

    app = FastAPI()
    app.include_router(router.chat_router)
    monkeypatch.setattr(chat.config, "ADMIN_TOKEN", "test-admin")
    manager = session_manager.SessionManager()
    monkeypatch.setattr(router, "session_manager", manager)
    for key, connected in [("one", True), ("two", False)]:
        manager.add_session(key, NS(socket_client=NS(socketio=NS(connected=connected), subscribed_events={"CHAT"})))
    manager.pending_retries["three"] = (100, 60)
    with TestClient(app) as client:
        assert client.get("/chat/active-sessions").status_code in (401, 403)
        result = client.get("/chat/active-sessions", headers={"X-Admin-Token": "test-admin"})
        assert result.json() == {
            "count": 2, "channels": ["one", "two"], "connected": 1, "pending": 1,
            "subscribed": {"CHAT": 1, "DONATION": 0, "SUBSCRIPTION": 0},
        }


@pytest.mark.parametrize("status", [401, 403, 429])
def test_user_socket_auth_retries_only_401_once(monkeypatch, status):
    async def run():
        session = make_session()
        session.socket_url = "stale"
        attempts = []

        async def refresh():
            session.access_token = "renewed"
            return True

        def respond(request):
            assert request.url.path == "/open/v1/sessions/auth"
            assert "Client-Id" not in request.headers and "Client-Secret" not in request.headers
            attempts.append(request.headers["Authorization"])
            return httpx.Response(status)

        session._refresh_token = AsyncMock(side_effect=refresh)
        async with httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(chat, "_client", http)
            await session.create_socket_url()
        assert session.socket_url is None
        assert attempts == ["Bearer test-access-token"] + (["Bearer renewed"] if status == 401 else [])
        assert session._refresh_token.await_count == int(status == 401)

    asyncio.run(run())


def test_local_socketio_connection_receives_chat_before_and_after_reconnect(monkeypatch):
    async def run():
        sio = socketio.AsyncServer(async_mode="aiohttp")
        server = web.Application()
        sio.attach(server)
        requested = []

        # 고정된 Socket.IO 4.x 테스트 서버의 emit은 최신 Python에서 coroutine을
        # asyncio.wait에 직접 넘기므로, 단일 수신자용 패킷 전송 함수를 사용한다.
        @sio.event
        async def connect(sid, environ):
            await sio._emit_internal(sid, "SYSTEM", json.dumps({"type": "connected", "data": {"sessionKey": sid}}), namespace="/")

        async def subscribe(request):
            sid, event = request.query["sessionKey"], request.match_info["event"].upper()
            assert request.headers["Authorization"] == "Bearer test-access-token"
            requested.append((sid, event))
            await sio._emit_internal(sid, "SYSTEM", json.dumps(system("subscribed", event)), namespace="/")
            return web.json_response({})

        async def issue_url(request):
            assert request.headers["Authorization"] == "Bearer test-access-token"
            return web.json_response({"content": {"url": url}})

        server.router.add_get("/open/v1/sessions/auth", issue_url)
        server.router.add_post("/open/v1/sessions/events/subscribe/{event}", subscribe)
        runner = web.AppRunner(server)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        address = runner.addresses[0]
        assert isinstance(address, tuple)
        port = address[1]
        url = f"http://127.0.0.1:{port}"
        session = chat.ChzzkSessions("channel")
        session.access_token, session.channel_name = "test-access-token", "name"
        manager = session_manager.SessionManager()
        monkeypatch.setattr(session_manager, "ChzzkSessions", lambda channel: session)
        received = asyncio.Event()
        message = AsyncMock(side_effect=lambda *args, **kwargs: received.set())
        monkeypatch.setattr(chat_client.handler, "on_message", message)
        payload = {"channelId": "channel", "senderChannelId": "viewer", "content": "!명령어",
                   "profile": {"nickname": "시청자"}, "userRoleCode": "common_user"}
        try:
            async with httpx.AsyncClient(base_url=url) as http:
                monkeypatch.setattr(chat, "_client", http)
                await manager.get_or_create_session("channel")
                first_key = session.session_key
                assert session.socket_client is not None
                await sio._emit_internal(first_key, "CHAT", json.dumps(payload), namespace="/")
                await asyncio.wait_for(received.wait(), 2)
                received.clear()
                # 명시적 disconnect 대신 전송 연결을 끊어 내장 자동 재연결 경로를 검증한다.
                # Engine.IO 3.x의 ws 선언과 달리 aiohttp 연결의 실제 값은 비동기 클라이언트다.
                websocket = cast(ClientWebSocketResponse, session.socket_client.socketio.eio.ws)
                assert isinstance(websocket, ClientWebSocketResponse)
                await websocket.close()
                async def wait_subscribed():
                    assert session.socket_client is not None
                    while session.session_key == first_key or session.socket_client.subscribed_events != set(chat_client.EVENT_TYPES):
                        await asyncio.sleep(0.01)
                await asyncio.wait_for(wait_subscribed(), 5)
                assert session.session_key != first_key
                await sio._emit_internal(session.session_key, "CHAT", json.dumps(payload), namespace="/")
                await asyncio.wait_for(received.wait(), 2)
                assert requested == [(first_key, event) for event in chat_client.EVENT_TYPES] + [
                    (session.session_key, event) for event in chat_client.EVENT_TYPES]
                assert message.await_count == 2
        finally:
            if session.socket_client:
                await session.socket_client.disconnect()
            await runner.cleanup()
    asyncio.run(run())


@pytest.mark.parametrize("chat_ok", [True, False])
@pytest.mark.parametrize("force_recreate", [False, True])
def test_manager_keeps_chat_when_optional_permissions_are_missing(monkeypatch, chat_ok, force_recreate):
    session = NS(create_session=AsyncMock(), session_key="key", socket_url="url", access_token="token",
                 socket_client=NS(disconnect=AsyncMock()),
                 subscribe_chat=AsyncMock(return_value=chat_ok),
                 subscribe_events=AsyncMock(return_value={"CHAT": chat_ok, "DONATION": False, "SUBSCRIPTION": False}))
    monkeypatch.setattr(session_manager, "ChzzkSessions", lambda channel: session)
    manager = session_manager.SessionManager()
    old_session = NS(socket_client=NS(disconnect=AsyncMock()))
    if force_recreate:
        manager.add_session("channel", old_session)
    if chat_ok:
        assert asyncio.run(manager.get_or_create_session("channel", force_recreate=force_recreate)) == (session, True)
        session.socket_client.disconnect.assert_not_awaited()
        if force_recreate:
            old_session.socket_client.disconnect.assert_awaited_once()
    else:
        with pytest.raises(Exception, match="채팅 구독"):
            asyncio.run(manager.get_or_create_session("channel", force_recreate=force_recreate))
        assert manager.active_sessions == ({"channel": old_session} if force_recreate else {})
        old_session.socket_client.disconnect.assert_not_awaited()
        session.socket_client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("registered", [True, False])
def test_startup_retries_credential_query_until_db_answers(monkeypatch, registered):
    manager = session_manager.SessionManager()
    factory = MagicMock()
    db = factory.return_value.__aenter__.return_value
    channel = NS(platform_channel_id="channel", channel_name="test", created_at=None, updated_at=None)
    credential = NS(access_token="fixture", refresh_token=None, expires_at=None)
    result = NS(one_or_none=lambda: (channel, credential) if registered else None)
    db.execute = AsyncMock(side_effect=[ConnectionError(), result])
    monkeypatch.setattr(database, "AsyncSessionLocal", factory)
    clock = NS(monotonic=Mock(return_value=0))
    monkeypatch.setattr(session_manager, "time", clock)

    async def connect(session):
        await session._ensure_auth()
        session.socket_url, session.session_key = "url", "key"

    monkeypatch.setattr(chat.ChzzkSessions, "create_session", connect)
    monkeypatch.setattr(chat.ChzzkSessions, "subscribe_chat", AsyncMock(return_value=True))
    monkeypatch.setattr(chat.ChzzkSessions, "subscribe_events", AsyncMock())

    async def run():
        await manager.restore_sessions(["channel"])
        assert "channel" in manager.pending_retries
        clock.monotonic.return_value = 75
        await manager.retry_pending()
        assert db.execute.await_count == 2
        assert not manager.pending_retries
        assert ("channel" in manager.active_sessions) == registered

    asyncio.run(run())


@pytest.mark.parametrize("cancel", [True, False])
def test_failed_start_backoff_and_manual_close(monkeypatch, cancel):
    async def run():
        manager = session_manager.SessionManager()
        session = NS(create_session=AsyncMock(), access_token="token", socket_url=None, session_key="key",
                     socket_client=None, subscribe_chat=AsyncMock(return_value=True), subscribe_events=AsyncMock())
        monkeypatch.setattr(session_manager, "ChzzkSessions", lambda channel: session)
        clock = NS(monotonic=Mock(return_value=0))
        monkeypatch.setattr(session_manager, "time", clock)
        monkeypatch.setattr(session_watchdog, "session_manager", manager)
        watchdog = session_watchdog.SessionWatchdog()
        with pytest.raises(Exception, match="URL"):
            await manager.get_or_create_session("channel")
        await watchdog.check_once()
        session.create_session.assert_awaited_once()
        clock.monotonic.return_value = 61
        await watchdog.check_once()
        assert session.create_session.await_count == 2
        clock.monotonic.return_value = 122
        await watchdog.check_once()
        assert session.create_session.await_count == 2
        if cancel:
            await manager.remove_session("channel")
        session.socket_url = "url"
        session.socket_client = NS(socketio=NS(connected=True))
        clock.monotonic.return_value = 182
        await watchdog.check_once()
        assert manager.active_sessions == ({} if cancel else {"channel": session})
        assert not manager.pending_retries

    asyncio.run(run())


@pytest.mark.parametrize("connected", [True, False])
def test_watchdog_repairs_subscriptions_or_recreates_disconnected_session(monkeypatch, connected):
    session = NS(socket_client=NS(socketio=NS(connected=connected)), subscribe_events=AsyncMock())
    manager = NS(active_sessions={"channel": session}, get_or_create_session=AsyncMock(), retry_pending=AsyncMock())
    monkeypatch.setattr(session_watchdog, "session_manager", manager)
    asyncio.run(session_watchdog.SessionWatchdog().check_once())
    if connected:
        session.subscribe_events.assert_awaited_once()
        manager.get_or_create_session.assert_not_awaited()
    else:
        manager.get_or_create_session.assert_awaited_once_with("channel", force_recreate=True)
