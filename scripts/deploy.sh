#!/bin/bash
# CD가 서버에서 실행한다. 새 api가 준비된 뒤에만 기존 api를 멈춰 끊기는 시간을 줄인다.
set -euo pipefail
cd "$(dirname "$0")/.."
export DEPLOY_SHA="${DEPLOY_SHA:?배포할 커밋을 지정하세요.}"

log() { echo "$(date +%T) $*"; }

healthy() {
  docker exec "$1" python3 -c 'import urllib.request; urllib.request.urlopen("http://localhost:8000/health", timeout=3)' \
    > /dev/null 2>&1
}

# wait_for <초> <컨테이너> <명령...>: 컨테이너가 재시작하면 바로 실패한다.
wait_for() {
  local deadline=$((SECONDS + $1)) container=$2 state
  shift 2
  state="true $(docker inspect -f '{{.RestartCount}}' "$container")"
  until "$@"; do
    [ "$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$container")" = "$state" ] || return 1
    [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep 0.3
  done
}

ready() { docker exec "$new" test -e /tmp/api-standby-ready 2> /dev/null || healthy "$new"; }

# 교대가 끝나기 전에 어떤 이유로든 멈추면 새 api를 지우고 기존 api로 되돌린다.
phase=""
new=""
recover() {
  local code=$?
  trap - EXIT
  trap '' HUP INT TERM PIPE
  set +e
  if [ -n "$phase" ]; then
    log "배포 실패: 새 api를 지우고 기존 api를 유지합니다."
    [ -n "$new" ] || new=$(docker compose ps -aq api | grep -vx "$old")
    if [ -n "$new" ]; then
      docker logs --tail 50 "$new" 2>&1
      docker rm -f "$new" > /dev/null
    fi
    if [ "$phase" = switching ]; then
      docker start "$old" > /dev/null
      wait_for 120 "$old" healthy "$old" || log "기존 api도 정상 응답하지 않습니다."
      docker compose exec -T nginx nginx -s reload
    fi
    [ "$code" -ne 0 ] || code=1
  fi
  exit "$code"
}
trap recover EXIT
trap 'exit 1' HUP INT TERM PIPE

# 교대할 수 없으면 이유를 출력한다.
rolling_blocker() {
  [ "$(wc -w <<< "$old")" -eq 1 ] || { echo "실행 중인 api가 하나가 아님"; return; }
  docker exec "$old" test -f /app/app/core/standby.py || { echo "기존 api가 교대를 지원하지 않음"; return; }
  docker compose exec -T nginx nginx -t > /dev/null 2>&1 || { echo "Nginx가 실행 중이 아니거나 설정 오류"; return; }
  [ "$(awk '/^MemAvailable/ {print $2}' /proc/meminfo)" -ge 200000 ] || echo "여유 메모리 200MB 미만"
}

docker compose pull api
docker compose up -d --wait --wait-timeout 120 db redis

docker compose rm -f api > /dev/null  # 이전 배포에서 멈춘 채 남은 컨테이너
old=$(docker compose ps -q --status running api)
target=$(docker compose config --images api | grep '/milkyway_bot:')
blocker=$(rolling_blocker)
if [ -n "$blocker" ]; then
  log "교대하지 않고 바로 교체합니다: $blocker"
elif [ "$(docker inspect -f '{{.Config.Image}}' "$old")" != "$target" ]; then
  log "새 api 준비 시작"
  phase=preparing
  docker compose up -d --no-deps --no-recreate --scale api=2 api
  new=$(docker compose ps -aq api | grep -vx "$old")
  wait_for 180 "$new" ready
  # 기존 api를 끄기 전에 두 주소를 모두 읽혀, 꺼지는 즉시 새 api로 넘어가게 한다.
  docker compose exec -T nginx nginx -s reload
  sleep 1

  log "기존 api 종료"
  phase=switching
  docker stop "$old" > /dev/null
  wait_for 60 "$new" healthy "$new"
  docker compose exec -T nginx nginx -s reload
  phase=""
  log "새 api로 교대 완료"
  docker rm "$old" > /dev/null
fi

docker compose up -d --remove-orphans --wait --wait-timeout 180
docker compose exec -T nginx nginx -t
docker compose exec -T nginx nginx -s reload
docker image prune -f
