from fastapi import APIRouter, Depends, HTTPException

from app.core.security import verify_admin_token
from app.features.chat.clients.chat_client import EVENT_TYPES
from app.features.chat.session_manager import session_manager
from app.features.chat.schemas import (
    ChatSendResponse,
    SessionCreateResponse,
    ActiveSessionsResponse,
    MessageResponse,
)

chat_router = APIRouter(prefix="/chat", tags=["chat"])


@chat_router.get(
    "/send",
    summary="채팅 메시지 전송",
    description="활성 세션이 있는 치지직 채널의 채팅창에 메시지를 보냅니다.",
    response_model=ChatSendResponse,
    dependencies=[Depends(verify_admin_token)],
)
async def send_message(
    channel_id: str,
    message: str
):
    chat_session = session_manager.get_existing_session(channel_id)
    if not chat_session:
        raise HTTPException(status_code=404, detail="활성화된 세션이 없습니다.")

    result = await chat_session.send_chat(message)
    if not result:
        raise HTTPException(status_code=500, detail="채팅 전송에 실패했습니다.")

    return {"status": "success", "message": "채팅 전송에 성공했습니다."}


@chat_router.get(
    "/create/session",
    summary="채팅 세션 연결",
    description="지정한 치지직 채널의 채팅을 구독합니다. 이미 연결되어 있으면 기존 세션을 사용합니다.",
    response_model=SessionCreateResponse,
    dependencies=[Depends(verify_admin_token)],
)
async def create_session(
    channel_id: str
):
    _, created = await session_manager.get_or_create_session(channel_id)

    if not created:
        return {
            "status": "already_exists",
            "message": "이미 활성화된 세션입니다.",
            "channel_id": channel_id
        }

    return {
        "status": "success",
        "message": "세션 생성 및 채팅 구독이 시작되었습니다.",
        "channel_id": channel_id
    }


@chat_router.get(
    "/create/session/force",
    summary="채팅 세션 다시 연결",
    description="기존 세션을 종료하고 지정한 채널의 채팅을 다시 구독합니다.",
    response_model=SessionCreateResponse,
    dependencies=[Depends(verify_admin_token)],
)
async def force_create_session(
    channel_id: str
):
    await session_manager.get_or_create_session(channel_id, force_recreate=True)

    return {
        "status": "success",
        "message": "세션이 강제로 재생성 및 채팅 구독이 시작되었습니다.",
        "channel_id": channel_id
    }


@chat_router.get(
    "/active-sessions",
    summary="활성 채팅 세션 목록 조회",
    description="등록된 채팅 세션 수와 채널 ID, 실제 소켓 연결 및 이벤트 구독 확인 수, 최초 연결 재시도 대기 수를 조회합니다.",
    response_model=ActiveSessionsResponse,
    dependencies=[Depends(verify_admin_token)],
)
async def get_active_sessions():
    connected = [
        session.socket_client for session in session_manager.active_sessions.values()
        if session.socket_client and session.socket_client.socketio.connected
    ]
    return {
        "count": len(session_manager.active_sessions),
        "channels": list(session_manager.active_sessions),
        "connected": len(connected),
        "subscribed": {
            event: sum(event in client.subscribed_events for client in connected)
            for event in EVENT_TYPES
        },
        "pending": len(session_manager.pending_retries),
    }


@chat_router.get(
    "/close/session",
    summary="채팅 세션 연결 해제",
    response_model=MessageResponse,
    dependencies=[Depends(verify_admin_token)],
)
async def close_session(channel_id: str):
    session = session_manager.get_existing_session(channel_id)
    if not session and channel_id not in session_manager.pending_retries:
        raise HTTPException(status_code=404, detail="활성화된 세션이 없습니다.")

    await session_manager.remove_session(channel_id)

    return {"status": "success", "message": f"{channel_id} 세션이 종료되었습니다."}
