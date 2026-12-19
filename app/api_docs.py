from fastapi import APIRouter, Request
from fastapi.openapi.docs import get_swagger_ui_oauth2_redirect_html
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.core.config import TEMPLATE_DIR


OPENAPI_TAGS = [
    {"name": "auth", "description": "연결된 채널 조회와 치지직 토큰 갱신"},
    {"name": "chat", "description": "채팅 전송과 채널별 채팅 세션 관리"},
    {"name": "admin", "description": "방송 상태 조회와 인사말 캐시 관리"},
    {"name": "status", "description": "서비스 정보와 API 서버 상태"},
    {"name": "auth:chzzk", "description": "치지직 계정 연결"},
    {"name": "dashboard", "description": "채널 명령어, 인사말, 오버레이 설정"},
    {"name": "chat-overlay", "description": "채팅과 타이머 오버레이"},
    {"name": "drawing-donation", "description": "그림 도네이션과 방송 재생"},
    {"name": "guide", "description": "사용 가이드와 사이트 메타데이터"},
]

docs_router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


@docs_router.get("/api/swagger", response_class=HTMLResponse)
async def swagger_ui(request: Request):
    return templates.TemplateResponse(request=request, name="swagger.html")


@docs_router.get("/docs/oauth2-redirect", response_class=HTMLResponse)
async def swagger_ui_redirect():
    return get_swagger_ui_oauth2_redirect_html()
