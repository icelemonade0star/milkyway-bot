ARG PYTHON_VERSION=3.13.18
FROM python:${PYTHON_VERSION}-slim AS builder

WORKDIR /app
ENV PYTHONPATH=/app

# 가상환경 생성
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# 의존성 설치 (BuildKit 캐시 마운트로 재빌드 시 다운로드 생략)
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt

# 프로덕션 스테이지
FROM python:${PYTHON_VERSION}-slim AS final

WORKDIR /app
ENV PYTHONPATH=/app

# 컨테이너를 새로 만들 때마다 표준 라이브러리를 다시 컴파일하지 않게 한다.
RUN python -m compileall -q /usr/local/lib/python3.*

# 가상환경 복사
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# 애플리케이션 코드 복사
COPY ./app /app/app
RUN python -m compileall -q /app/app

# 시작 스크립트 복사
COPY ./scripts/start.sh /app/start.sh
RUN chmod +x /app/start.sh

CMD ["/app/start.sh"]
