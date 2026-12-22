import asyncio
from io import BytesIO
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.templating import Jinja2Templates
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core import config, security
from app.core.database import get_async_db
from app.features.operator.cards import CardEdit, cards, change_card, image_path, list_cards, replace_image
from app.features.operator.deck import DECK, SUITS

templates = Jinja2Templates(directory=str(config.TEMPLATE_DIR))
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 4_000_000
upload_slot = asyncio.Lock()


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
    if key not in DECK:
        raise HTTPException(404, "카드를 찾을 수 없습니다.")
    return key


CardKey = Annotated[str, Depends(card_key)]


@operator_router.get("")
async def home(request: Request, db: Database, session: dict = Depends(require_operator)):
    items = await list_cards(db)
    return templates.TemplateResponse(request=request, name="operator.html", context={
        "session": session, "cards": items, "groups": {"major": "메이저", **SUITS},
    })


@operator_router.patch("/tarot/{key}")
async def edit(key: CardKey, payload: CardEdit, db: Database):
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
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
            width, height = source.size
            if width * height > MAX_PIXELS or width * 3 != height * 2 or getattr(source, "is_animated", False):
                raise HTTPException(422, "세로형 2:3 비율, 400만 화소 이하의 정지 이미지를 선택하세요.")
            source.thumbnail((768, 1152), Image.Resampling.LANCZOS)
            output = BytesIO()
            clean = source.convert("RGBA")
            clean.info.clear()
            clean.save(output, format="WEBP", quality=88)
            return output.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "읽을 수 없는 이미지입니다. PNG, JPEG, WebP 파일을 확인하세요.") from exc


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
