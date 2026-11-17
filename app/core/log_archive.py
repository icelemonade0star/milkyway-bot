import asyncio
import gzip
import logging
import os
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.core.config import CHAT_LOG_BACKUP_RETENTION_DAYS
from app.core.logger import CHANNEL_LOG_NAME, CHANNEL_LOG_ROOT, rotate_channel_log

logger = logging.getLogger("ChannelLogArchive")
DAY_SECONDS = 24 * 60 * 60
BACKUP_NAME = re.compile(r"chat_client-\d{8}T\d{6}Z-[0-9a-f]{32}\.log(?P<gzip>\.gz)?")


def _compress_log(source: Path) -> None:
    backup = source.with_suffix(".log.gz")
    partial = backup.with_suffix(".gz.tmp")
    partial.unlink(missing_ok=True)
    try:
        with source.open("rb") as log, partial.open("xb") as output:
            with gzip.GzipFile(filename="", mode="wb", fileobj=output, compresslevel=3) as compressed:
                shutil.copyfileobj(log, compressed)
            output.flush()
            os.fsync(output.fileno())
        partial.replace(backup)
        if os.name == "posix":
            # 압축 파일의 이름까지 디스크에 반영한 뒤 원본을 삭제한다.
            archive_fd = os.open(backup.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(archive_fd)
            finally:
                os.close(archive_fd)
        source.unlink()
    finally:
        partial.unlink(missing_ok=True)
    logger.info("채널 로그 백업 완료: %s", backup)


def _archive_channel(channel_dir: Path, cutoff: float | None) -> None:
    archive_dir = channel_dir / "archive"
    if archive_dir.is_symlink():
        return

    active_log = channel_dir / CHANNEL_LOG_NAME
    if active_log.is_file(follow_symlinks=False) and active_log.stat().st_size:
        archive_dir.mkdir(exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        rotate_channel_log(active_log, archive_dir / f"chat_client-{stamp}-{uuid4().hex}.log")

    if not archive_dir.is_dir():
        return
    # 만료 백업을 먼저 정리해 압축 파일을 쓸 공간을 확보한다.
    for path in sorted(archive_dir.iterdir(), key=lambda path: path.suffix != ".gz"):
        match = BACKUP_NAME.fullmatch(path.name)
        if match is None or not path.is_file(follow_symlinks=False):
            continue
        try:
            if match.group("gzip") is None:
                _compress_log(path)
            elif cutoff is not None and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            logger.exception("채널 로그 백업 또는 정리 실패: %s", path)


def archive_channel_logs(
    log_root: Path = CHANNEL_LOG_ROOT,
    retention_days: int = CHAT_LOG_BACKUP_RETENTION_DAYS,
) -> None:
    log_root = log_root.absolute()
    if not log_root.is_dir():
        return
    cutoff = time.time() - retention_days * DAY_SECONDS if retention_days > 0 else None
    for channel_dir in log_root.iterdir():
        if not channel_dir.is_dir(follow_symlinks=False):
            continue
        try:
            _archive_channel(channel_dir, cutoff)
        except OSError:
            logger.exception("채널 로그 정리 실패: %s", channel_dir)


async def run_channel_log_archive(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(archive_channel_logs)
        except OSError:
            logger.exception("채널 로그 디렉터리 조회 실패")
        try:
            await asyncio.wait_for(stop.wait(), timeout=DAY_SECONDS)
        except TimeoutError:
            pass
