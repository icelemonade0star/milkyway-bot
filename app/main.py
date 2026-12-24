from fastapi import FastAPI
from fastapi import Request
from fastapi.staticfiles import StaticFiles

from app.api_docs import OPENAPI_TAGS, docs_router
from app.core.config import STATIC_DIR
from app.core.logger import setup_global_logging
from app.core.security_events import observe_http
from app.lifespan import lifespan
from app.exception_handlers import register_exception_handlers
from app.features.auth import router as auth_router
from app.features.chat import router as chat_router
from app.features.chat_overlay.router import overlay_router
from app.features.guide import router as guide_router
from app.features.dashboard.router import dashboard_router
from app.features.admin.router import admin_router
from app.features.operator.router import operator_router
from app.features.operator.tarot import tarot_router
from app.features.drawing_donation.router import drawing_router

setup_global_logging()

app = FastAPI(
    lifespan=lifespan,
    title="milkyway bot",
    version="1.4.0",
    docs_url=None,
    description="밀키웨이 봇 API 문서입니다.",
    openapi_tags=OPENAPI_TAGS,
)
register_exception_handlers(app)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(docs_router)
app.include_router(auth_router.auth_router)
app.include_router(chat_router.chat_router)
app.include_router(overlay_router)
app.include_router(guide_router.guide_router)
app.include_router(dashboard_router)
app.include_router(admin_router)
app.include_router(operator_router)
app.include_router(tarot_router)
app.include_router(drawing_router)


@app.middleware("http")
async def add_noindex_header_for_auth_routes(request: Request, call_next):
    response = await observe_http(request, call_next)
    if request.url.path.startswith("/operator"):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith(("/auth", "/operator")):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@app.get("/", tags=["status"], summary="서비스 정보 조회")
async def root():
    return {"status": "ok", "service": "milkyway-bot"}


@app.get("/health", tags=["status"], summary="API 서버 상태 확인")
async def health_check():
    return {"status": "healthy", "service": "milkywaybot"}
