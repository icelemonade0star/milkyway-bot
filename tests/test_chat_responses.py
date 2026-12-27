import asyncio
import os
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

os.environ.setdefault("CLIENT_SECRET", "test-client-secret")

from app.core import config
from app.features.chat.handling import cmd_chat, cmd_greeting, handler
from app.features.chat.handling.attendance import handle_custom_attendance
from app.platforms.chzzk.chat import ChzzkSessions
from app.redis.redis_service import RedisConfigService


def test_greeting_matches_casefolded_alias_without_matching_inside_words():
    service = RedisConfigService()
    assert service._should_respond("STRASSE!", "Hi|Straße")
    assert service._should_respond("hIHi", "Hi|Straße")
    assert not service._should_respond("high", "Hi|Straße")


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr(config, "CHAT_DELAY", 0)
    session = ChzzkSessions("channel")
    request = AsyncMock(return_value=NS(status_code=200))
    monkeypatch.setattr(session, "_user_request", request)
    return session, lambda: [call.kwargs["json"]["message"] for call in request.await_args_list]


@pytest.mark.parametrize("value", ["|안녕", "안녕|", "하이||방가", "|", "안녕 | Hi"])
def test_greeting_delete_preserves_empty_aliases(chat, value):
    session, _ = chat
    service = NS(delete_greeting=AsyncMock(return_value=None))
    asyncio.run(cmd_greeting.handle_delete_greeting(session, service, "channel", value.split(), AsyncMock()))
    service.delete_greeting.assert_awaited_once_with("channel", value.replace(" ", ""), "chzzk")


def test_notice_containing_separator_is_sent_whole(chat):
    session, sent = chat
    service = NS(add_chat_command=AsyncMock(return_value=("created", "규칙|룰")))
    asyncio.run(cmd_chat.handle_register_command(session, service, "channel", ["규칙|룰", "내용"]))
    assert sent() == ["명령어 '규칙|룰'이 등록되었습니다."]


def test_text_response_picks_one_option_and_keeps_nickname(chat):
    session, sent = chat
    asyncio.run(cmd_chat.handle_text_response(session, NS(response="[닉네임] 안녕 | [닉네임] 반가워"), "별|빛"))
    assert len(sent()) == 1
    assert sent()[0] in {"별|빛 안녕", "별|빛 반가워"}


def test_custom_attendance_picks_one_option(chat):
    session, sent = chat
    service = NS(process_attendance=AsyncMock(return_value={"status": "checked", "total": 3, "streak": 2}))
    redis = NS(check_and_set_cooldown=AsyncMock(return_value=False))
    command = NS(command="출첵", response="총 [출석일]회|연속 [연속출석일]회", cooldown_seconds=5)
    asyncio.run(handle_custom_attendance(session, service, "channel", command, "user", "name", redis))
    assert len(sent()) == 1
    assert sent()[0] in {"총 3회", "연속 2회"}


@pytest.mark.parametrize("response,expected", [
    ("어서와 [닉네임]|반가워 [닉네임]", {"어서와 name", "반가워 name"}),
    ("총 [출석일]회|연속 [연속출석일]회", {"총 3회", "연속 2회"}),
])
def test_greeting_picks_one_option(chat, monkeypatch, response, expected):
    from app.core import database
    from app.features.chat.session_manager import session_manager

    session, sent = chat
    monkeypatch.setattr(handler, "_redis_service", NS(
        get_command_prefix=AsyncMock(return_value="!"),
        get_greeting_response=AsyncMock(return_value=(response, True)),
    ))
    monkeypatch.setattr(database, "AsyncSessionLocal", object())
    monkeypatch.setitem(session_manager.active_sessions, "channel", session)
    monkeypatch.setattr(handler, "fire_attendance_task", lambda *args: True)
    monkeypatch.setattr(handler, "process_greeting_attendance_with_lock",
                        AsyncMock(return_value={"status": "checked", "total": 3, "streak": 2}))
    asyncio.run(handler.on_message("channel", "안녕", "common_user", "user", "name"))
    assert len(sent()) == 1
    assert sent()[0] in expected
