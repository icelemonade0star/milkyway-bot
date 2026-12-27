from app.core.logger import get_channel_logger


async def on_donation(channel_id: str, payload: dict):
    """후원 이벤트 진입점. 후속 기능에서 원본 필드를 그대로 사용할 수 있다."""
    logger = get_channel_logger(channel_id)
    # 후원자를 알아볼 수 있는 닉네임, 채널 ID, 금액, 메시지는 남기지 않는다.
    logger.info("후원 수신: donationType=%s", payload.get("donationType"))
    await _enqueue_drawing_donation(channel_id, payload, logger)


async def _enqueue_drawing_donation(channel_id: str, payload: dict, logger):
    """그림 전용 조기 반환을 분리해 다른 후원 처리에 영향을 주지 않는다."""
    from app.features.drawing_donation.service import DrawingDonationService, drawing_tags
    if not drawing_tags(payload.get("donationText")):
        return
    from app.core.database import get_session_factory
    factory = get_session_factory()
    if factory is None:
        logger.warning("그림 도네이션 처리 실패: DB 세션 팩토리 없음")
        return
    try:
        async with factory() as db:
            queue = await DrawingDonationService(db).enqueue_donation(channel_id, payload)
            if queue:
                logger.info("그림 도네이션 대기열 추가: id=%s", queue.id)
    except Exception as exc:
        # DB 오류 문구에는 저장하려던 닉네임과 금액이 포함될 수 있다.
        logger.error("그림 도네이션 처리 실패: %s", type(exc).__name__)


async def on_subscription(channel_id: str, payload: dict):
    """구독 이벤트 진입점. 구독 상품과 기간은 API 원본 값을 유지한다."""
    logger = get_channel_logger(channel_id)
    # 구독자를 알아볼 수 있는 닉네임, 채널 ID, 구독 개월 수는 남기지 않는다.
    logger.info("구독 수신: tierNo=%s", payload.get("tierNo"))
