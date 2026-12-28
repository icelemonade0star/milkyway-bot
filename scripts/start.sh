#!/bin/bash
set -e

# (선택) 마이그레이션 등 사전 작업이 있으면 여기서 실행
# alembic upgrade head

# Uvicorn으로 앱 실행
# 열린 연결이 종료를 붙잡아 다음 api의 시작이 늦어지지 않게 한다.
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 3
