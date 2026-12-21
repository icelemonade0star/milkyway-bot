"""프로세스 내 집계만 유지한다. 메시지, 인증 정보, 사용자 정보는 기록하지 않는다."""

import asyncio
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass

import psutil
from sqlalchemy.pool import QueuePool


@dataclass(slots=True)
class Bucket:
    second: int
    completed: int = 0
    errors: int = 0
    total_ns: int = 0
    max_ns: int = 0


class Traffic:
    def __init__(self):
        self.buckets: deque[Bucket] = deque(maxlen=60)
        self.in_flight = 0
        self.total = 0

    @contextmanager
    def measure(self):
        start = time.monotonic_ns()
        self.in_flight += 1
        failed = True
        try:
            yield
            failed = False
        finally:
            self.in_flight -= 1
            self.total += 1
            end = time.monotonic_ns()
            second = end // 1_000_000_000
            if not self.buckets or self.buckets[-1].second != second:
                self.buckets.append(Bucket(second))
            bucket = self.buckets[-1]
            bucket.completed += 1
            bucket.errors += int(failed)
            bucket.total_ns += end - start
            bucket.max_ns = max(bucket.max_ns, end - start)

    def snapshot(self):
        cutoff = int(time.monotonic()) - 60
        recent = [b for b in self.buckets if b.second > cutoff]
        count = sum(b.completed for b in recent)
        return {
            "total": self.total,
            "in_flight": self.in_flight,
            "completed_60s": count,
            "errors_60s": sum(b.errors for b in recent),
            "mean_ms_60s": round(sum(b.total_ns for b in recent) / count / 1e6, 4) if count else None,
            "max_ms_60s": round(max(b.max_ns for b in recent) / 1e6, 4) if count else None,
        }


class ChannelMetrics:
    def __init__(self):
        self.connected_at: float | None = None
        self.connections = 0
        self.chat = Traffic()
        self.donation = Traffic()
        self.subscription = Traffic()

    def connected(self):
        self.connections += 1
        self.connected_at = time.monotonic()

    def snapshot(self):
        return {
            "connected_seconds": int(time.monotonic() - self.connected_at) if self.connected_at is not None else None,
            "reconnects": max(0, self.connections - 1),
            "chat": self.chat.snapshot(),
            "donation": self.donation.snapshot(),
            "subscription": self.subscription.snapshot(),
        }


redis_commands = Traffic()
process = psutil.Process()
_cpu_sample = (time.monotonic(), time.process_time(), None)


def runtime_snapshot(pool):
    global _cpu_sample
    now, cpu = time.monotonic(), time.process_time()
    since, previous, percent = _cpu_sample
    if now - since >= 1:
        percent = round(100 * (cpu - previous) / (now - since), 2)
        _cpu_sample = (now, cpu, percent)
    return {
        "rss_mib": round(process.memory_info().rss / 1048576, 2),
        "cpu_percent": percent,
        "cpu_seconds": round(cpu, 4),
        "async_tasks": len(asyncio.all_tasks()),
        "db_pool": {
            "checked_out": pool.checkedout(),
            "idle": pool.checkedin(),
            "size": pool.size(),
            "overflow": max(0, pool.overflow()),
        } if isinstance(pool, QueuePool) else None,
        "redis": redis_commands.snapshot(),
    }
