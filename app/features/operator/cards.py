"""전 채널에서 공유하는 덱. 파일명은 서버에서만 생성한다."""
from pathlib import Path
from uuid import uuid4
import logging

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import Boolean, Column, Integer, String, Table, Text, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core import config
from app.db.models import Base
from app.features.operator.deck import DECK

logger = logging.getLogger(__name__)

cards = Table(
    "tarot_cards", Base.metadata,
    Column("id", String(24), primary_key=True),
    Column("name", String(64), nullable=False),
    Column("english", String(100), nullable=False),
    Column("upright", Text, nullable=False, server_default=""),
    Column("reversed", Text, nullable=False, server_default=""),
    Column("active", Boolean, nullable=False, server_default="false"),
    Column("image", String(32)),
    Column("version", Integer, nullable=False, server_default="1"),
)


class CardEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    english: str = Field(min_length=1, max_length=100)
    upright: str = Field(max_length=2000)
    reversed: str = Field(max_length=2000)
    active: StrictBool
    version: int = Field(ge=1, le=2147483647)


async def initialize_deck(engine: AsyncEngine) -> None:
    defaults = [{"id": key, "name": ko, "english": en} for key, (ko, en) in DECK.items()]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: cards.create(sync, checkfirst=True))
        await conn.execute(insert(cards).on_conflict_do_nothing(index_elements=["id"]), defaults)


def image_path(image: str) -> Path:
    if len(image) != 32 or not image.isalnum():
        raise HTTPException(404, "이미지를 찾을 수 없습니다.")
    return config.TAROT_DIR / f"{image}.webp"


async def list_cards(db: AsyncSession) -> list[dict]:
    rows = (await db.execute(select(cards))).mappings()
    indexed = {row["id"]: dict(row) for row in rows}
    return [indexed[key] for key in DECK]


async def change_card(db: AsyncSession, key: str, version: int, **values) -> dict:
    statement = (update(cards).where(cards.c.id == key, cards.c.version == version)
                 .values(**values, version=cards.c.version + 1).returning(cards))
    row = (await db.execute(statement)).mappings().one_or_none()
    if row is None:
        raise HTTPException(409, "다른 변경이 있어요. 새로고침 후 다시 시도하세요.")
    await db.commit()
    return dict(row)


async def replace_image(db: AsyncSession, key: str, version: int, webp: bytes) -> dict:
    # 매번 새 경로에 완전히 기록하고 DB를 바꾼 뒤에만 이전 파일을 정리한다.
    old = (await db.execute(select(cards.c.image).where(
        cards.c.id == key, cards.c.version == version,
    ))).one_or_none()
    if old is None:
        raise HTTPException(409, "다른 변경이 있어요. 새로고침 후 다시 시도하세요.")
    image = uuid4().hex
    path = image_path(image)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        await run_in_threadpool(path.write_bytes, webp)
        row = await change_card(db, key, version, image=image)
    except (OSError, HTTPException):
        path.unlink(missing_ok=True)
        raise
    if old.image:
        try:
            image_path(old.image).unlink(missing_ok=True)
        except OSError:
            logger.warning("타로 이전 이미지 정리 실패 (카드 %s)", key)
    return row
