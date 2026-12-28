"""배포 중 두 api가 동시에 채팅에 응답하지 않도록 하나만 활성화한다."""
import asyncio
import logging
import sys
from pathlib import Path
from typing import IO

from app.core.logger import CHANNEL_LOG_ROOT

logger = logging.getLogger("Standby")
# 모든 api 컨테이너가 공유하는 폴더에 둔다. 잠금은 프로세스가 끝나면 커널이 푼다.
LOCK_PATH = CHANNEL_LOG_ROOT / ".api.lock"
# scripts/deploy.sh가 이 파일로 교대할 준비가 됐는지 확인한다.
READY_PATH = Path("/tmp/api-standby-ready")
POLL_SECONDS = 0.2


async def wait_until_active() -> IO[bytes] | None:
    """기존 api가 종료될 때까지 기다린다. 반환한 파일을 닫으면 역할을 내려놓는다."""
    if sys.platform == "win32":
        return None  # 로컬 개발에서는 api를 하나만 실행한다.
    import fcntl

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = LOCK_PATH.open("ab")
    waiting = False
    try:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not waiting:
                    waiting = True
                    READY_PATH.touch()
                    logger.info("기존 api가 종료되기를 기다리는 중")
                await asyncio.sleep(POLL_SECONDS)
    except BaseException:
        lock.close()
        raise
    if waiting:
        READY_PATH.unlink(missing_ok=True)
        logger.info("기존 api 종료 확인, 채팅 연결 시작")
    return lock
