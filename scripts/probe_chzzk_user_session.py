"""테스트 앱 유저 소켓 검사. --subscriptions로 이벤트 구독 승인까지 확인한다."""

import argparse
import asyncio
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import aiohttp
import httpx
import socketio
from aiohttp import web
from dotenv import dotenv_values

PORT = 18765
REDIRECT = f"http://localhost:{PORT}/auth/callback"
OPEN_API = "https://openapi.chzzk.naver.com"
LOGIN = "https://chzzk.naver.com/account-interlock"
EVENTS = ("CHAT", "DONATION", "SUBSCRIPTION")


class ProbeError(Exception):
    """출력해도 안전한 오류만 전달한다."""


async def login(client_id: str) -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    result = asyncio.get_running_loop().create_future()

    async def start(request: web.Request) -> web.Response:
        if request.host != f"localhost:{PORT}":
            raise web.HTTPBadRequest()
        query = urlencode(dict(response_type="code", clientId=client_id,
                                redirectUri=REDIRECT, state=state))
        response = web.HTTPFound(f"{LOGIN}?{query}")
        response.set_cookie("probe_state", state, httponly=True, samesite="Lax", max_age=300)
        return response

    async def callback(request: web.Request) -> web.Response:
        if (request.host != f"localhost:{PORT}" or result.done()
                or request.cookies.get("probe_state") != state
                or request.query.get("state") != state):
            raise web.HTTPBadRequest(text="인증 상태가 일치하지 않습니다.")
        code = request.query.get("code")
        if not code:
            result.set_exception(ProbeError("로그인 취소 또는 인증 코드 발급 실패"))
            raise web.HTTPBadRequest(text="인증 코드가 없습니다.")
        result.set_result((code, state))
        response = web.Response(text="인증 코드를 받았습니다. 이 창을 닫아도 됩니다. 소켓 결과는 실행 화면에서 확인하세요.",
                                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        response.del_cookie("probe_state")
        return response

    app = web.Application()
    app.router.add_get("/", start, allow_head=False)
    app.router.add_get("/auth/callback", callback, allow_head=False)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
        print(f"5분 안에 http://localhost:{PORT}/ 에서 테스트 계정으로 로그인하세요.", flush=True)
        return await asyncio.wait_for(result, 300)
    finally:
        await runner.cleanup()


def content_field(response: httpx.Response, field: str, stage: str) -> str:
    if response.status_code != 200:
        raise ProbeError(f"{stage} 실패 (HTTP {response.status_code})")
    payload = response.json()
    content = payload.get("content") if isinstance(payload, dict) else None
    value = content.get(field) if isinstance(content, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ProbeError(f"{stage} 실패 ({field} 누락)")
    return value


async def user_socket_url(http: httpx.AsyncClient, client_id: str, secret: str,
                          code: str, state: str) -> str:
    response = await http.post("/auth/v1/token", json={
        "grantType": "authorization_code", "clientId": client_id, "clientSecret": secret,
        "code": code, "state": state, "redirectUri": REDIRECT,
    })
    token = content_field(response, "accessToken", "OAuth 토큰 발급")
    http.headers["Authorization"] = f"Bearer {token}"
    response = await http.get("/open/v1/sessions/auth")
    url = content_field(response, "url", "유저 세션 발급")
    parsed = urlsplit(url)
    if parsed.scheme not in {"https", "wss"} or not parsed.hostname:
        raise ProbeError("유저 세션 URL 형식 오류")
    return url


async def verify_socket(url: str, api: httpx.AsyncClient | None = None) -> None:
    connected: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    signals: dict[str, asyncio.Future[str]] = {}
    channel_id: str | None = None

    async def system(message):
        nonlocal channel_id
        if isinstance(message, (str, bytes)):
            try:
                message = json.loads(message)
            except ValueError:
                return
        if not isinstance(message, dict):
            return
        data = message.get("data")
        if not isinstance(data, dict):
            return
        kind = message.get("type")
        if kind == "connected":
            key = data.get("sessionKey")
            if isinstance(key, str) and key.strip() and not connected.done():
                connected.set_result(key)
            return
        event, channel = data.get("eventType"), data.get("channelId")
        if not isinstance(event, str) or not isinstance(channel, str) or not channel.strip():
            return
        signal = signals.get(event)
        if signal is None or signal.done() or kind not in ("subscribed", "revoked", "unsubscribed"):
            return
        if channel_id is None:
            channel_id = channel
        signal.set_result(kind if channel == channel_id else "다른 채널 응답")

    async with aiohttp.ClientSession() as http:
        client = socketio.AsyncClient(reconnection=False, http_session=http)
        client.on("SYSTEM", handler=system)
        try:
            await asyncio.wait_for(client.connect(url, transports=["websocket"]), 10)
            key = await asyncio.wait_for(connected, 5)
            print("Socket.IO 연결 및 sessionKey 수신 확인", flush=True)
            if api is None:
                return
            failures = []
            for event in EVENTS:
                signal: asyncio.Future[str] = asyncio.get_running_loop().create_future()
                signals[event] = signal
                try:
                    response = await api.post(
                        f"/open/v1/sessions/events/subscribe/{event.lower()}",
                        params={"sessionKey": key},
                        headers={"Content-Type": "application/json"},
                    )
                    if response.status_code != 200:
                        result = f"HTTP {response.status_code}"
                    else:
                        result = await asyncio.wait_for(signal, 5)
                except TimeoutError:
                    result = "SYSTEM 응답 시간 초과"
                except httpx.HTTPError:
                    result = "구독 요청 통신 실패"
                finally:
                    signals.pop(event)
                print(f"{event} 구독 확인 결과: {result}", flush=True)
                if result != "subscribed":
                    failures.append(event)
            if failures:
                raise ProbeError("구독 미확인: " + ", ".join(failures))
        finally:
            if client.connected:
                await asyncio.wait_for(client.disconnect(), 5)


async def run(client_id: str, secret: str, subscriptions: bool) -> None:
    code, state = await login(client_id)
    async with httpx.AsyncClient(base_url=OPEN_API, timeout=10, trust_env=False) as http:
        url = await user_socket_url(http, client_id, secret, code, state)
        print("유저 세션 URL 발급 성공", flush=True)
        await verify_socket(url, http if subscriptions else None)
    print("검사 완료 및 연결 종료.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subscriptions", action="store_true")
    args = parser.parse_args()
    # 라이브러리 예외와 디버그 로그에 인증 URL이 포함될 수 있다.
    logging.disable(logging.CRITICAL)
    env = dotenv_values(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
    client_id = os.getenv("CHZZK_TEST_CLIENT_ID") or env.get("CHZZK_TEST_CLIENT_ID")
    secret = os.getenv("CHZZK_TEST_CLIENT_SECRET") or env.get("CHZZK_TEST_CLIENT_SECRET")
    if not client_id or not secret:
        print("테스트 앱의 CHZZK_TEST_CLIENT_ID와 CHZZK_TEST_CLIENT_SECRET이 필요합니다.")
        return 2
    try:
        asyncio.run(run(client_id, secret, args.subscriptions))
    except ProbeError as exc:
        print(exc)
    except Exception as exc:
        print(f"연결 검사 실패 ({type(exc).__name__})")
    else:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
