import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.templating import Jinja2Templates
import pyvips
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core import config, security
from app.core.database import get_async_db
from app.features.operator.cards import ActivationRequest, CardEdit, activate_fronts, cards, change_card, image_path, list_cards, replace_image
from app.features.operator.deck import ASSETS, DECK, SUITS

templates = Jinja2Templates(directory=str(config.TEMPLATE_DIR))
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 4_000_000
upload_slot = asyncio.Lock()
# 한 번만 처리하는 원본을 변환 후 메모리 캐시에 남기지 않는다.
pyvips.cache_set_max(0)


def require_operator(request: Request) -> dict:
    session = security.verify_dashboard_session_token(
        request.cookies.get(security.DASHBOARD_SESSION_COOKIE), allow_operator_only=True,
    )
    if session["channel_id"] not in config.OPERATOR_CHANNEL_IDS:
        raise HTTPException(403, "운영자만 이용할 수 있습니다.")
    if request.method not in ("GET", "HEAD"):
        if request.headers.get("origin") != config.PUBLIC_SITE_URL or request.headers.get("x-operator-request") != "1":
            raise HTTPException(403, "운영자 화면에서 다시 시도하세요.")
    return session


operator_router = APIRouter(prefix="/operator", dependencies=[Depends(require_operator)], include_in_schema=False)
Database = Annotated[AsyncSession, Depends(get_async_db)]


def card_key(key: str) -> str:
    if key not in ASSETS:
        raise HTTPException(404, "카드를 찾을 수 없습니다.")
    return key


CardKey = Annotated[str, Depends(card_key)]


@operator_router.get("")
async def home(request: Request, db: Database, session: dict = Depends(require_operator)):
    items = await list_cards(db)
    return templates.TemplateResponse(request=request, name="operator.html", context={
        "session": session, "cards": [items[key] for key in DECK], "back": items["back"],
        "groups": {"major": "메이저", **SUITS},
    })


@operator_router.post("/tarot/activate")
async def activate(payload: ActivationRequest, db: Database):
    return await activate_fronts(db, payload.versions)


@operator_router.patch("/tarot/{key}")
async def edit(key: CardKey, payload: CardEdit, db: Database):
    if key == "back":
        return await change_card(db, key, payload.version, active=payload.active)
    return await change_card(db, key, **payload.model_dump())


@operator_router.get("/tarot/images/{key}")
async def read_image(key: CardKey, db: Database):
    image = await db.scalar(select(cards.c.image).where(cards.c.id == key))
    if image:
        try:
            content = await run_in_threadpool(image_path(image).read_bytes)
            return Response(content, media_type="image/webp")
        except FileNotFoundError:
            pass
    raise HTTPException(404, "등록된 이미지가 없습니다.")


def encode_card(data: bytearray) -> bytes:
    invalid = HTTPException(422, "읽을 수 없는 이미지입니다. PNG, JPEG, WebP 파일을 확인하세요.")
    try:
        # 자동 감지로 문서 형식까지 열지 않도록 허용한 디코더만 사용한다.
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            if data.find(b"acTL", 8, data.find(b"IDAT")) != -1:
                raise HTTPException(422, "움직이는 이미지는 등록할 수 없습니다.")
            source = pyvips.Image.pngload_buffer(bytes(data), fail_on="error")
        elif data.startswith(b"\xff\xd8\xff"):
            source = pyvips.Image.jpegload_buffer(bytes(data), fail_on="error")
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            source = pyvips.Image.webpload_buffer(bytes(data), fail_on="error")
        else:
            raise invalid
        animated = source.get_typeof("n-pages") and source.get("n-pages") != 1
        if source.width * source.height > MAX_PIXELS or source.width * 3 != source.height * 2 or animated:
            raise HTTPException(422, "세로형 2:3 비율, 400만 화소 이하의 정지 이미지를 선택하세요.")
        image = source.thumbnail_image(768, height=1152, size="down", no_rotate=True)
        return image.webpsave_buffer(Q=88, keep=0)
    except pyvips.Error as exc:
        raise invalid from exc


@operator_router.put("/tarot/images/{key}")
async def upload(request: Request, key: CardKey, db: Database, version: int = Query(ge=1, le=2147483647)):
    if upload_slot.locked():
        raise HTTPException(429, "다른 이미지를 처리하고 있어요. 잠시 뒤 다시 시도하세요.")
    async with upload_slot:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, "한 장당 최대 5 MiB까지 등록할 수 있습니다.")
            data.extend(chunk)
        webp = await run_in_threadpool(encode_card, data)
        return await replace_image(db, key, version, webp)
