#!/bin/bash
# 백업 파일로 운영 DB의 내용을 되돌린다. 백업 이후의 변경은 사라진다.
set -euo pipefail

[ $# -eq 1 ] && [ -r "$1" ] || { echo "사용법: $0 <백업 파일>" >&2; exit 1; }
backup=$(realpath "$1")
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

[ -z "$(docker compose ps -q --status running api)" ] || {
  echo "먼저 'docker compose stop api'로 봇을 멈추세요." >&2
  exit 1
}

# 확장은 DB 관리자 소유라 봇 계정으로 다시 만들 수 없으므로 제외한다.
# 전체를 한 트랜잭션으로 처리해 실패하면 기존 데이터를 유지한다.
docker compose exec -T db sh -c '
  set -e
  umask 077
  trap "rm -f /tmp/restore.dump /tmp/restore.all /tmp/restore.list" EXIT
  cat > /tmp/restore.dump
  pg_restore --list /tmp/restore.dump > /tmp/restore.all
  grep -v " EXTENSION " /tmp/restore.all > /tmp/restore.list
  PGPASSWORD="$POSTGRES_PASSWORD" pg_restore -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    --clean --if-exists --no-owner --single-transaction --exit-on-error \
    -L /tmp/restore.list /tmp/restore.dump
' < "$backup"

# 최대 하루 동안 남는 이전 설정 캐시를 비운다.
docker compose exec -T redis redis-cli FLUSHDB > /dev/null || {
  echo "DB는 복원했지만 Redis 캐시를 비우지 못했습니다. Redis를 확인한 뒤 FLUSHDB를 실행하세요." >&2
  exit 1
}
echo "DB 복원 완료: $backup"
