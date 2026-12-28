#!/bin/bash
# 운영 DB를 서버 안에 백업하고 보관 기간이 지난 파일을 지운다.
set -euo pipefail
umask 077

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
backup_dir=${STATE_DIRECTORY:-/var/lib/milkyway-backup}
retention_days=${BACKUP_RETENTION_DAYS:-14}

file="$backup_dir/milkyway-$(date +%Y%m%d-%H%M%S).dump"
partial="$file.partial"
trap 'rm -f "$partial"' EXIT

docker compose exec -T db sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -h 127.0.0.1 -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$partial"

# 덤프 전체를 읽어 중간에 끊긴 파일을 정상 백업으로 남기지 않는다.
docker compose exec -T db pg_restore -f /dev/null < "$partial"
tables=$(docker compose exec -T db pg_restore --list < "$partial" | grep -c "TABLE DATA") || {
  echo "백업에 테이블 데이터가 없습니다." >&2
  exit 1
}
mv "$partial" "$file"

# 새 백업에 성공했을 때만 오래된 파일을 지운다.
find "$backup_dir" -maxdepth 1 -type f -name 'milkyway-*.dump' -mmin "+$((retention_days * 1440))" -delete
echo "DB 백업 완료: $file (테이블 ${tables}개, $(stat -c %s "$file")바이트)"
