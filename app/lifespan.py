import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import config
from app.core.database import create_db_engine
from app.core.readiness import load_active_channels
from app.features.operator.cards import initialize_deck
import app.core.database as db_module
from app.core.log_archive import run_channel_log_archive
from app.core.standby import wait_until_active
from app.core.tunnel import ParamikoTunnel
from app.features.chat.session_manager import session_manager
from app.features.chat_overlay.overlay_manager import overlay_manager
from app.features.chat.session_watchdog import SessionWatchdog
from app.features.discord_bot.main import bot, discord_token, start_discord_bot
from app.features.attendance_cleanup import AttendanceCleanup
from app.features.live_state_poller import LiveStatePoller
from app.features.drawing_donation.cleanup import DrawingDonationCleanup
from app.features.youtube_notifications.poller import YouTubeNotificationPoller

@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- STARTUP ---
    print("🚀 서버 시작")

    tunnel = ParamikoTunnel()

    # DB 엔진 및 세션 팩토리 초기화
    engine = create_db_engine(tunnel.local_port)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False
    )
    
    # 전역 및 앱 상태 주입
    db_module.AsyncSessionLocal = session_factory
    app.state.SessionLocal = session_factory
    app.state.db_pool = engine.pool

    # DB 연결을 먼저 확인해 교대한 뒤의 대기를 줄인다. 채널 목록은 교대 후 다시 읽는다.
    await load_active_channels(session_factory)
    active_lock = await wait_until_active()
    channel_ids = await load_active_channels(session_factory)
    if config.OPERATOR_CHANNEL_IDS:
        try:
            await initialize_deck(engine)
        except Exception as exc:
            # 선택 기능의 스키마 오류로 기존 채팅 봇까지 중단하지 않는다.
            print(f"타로카드 초기화 실패 ({type(exc).__name__})")

    await session_manager.restore_sessions(channel_ids)
    
    # Live state polling 백그라운드 실행
    live_state_poller = LiveStatePoller(session_factory)
    live_state_task = asyncio.create_task(live_state_poller.run())

    # 채팅 세션 워치독 백그라운드 실행 (끊긴 세션 자동 재생성)
    session_watchdog = SessionWatchdog()
    session_watchdog_task = asyncio.create_task(session_watchdog.run())

    # 만료된 그림과 연결된 재생 대기열 정리 (즉시 한 번 실행한 뒤 주기적으로 반복)
    drawing_cleanup = DrawingDonationCleanup(session_factory)
    drawing_cleanup_task = asyncio.create_task(drawing_cleanup.run())

    # 1년 넘게 출석하지 않은 시청자의 기록 정리 (즉시 한 번 실행한 뒤 하루마다 반복)
    attendance_cleanup_task = asyncio.create_task(AttendanceCleanup(session_factory).run())

    # 디스코드 봇 백그라운드 실행
    discord_task = None
    if discord_token:
        print("🤖 디스코드 봇 시작")
        discord_task = asyncio.create_task(start_discord_bot(discord_token))
    else:
        print("⚠️ DISCORD_TOKEN이 없어 디스코드 봇을 시작하지 않습니다.")

    youtube_task = None
    if discord_token and config.YOUTUBE_API_KEY:
        youtube_task = asyncio.create_task(YouTubeNotificationPoller(session_factory).run())

    log_archive_stop = asyncio.Event()
    log_archive_task = asyncio.create_task(run_channel_log_archive(log_archive_stop))
    try:
        yield
    finally:
        log_archive_stop.set()
        await log_archive_task
    
    # --- SHUTDOWN ---
    print("🔒 리소스 정리 시작")
    drawing_cleanup.stop()
    drawing_cleanup_task.cancel()
    try:
        await drawing_cleanup_task
    except asyncio.CancelledError:
        pass
    attendance_cleanup_task.cancel()
    try:
        await attendance_cleanup_task
    except asyncio.CancelledError:
        pass
    live_state_poller.stop()
    live_state_task.cancel()
    try:
        await live_state_task
    except asyncio.CancelledError:
        pass

    session_watchdog.stop()
    session_watchdog_task.cancel()
    try:
        await session_watchdog_task
    except asyncio.CancelledError:
        pass

    if youtube_task:
        youtube_task.cancel()
        try:
            await youtube_task
        except asyncio.CancelledError:
            pass

    if discord_task:
        await bot.close()
        discord_task.cancel()
        try:
            await discord_task
        except asyncio.CancelledError:
            pass
    await session_manager.close_all()
    await overlay_manager.close_all()
    await engine.dispose()
    tunnel.stop()
    if active_lock:
        active_lock.close()
    print("✅ 모든 연결 정상 종료")
