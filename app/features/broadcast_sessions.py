"""방송이 튕겨 다시 켜져도 하나의 방송으로 출석을 계산하기 위한 규칙."""

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import models

RESTART_WINDOW = timedelta(hours=1)
# 종료 확인은 폴링으로 이루어져 새 방송의 시작 시각보다 조금 늦게 기록될 수 있다.
DETECTION_DELAY = timedelta(minutes=2)
# 한 방송 안에서 다시 켠 횟수와 직전 방송까지 찾기에 충분한 개수
SESSION_LOOKBACK = 30


def broadcast_starts(sessions: Sequence[tuple[datetime, datetime | None]]) -> list[datetime]:
    """최신순 (시작, 종료) 목록에서 재시작을 묶고, 각 방송의 첫 시작 시각을 최신순으로 반환한다."""
    starts: list[datetime] = []
    for opened_at, closed_at in sessions:
        restarted = bool(starts) and closed_at is not None and (
            -DETECTION_DELAY <= starts[-1] - closed_at <= RESTART_WINDOW
        )
        if restarted:
            starts[-1] = opened_at
        else:
            starts.append(opened_at)
    return starts


async def close_replaced_sessions(
    db: AsyncSession, current: models.V2StreamSession, live_state: models.V2ChannelLiveState | None,
) -> None:
    """새 방송으로 대체된 세션을 닫는다. live_state는 새 방송으로 갱신하기 전 값이어야 한다."""
    closed_at = datetime.now(timezone.utc)
    if live_state and live_state.status == "OPEN" and live_state.last_checked_at:
        # 감지한 시각을 쓰면 봇이 오래 멈췄을 때도 바로 다시 켠 방송처럼 보인다.
        closed_at = min(live_state.last_checked_at, current.opened_at)
    replaced = (await db.execute(
        select(models.V2StreamSession).where(
            models.V2StreamSession.channel_id == current.channel_id,
            models.V2StreamSession.closed_at.is_(None),
            models.V2StreamSession.opened_at < current.opened_at,
        )
    )).scalars().all()
    for session in replaced:
        session.closed_at = max(closed_at, session.opened_at)
