import httpx
import asyncio
import random

import app.core.config as config
import app.features.chat.clients.chat_client as chat_client
from app.features.auth.service import AuthService
from app.core.database import get_session_factory
from app.core.logger import get_logger
from app.platforms.constants import PLATFORM_CHZZK

logger = get_logger("ChzzkSessions")

# 모듈 레벨 싱글톤 — 채널 수만큼 커넥션 풀이 생기는 문제 방지
# base_url은 모든 인스턴스가 동일한 config.OPENAPI_BASE를 사용하므로 공유 가능
_client = httpx.AsyncClient(base_url=config.OPENAPI_BASE, timeout=10.0)


class ChzzkSessions:
    platform = PLATFORM_CHZZK

    def __init__(self, channel_id: str):
        self.channel_id = channel_id
        self.channel_name = None
        self.access_token = None
        self.socket_url = None
        self.session_key = None
        self.socket_client = None
        self._subscription_lock = asyncio.Lock()

    async def _ensure_auth(self, force_refresh=False):

        # 이미 토큰이 있고, 강제 갱신이 아니면 패스
        if self.access_token and not force_refresh:
            return
        

        factory = get_session_factory()
        if not factory:
            raise Exception("DB 세션 팩토리가 초기화되지 않았습니다.")

        async with factory() as db:
            auth_service = AuthService(db)
            auth_data = await auth_service.get_auth_token_by_id(self.platform, self.channel_id)

            if not auth_data or not auth_data.access_token:
                raise Exception(f"토큰을 찾을 수 없습니다: {self.channel_id}")

            # DB에서 꺼내온 토큰을 그대로 메모리에 적재 (만료 여부는 API 호출 시 401 에러로 판단)
            self.access_token = auth_data.access_token

            self.channel_name = auth_data.channel_name
            logger.info(f"🔑 [{self.channel_id}] 인증 정보 로드 완료")

    async def _refresh_token(self):
        """401 에러 발생 시 토큰을 갱신하고 메모리에 반영합니다."""
        logger.warning(f"🔄 [{self.channel_id}] API 401 응답 감지. 토큰 갱신 시도...")
        
        # 순환 참조 방지를 위해 함수 내부에서 import
        from app.platforms.chzzk.auth import ChzzkAuthProvider
        
        factory = get_session_factory()
        if not factory:
            logger.error("⚠️ DB 세션 팩토리가 없습니다.")
            return False

        async with factory() as db:
            auth_service = AuthService(db)
            chzzk_auth = ChzzkAuthProvider(auth_service)
            new_token, status_code = await chzzk_auth.refresh_access_token(self.channel_id, rejected_token=self.access_token)

        if new_token:
            self.access_token = new_token
            logger.info(f"✅ [{self.channel_id}] 토큰 갱신 및 메모리 업데이트 완료")
            return True

        logger.error(f"❌ [{self.channel_id}] 토큰 갱신 실패 (status={status_code})")

        return False

    async def _user_request(self, method: str, uri: str, **kwargs) -> httpx.Response:
        await self._ensure_auth()
        token = self.access_token
        if not token:
            raise RuntimeError("채널 인증 정보가 없습니다.")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        response = await _client.request(method, uri, headers=headers, **kwargs)
        if response.status_code != 401:
            return response
        if self.access_token == token and not await self._refresh_token():
            return response
        headers["Authorization"] = f"Bearer {self.access_token}"
        return await _client.request(method, uri, headers=headers, **kwargs)

    async def create_socket_url(self):
        self.socket_url = None
        response = await self._user_request("GET", "/open/v1/sessions/auth")
        if response.status_code != 200:
            logger.warning("치지직 사용자 세션 발급 실패: HTTP %s", response.status_code)
            return
        data = response.json()
        content = data.get("content") if isinstance(data, dict) else None
        url = content.get("url") if isinstance(content, dict) else None
        if isinstance(url, str) and url.strip():
            self.socket_url = url

    async def create_session(self):
        await self.create_socket_url()
        if not self.socket_url:
            return

        # 세션 키 수신을 대기할 Future 객체 생성
        session_key_future = asyncio.Future()
        
        # 클라이언트에 Future 전달
        self.socket_client = chat_client.ChzzkChatClient(
            self.channel_name, self.channel_id, session_key_future,
            on_reconnect=self._on_reconnect,
        )

        # 소켓 연결
        await self.socket_client.connect(self.socket_url)
        
        try:
            # Future가 완료될 때까지 최대 5초 대기 (Polling 제거)
            self.session_key = await asyncio.wait_for(session_key_future, timeout=5.0)
            logger.info("세션 키 확인 완료")
            return self.session_key
        except asyncio.TimeoutError:
            logger.warning("⚠️ 세션 키 확인 실패: 타임아웃")
            await self.socket_client.disconnect()
            self.socket_client = None
            return None
    
    async def subscribe_chat(self):
        return await self._subscribe_event("CHAT")

    async def subscribe_donation(self):
        return await self._subscribe_event("DONATION")

    async def subscribe_subscription(self):
        return await self._subscribe_event("SUBSCRIPTION")

    async def _subscribe_event(self, event: str) -> bool:
        client = self.socket_client
        if not self.session_key or not client:
            logger.error("[%s] 이벤트 구독 실패: 세션 키 또는 소켓 없음, eventType=%s", self.channel_id, event)
            return False
        if event in client.denied_events:
            return False
        if event in client.subscribed_events:
            return True

        session_key = self.session_key
        params = {"sessionKey": session_key}
        uri = f"/open/v1/sessions/events/subscribe/{event.lower()}"
        client.prepare_subscription(event)

        try:
            response = await self._user_request("POST", uri, params=params)
        except httpx.HTTPError as exc:
            logger.warning("[%s] 이벤트 구독 요청 오류: eventType=%s, 오류=%s", self.channel_id, event, type(exc).__name__)
            return False

        if self.session_key != session_key or client.session_key != session_key:
            return False
        if response.status_code == 403:
            client.denied_events.add(event)
            client.subscribed_events.discard(event)
            logger.warning(
                "[%s] 이벤트 구독 권한 부족: eventType=%s, HTTP 403, 앱 권한 확인 및 재인증 필요",
                self.channel_id, event,
            )
            return False
        if response.status_code != 200:
            logger.warning("[%s] 이벤트 구독 실패: eventType=%s, HTTP %s", self.channel_id, event, response.status_code)
            return False
        if not await client.wait_for_subscription(event):
            logger.warning("[%s] 이벤트 구독 확인 실패: eventType=%s, SYSTEM 구독 완료 메시지 없음", self.channel_id, event)
            return False
        return self.session_key == session_key and client.session_key == session_key

    async def subscribe_events(self) -> dict[str, bool]:
        """채팅은 필수로, 후원과 구독은 각각 실패해도 다른 이벤트를 유지한다."""
        async with self._subscription_lock:
            results = {}
            for event in chat_client.EVENT_TYPES:
                try:
                    results[event] = await self._subscribe_event(event)
                except Exception as exc:
                    logger.warning("[%s] 이벤트 구독 처리 오류: eventType=%s, 오류=%s", self.channel_id, event, type(exc).__name__)
                    results[event] = False
            return results

    async def _on_reconnect(self, session_key: str):
        self.session_key = session_key
        logger.info("[%s] 재연결 후 이벤트 구독 복구 시작", self.channel_id)
        await self.subscribe_events()
    
    async def send_notice(self, message: str):
        message = message.strip()
        if not message:
            return False

        response = await self._user_request("POST", "/open/v1/chats/notice", json={"message": message})
        if response.status_code == 200:
            logger.info(f"✅ [{self.channel_id}] 채팅 공지 등록 성공")
            return True
        else:
            logger.error(f"❌ [{self.channel_id}] 채팅 공지 등록 실패: {response.status_code}")
            return False

    async def send_chat(self, message: str):
        message = message.strip()
        if not message:
            return False

        # 파이프(|)로 구분된 메시지 처리 (랜덤 발송)
        if '|' in message:
            options = [m.strip() for m in message.split('|') if m.strip()]
            if options:
                message = random.choice(options)

        message = message.strip()
        if not message:
            return False

        # 300자 초과 시 자르고 ... 붙이기
        if len(message) > 300:
            message = message[:297] + "..."
            
        # 100자 단위로 분할 (최대 3개)
        chunks = [message[i:i+100] for i in range(0, len(message), 100)]

        uri = "/open/v1/chats/send"

        success_all = True
        for chunk in chunks:
            data = {"message": chunk}

            # 채팅창 순서 꼬임 방지를 위한 전송 딜레이
            if config.CHAT_DELAY > 0:
                await asyncio.sleep(config.CHAT_DELAY)

            response = await self._user_request("POST", uri, json=data)
            if response.status_code == 200:
                logger.info("채팅 전송 성공")
            else:
                logger.error(f"❌ 채팅 전송 실패: {response.status_code}")
                success_all = False
                
        return success_all
        
