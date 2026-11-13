import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.features.chat_overlay import chzzk_raw_client as raw


@pytest.fixture
def client():
    instance = raw.ChzzkRawChatClient("channel")
    try:
        yield instance
    finally:
        asyncio.run(instance._http.aclose())


@pytest.mark.parametrize("packet", ["{", "[]", "null", "1", '{"cmd": []}',
                                   '{"cmd": 93101, "bdy": null}', '{"cmd": 93101, "bdy": 3}'])
def test_malformed_packet_does_not_stop_next_chat(client, packet):
    async def run():
        ws = SimpleNamespace(send=AsyncMock())
        await client._handle_message(ws, packet, "chat-id")
        await client._handle_message(ws, json.dumps({"cmd": 93101, "bdy": {
            "msg": "hello", "profile": {"nickname": "viewer"}}}), "chat-id")
        assert client._pending.qsize() == 1
        assert client._pending.get_nowait()["message"] == "hello"
        ws.send.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("value", [None, [], 3, "{", "null", "[]"])
def test_malformed_profile_and_extras_fall_back_without_losing_chat(client, value):
    async def run():
        await client._process_chat({"msg": "hello", "nickname": "fallback", "profile": value, "extras": value})
        payload = client._pending.get_nowait()
        assert payload["nickname"] == "fallback" and payload["message"] == "hello"
        assert payload["badges"] == [] and payload["emojis"] == {} and payload["extras"] == {}
    asyncio.run(run())


@pytest.mark.parametrize("encoded", [False, True])
def test_chat_preserves_role_emojis_and_badges_in_display_order(client, encoded):
    profile = {"nickname": "viewer", "userIdHash": "user", "userRoleCode": "streamer",
               "badge": {"imageUrl": "https://example.test/role.png"},
               "streamingProperty": {"subscription": {"badge": {"imageUrl": "https://example.test/sub.png"}}},
               "viewerBadges": [None, {"badge": {"imageUrl": "https://example.test/viewer.png"}}]}
    extras = {"emojis": {"smile": "https://example.test/emoji.png"}}
    body = {"msg": "hello {:smile:}", "profile": json.dumps(profile) if encoded else profile,
            "extras": json.dumps(extras) if encoded else extras}
    asyncio.run(client._process_chat(body))
    payload = client._pending.get_nowait()
    assert (payload["nickname"], payload["user_id"], payload["role"]) == ("viewer", "user", "streamer")
    assert payload["message"] == body["msg"] and payload["emojis"] == extras["emojis"]
    assert payload["badges"] == ["https://example.test/role.png", "https://example.test/sub.png",
                                 "https://example.test/viewer.png"]


@pytest.mark.parametrize("streaming", [[], "invalid", {"subscription": []}, {"subscription": "invalid"}])
def test_malformed_subscription_badge_does_not_drop_message(client, streaming):
    asyncio.run(client._process_chat({"msg": "hello", "profile": {"streamingProperty": streaming}}))
    payload = client._pending.get_nowait()
    assert payload["message"] == "hello" and payload["badges"] == []


def test_ping_replies_with_matching_channel_and_transaction(client):
    async def run():
        ws = SimpleNamespace(send=AsyncMock())
        await client._handle_message(ws, json.dumps({"cmd": 0, "tid": 17, "ver": "2"}), "chat-id")
        ws.send.assert_awaited_once()
        assert ws.send.await_args is not None
        packet = json.loads(ws.send.await_args.args[0])
        assert packet == {"cmd": 10000, "tid": 17, "ver": "2", "cid": "chat-id", "svcid": "game", "bdy": {}}
        assert client._pending.empty()
    asyncio.run(run())


def test_full_queue_keeps_latest_chats_and_drops_only_oldest(client):
    async def run():
        for index in range(raw._OVERLAY_QUEUE_MAX + 1):
            await client._process_chat({"msg": str(index)})
        assert client._pending.qsize() == raw._OVERLAY_QUEUE_MAX
        messages = [client._pending.get_nowait()["message"] for _ in range(raw._OVERLAY_QUEUE_MAX)]
        assert messages == [str(index) for index in range(1, raw._OVERLAY_QUEUE_MAX + 1)]
    asyncio.run(run())


def test_broadcast_failure_does_not_stop_following_messages(client, monkeypatch):
    async def run():
        finished = asyncio.Event()
        async def publish(channel, payload):
            assert channel == "channel"
            if payload["message"] == "first":
                raise RuntimeError("temporary")
            assert payload["message"] == "second"
            finished.set()
        send = AsyncMock(side_effect=publish)
        monkeypatch.setattr(raw.chat_overlay_broadcaster, "publish", send)
        await client._process_chat({"msg": "first"})
        await client._process_chat({"msg": "second"})
        worker = asyncio.create_task(client._broadcast_loop())
        try:
            await asyncio.wait_for(finished.wait(), 2)
            assert send.await_count == 2 and client._pending.empty()
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
    asyncio.run(run())


def test_cancelling_client_closes_http_and_background_worker(client, monkeypatch):
    async def run():
        entered = asyncio.Event()
        async def lookup():
            entered.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(client, "_get_chat_channel_id", lookup)
        worker = asyncio.create_task(client.run_forever())
        try:
            await asyncio.wait_for(entered.wait(), 2)
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker
        assert client._http.is_closed
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task() and not task.done()]
    asyncio.run(run())
