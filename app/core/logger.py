import logging
import sys
from pathlib import Path
from threading import Lock

# 공통 로그 포맷 정의
LOG_FORMAT = "%(asctime)s - [%(name)s] - %(levelname)s - %(message)s"
CHANNEL_LOG_ROOT = Path("logs")
CHANNEL_LOG_NAME = "chat_client.log"
_channel_logger_lock = Lock()


class _ChannelLogHandler(logging.FileHandler):
    def rotate(self, destination: Path) -> None:
        self.acquire()
        try:
            if self.stream is not None:
                try:
                    self.stream.close()
                finally:
                    self.stream = None
            Path(self.baseFilename).rename(destination)
        finally:
            self.release()


def setup_global_logging():
    """앱 전역 로깅 설정 (Main 진입점에서 호출 권장)"""
    # 이벤트 구독 URL의 sessionKey가 요청 로그에 남지 않도록 한다.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.basicConfig(
        level=logging.INFO,
        format=LOG_FORMAT,
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )


def get_logger(name: str):
    """일반 모듈용 표준 로거"""
    return logging.getLogger(name)


def get_channel_logger(channel_name: str) -> logging.Logger:
    """채팅 클라이언트 로그를 logs/{channel_name}/chat_client.log에 기록한다."""
    with _channel_logger_lock:
        logger = logging.getLogger(f"Chzzk.{channel_name}")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        if not logger.handlers:
            log_dir = CHANNEL_LOG_ROOT / channel_name
            log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = _ChannelLogHandler(log_dir / CHANNEL_LOG_NAME, encoding="utf-8")
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
            logger.addHandler(file_handler)
    return logger


def rotate_channel_log(source: Path, destination: Path) -> None:
    # 핸들러가 없는 채널의 로그도 같은 경로 규칙으로 백업한다.
    with _channel_logger_lock:
        logger = logging.getLogger(f"Chzzk.{source.parent.name}")
        for handler in logger.handlers:
            if isinstance(handler, _ChannelLogHandler) and Path(handler.baseFilename) == source:
                handler.rotate(destination)
                return
        source.rename(destination)
