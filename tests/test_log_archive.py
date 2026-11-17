import gzip
import os
import time
from pathlib import Path
from typing import BinaryIO

import pytest

from app.core import log_archive, logger


def test_archives_existing_logs_while_channel_logger_can_keep_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(logger, "CHANNEL_LOG_ROOT", tmp_path)
    channel_logger = logger.get_channel_logger("active-archive-test")
    active_log = tmp_path / "active-archive-test" / "chat_client.log"
    inactive_log = tmp_path / "inactive" / "chat_client.log"
    inactive_log.parent.mkdir()
    inactive_log.write_bytes("이전 서버 로그\n".encode("utf-8"))

    try:
        channel_logger.info("백업 전 채팅")
        active_content = active_log.read_bytes()

        log_archive.archive_channel_logs(tmp_path)
        channel_logger.info("백업 후 채팅")

        for log, expected in (
            (active_log, active_content),
            (inactive_log, "이전 서버 로그\n".encode("utf-8")),
        ):
            backup, = (log.parent / "archive").iterdir()
            assert backup.name.endswith(".log.gz")
            assert gzip.decompress(backup.read_bytes()) == expected
        assert "백업 후 채팅" in active_log.read_text(encoding="utf-8")
        assert "백업 전 채팅" not in active_log.read_text(encoding="utf-8")
        assert not inactive_log.exists()
    finally:
        for handler in list(channel_logger.handlers):
            channel_logger.removeHandler(handler)
            handler.close()


def test_failed_compression_keeps_source_for_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    active_log = tmp_path / "inactive" / "chat_client.log"
    active_log.parent.mkdir()
    content = "백업할 채팅 로그\n".encode("utf-8")
    active_log.write_bytes(content)

    def fail_after_writing(_source: BinaryIO, output: gzip.GzipFile) -> None:
        output.write(content[:5])
        raise OSError("디스크 공간 부족")

    with monkeypatch.context() as patch:
        patch.setattr(log_archive.shutil, "copyfileobj", fail_after_writing)
        log_archive.archive_channel_logs(tmp_path)

    archive_dir = active_log.parent / "archive"
    pending, = archive_dir.iterdir()
    assert pending.suffix == ".log"
    assert pending.read_bytes() == content

    log_archive.archive_channel_logs(tmp_path)

    backup, = archive_dir.iterdir()
    assert gzip.decompress(backup.read_bytes()) == content


def test_prunes_only_expired_managed_backups(tmp_path: Path):
    active_log = tmp_path / "inactive" / "chat_client.log"
    active_log.parent.mkdir()
    active_log.write_bytes(b"first log\n")
    log_archive.archive_channel_logs(tmp_path)
    archive_dir = active_log.parent / "archive"
    expired_backup, = archive_dir.iterdir()
    unrelated_file = archive_dir / "manual.log.gz"
    unrelated_file.write_bytes(gzip.compress(b"manual backup\n"))
    expired_time = time.time() - 31 * log_archive.DAY_SECONDS
    for path in (expired_backup, unrelated_file):
        os.utime(path, (expired_time, expired_time))

    active_log.write_bytes(b"second log\n")
    log_archive.archive_channel_logs(tmp_path, retention_days=0)
    assert expired_backup.exists()

    log_archive.archive_channel_logs(tmp_path, retention_days=30)

    assert not expired_backup.exists()
    assert unrelated_file.exists()
    current, = (path for path in archive_dir.iterdir() if path != unrelated_file)
    assert gzip.decompress(current.read_bytes()) == b"second log\n"
