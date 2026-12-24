"""HTTP 거부 급증과 관리 작업 결과만 기록한다. 실제 요청 값은 기록하지 않는다."""

import logging
import time

from fastapi import Request
from starlette.middleware.base import RequestResponseEndpoint

logger = logging.getLogger("security")


class SecurityEvents:
    def __init__(self, threshold: int = 30):
        self.threshold = threshold
        self.minute = -1
        self.counts: dict[int, int] = {}

    def record(self, request: Request, status: int) -> None:
        if status in (401, 403, 429):
            minute = int(time.time() // 60)
            if minute != self.minute:
                self.minute = minute
                self.counts.clear()
            count = self.counts.get(status, 0) + 1
            self.counts[status] = count
            if count == self.threshold:
                logger.warning("security_http_threshold 응답 급증 status=%d count=%d", status, count)

        # 라우터의 정적 경로만 사용한다. 원본 URL과 미등록 경로는 남기지 않는다.
        route = getattr(request.scope.get("route"), "path", "")
        if route == "/operator" or route.startswith(("/operator/", "/admin/")):
            if status not in (401, 403, 429):
                logger.info("management_access 관리 요청 method=%s route=%s status=%d", request.method, route, status)


security_events = SecurityEvents()


async def observe_http(request: Request, call_next: RequestResponseEndpoint):
    try:
        response = await call_next(request)
    except Exception:
        security_events.record(request, 500)
        raise
    security_events.record(request, response.status_code)
    return response
