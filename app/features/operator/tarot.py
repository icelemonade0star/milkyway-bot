"""공개 테이블은 활성화된 카드의 표시 정보만 전달한다. 추첨 상태는 브라우저에 둔다."""
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.core import config
from app.features.operator.cards import cards, image_path
from app.features.operator.deck import ASSETS, DECK
from app.features.operator.router import Database

tarot_router = APIRouter(prefix="/tarot", include_in_schema=False)
templates = Jinja2Templates(directory=str(config.TEMPLATE_DIR))
HEADERS = {
    "Cache-Control": "private, no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}

# 뒷면의 공개 설정을 끄면 기존 탭의 앞면 요청도 차단한다.
back = cards.alias("deck_back")
published = select(back.c.id).where(
    back.c.id == "back", back.c.active, back.c.image.is_not(None),
).exists()
visible = (cards.c.active, cards.c.image.is_not(None), published)


@tarot_router.get("")
async def table(request: Request, db: Database):
    items = {}
    if config.OPERATOR_CHANNEL_IDS:
        rows = await db.execute(select(cards.c.id, cards.c.name, cards.c.english, cards.c.version).where(*visible))
        items = {row.id: dict(row) for row in rows.mappings() if row.id in ASSETS}
    return templates.TemplateResponse(
        request=request, name="tarot.html", headers=HEADERS,
        context={"deck": [items[key] for key in DECK if key in items], "back": items.get("back")},
    )


@tarot_router.get("/art/{key}/{version}")
async def artwork(request: Request, key: str, version: int, db: Database):
    missing = HTTPException(404, "사용 가능한 이미지가 없습니다.")
    # 일반 링크와 외부 사이트의 이미지 삽입을 막는다. 인증 수단은 아니다.
    if (not config.OPERATOR_CHANNEL_IDS or key not in ASSETS or not 0 < version <= 2147483647
            or request.headers.get("x-tarot-table") != "1"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        raise missing
    image = await db.scalar(select(cards.c.image).where(
        *visible, cards.c.id == key, cards.c.version == version,
    ))
    if not image:
        raise missing
    try:
        data = await run_in_threadpool(image_path(image).read_bytes)
    except FileNotFoundError:
        raise missing from None
    return Response(data, media_type="image/webp", headers=HEADERS)
