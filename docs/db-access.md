# 서버 DB 접속 방법

## 핵심 요약

운영 PostgreSQL은 `docker-compose.yml`의 `db` 서비스(`postgres:18.7`, `milkywaybot-db-1`)입니다. 데이터는 호스트의 `/var/lib/postgresql/18/main`을 bind mount해 사용합니다. 호스트에 설치된 `postgresql@18-main` 서비스는 같은 데이터를 쓰므로 켜면 안 됩니다.

`api` 컨테이너는 도커 네트워크 안에서 서비스명 `db:5432`로 직접 접속합니다. SSH 터널은 사용하지 않습니다. `.env`의 `SSH_HOST`가 비어있으면 `app/core/tunnel.py`의 `ParamikoTunnel`이 터널을 만들지 않고 `config.DB_HOST`(`db`)로 바로 접속합니다.

## PostgreSQL 18 패치 업데이트

- CI는 운영과 같은 18.7 이미지에 빈 테스트 DB를 생성한다. 기존 운영 데이터와 호스트 설정의 호환성은 별도로 확인한다.
- 배포 전 복원 가능한 백업과 이전 이미지 태그, 호스트의 데이터·설정 경로 및 소유권을 확인한다. DB 컨테이너를 교체하는 동안 연결이 끊기므로 점검 시간을 확보한다.
- 18.x 내 패치 업데이트에는 일반적으로 덤프·복원이 필요 없다. [18.7 릴리스 노트](https://www.postgresql.org/docs/18/release-18-7.html)와 건너뛴 버전의 마이그레이션 안내를 확인하고 영향받는 인덱스에 한해 재색인 여부를 검토한다. 배포 과정에서 자동 재색인은 하지 않는다.
- Compose는 DB가 컨테이너 내부 TCP 연결을 받을 수 있을 때 API를 시작한다. 배포 후 `docker compose ps`와 아래 접속 방법으로 `SHOW server_version;`을 확인하고 API 상태와 채팅 세션 복구도 점검한다. DB 시작이 실패하면 데이터 디렉토리를 초기화하지 말고 로그와 마운트를 확인한 뒤 승인된 복구 절차를 따른다.

## API 교대 배포

CD는 서버에서 `scripts/deploy.sh`를 실행합니다. 새 `api`를 기존 `api` 옆에 띄우고, DB 연결까지 확인한 뒤 기존 `api`를 멈춥니다. `api`는 `logs/.api.lock` 잠금을 잡아야 치지직과 디스코드에 연결하므로 두 개가 같은 채팅에 동시에 답하지 않습니다. 잠금은 프로세스가 끝나면 자동으로 풀리므로 파일을 직접 지우지 마세요.

- 새 `api`가 준비되지 않거나 교대 도중 배포가 멈추면 새 컨테이너를 지우고 기존 `api`로 되돌립니다. 이때 배포는 실패로 끝나며 서버의 저장소 파일은 새 커밋으로 남습니다.
- 실행 중인 `api`가 하나가 아니거나, 기존 `api`가 교대를 지원하지 않거나, Nginx 설정에 문제가 있거나, 여유 메모리가 200MB보다 적으면 교대하지 않고 바로 교체합니다. 이유는 배포 로그에 남습니다.
- 교대할 때마다 컨테이너 이름의 번호(`milkywaybot-api-N`)가 바뀝니다. `docker compose` 명령에는 서비스명 `api`를 쓰세요.
- 교대하는 순간에는 연결이 잠깐 끊기며 오버레이는 1초 간격으로 다시 접속합니다. 그동안 올라온 채팅은 다시 처리하지 않습니다.

## 서버 재부팅 후 복구

API는 활성 채널 목록을 읽은 후에만 초기화를 진행합니다. DB 조회가 실패하면 연결을 반납하고 1초부터 최대 15초 간격으로 재시도합니다. DB 장애가 길어지면 배포 대기 시간이 초과될 수 있으므로 API 로그와 DB 상태를 확인하세요. 정상적으로 조회된 빈 목록은 그대로 허용합니다.

시작 후 `/health`는 PostgreSQL과 Redis에 모두 응답을 받아야 200을 반환합니다. 연결 실패나 3초 제한 초과 시 503을 반환합니다. 개별 치지직 채팅 연결은 별도로 확인하세요.

API 컨테이너는 시작 후 최대 60초 동안 2초 간격으로 검사하고, 정상 판정을 받으면 30초 간격으로 돌아갑니다. 이 설정에는 Docker 25 이상이 필요하며, CD는 서버 버전이 낮으면 컨테이너를 바꾸기 전에 배포를 중단합니다. Nginx는 `1.30` 안정 버전으로 고정하며 보안 패치를 받으려면 `docker compose pull nginx` 후 다시 생성해야 합니다.

진행 중인 타이머는 Redis에 최대 48시간 보관하므로 API를 다시 시작해도 이어집니다. 재시작하는 동안에도 남은 시간은 계속 줄어듭니다. Redis에 저장하지 못하면 타이머는 계속 동작하지만 재시작 후 복원되지 않습니다.

네 서비스 모두 `restart: unless-stopped`이므로 비정상 종료나 서버 재부팅 후 Docker가 다시 시작합니다. `docker compose stop`으로 직접 멈춘 컨테이너는 자동으로 시작하지 않습니다. `depends_on` 순서는 재부팅 시 적용되지 않으므로 `docker compose ps`와 `/health`, 채팅 세션 복구를 확인하세요.

호스트에 남아 있는 PostgreSQL이 부팅 시 함께 시작되면 같은 데이터 디렉토리와 포트를 두고 `db` 컨테이너와 충돌합니다. 아래 결과가 `disabled` 또는 `masked`인지 먼저 확인하세요.

```bash
systemctl is-enabled postgresql@18-main postgresql
```

## 자동 백업과 복원

`milkyway-backup.timer`가 매일 05:17(한국 시간)에 전체 DB를 `/var/lib/milkyway-backup`에 백업합니다. 덤프를 끝까지 읽어 확인한 뒤 저장하고, 새 백업에 성공했을 때만 14일이 지난 파일을 지웁니다. 실패하면 10분 간격으로 최대 세 번 시도합니다. 서버가 꺼져 있어 놓친 백업은 다시 켜진 뒤 실행합니다.

백업에는 로그인 토큰이 들어 있어 `deploy`와 `root`만 읽을 수 있습니다. 공유하거나 저장소에 올리지 마세요. **같은 디스크에 저장하므로 디스크 고장에는 대비할 수 없습니다.** 타로 이미지(`tarot_data` 볼륨)와 `.env`는 포함하지 않습니다.

### 설치

CD는 systemd 설정을 바꾸지 않습니다. 처음 한 번, 그리고 `scripts/backup/`의 `.service`나 `.timer` 파일이 바뀌었을 때 서버에서 실행하세요.

```bash
cd /app/milkywayBot
sudo cp scripts/backup/milkyway-backup.service scripts/backup/milkyway-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now milkyway-backup.timer
sudo systemctl start milkyway-backup.service
```

### 확인

```bash
systemctl list-timers milkyway-backup.timer
sudo journalctl -u milkyway-backup.service -n 20 --no-pager
sudo ls -lh /var/lib/milkyway-backup
```

실패해도 별도 알림은 보내지 않으므로 배포 전에 최근 백업 시각을 확인하세요.

### 복원

복원하면 백업 이후의 변경은 사라집니다. 먼저 현재 상태를 백업하고 봇을 멈춥니다. 복원은 한 트랜잭션으로 처리하므로 실패하면 기존 데이터가 유지됩니다. 끝나면 Redis 캐시를 비우며, 진행 중이던 타이머도 함께 사라집니다.

```bash
cd /app/milkywayBot
sudo systemctl start milkyway-backup.service
docker compose stop api
sudo bash scripts/backup/restore_db.sh /var/lib/milkyway-backup/<백업 파일>
docker compose start api
```

백업 이후 스키마가 바뀌었다면 바로 복원하지 말고, 백업 시점의 코드와 스키마가 맞는지 먼저 확인하세요.

## DB에 직접 접속하는 법

### 컨테이너 안에서 psql로 접속

```bash
docker compose exec db psql -h 127.0.0.1 -U api_user -d milkyway_db
```

`db` 서비스는 `user: "112:113"`(비-root)로 뜨기 때문에 유닉스 소켓(`peer` 인증)이 아니라 반드시 `-h 127.0.0.1`(TCP)로 접속해야 합니다.

### 호스트에서 DBeaver 등 GUI 툴로 접속

`db` 서비스에 `ports: ["127.0.0.1:5432:5432"]`가 게시돼 있어서, 서버에 SSH로 접속한 뒤(또는 로컬 SSH 터널로) `127.0.0.1:5432`로 그대로 붙으면 됩니다.

### 컨테이너 안에서 앱 코드로 스크립트 실행

`api` 컨테이너 안에서 실행하면 `.env`에 설정된 `DB_HOST=db`를 그대로 써서 앱과 동일한 경로로 접속합니다. `SSH_HOST` 오버라이드나 별도 처리가 필요 없습니다.

```bash
docker compose exec api mkdir -p /app/scripts
docker compose cp scripts/<파일명>.py api:/app/scripts/<파일명>.py
docker compose exec api python scripts/<파일명>.py
```

`Dockerfile`이 `scripts/start.sh`만 이미지에 복사하므로, 일회성 스크립트는 컨테이너 재배포 때마다 다시 넣어줘야 합니다.

## `api` 컨테이너를 서버에서 수동으로 재기동할 때 (중요)

`docker-compose.yml`의 `api` 이미지 태그는 다음과 같이 정의돼 있습니다.

```yaml
image: ${DOCKERHUB_USERNAME}/milkyway_bot:${DEPLOY_SHA:-latest}
```

`DEPLOY_SHA` 셸 환경변수를 지정하지 않고 `docker compose up -d api` / `restart api` / `up -d --force-recreate api`를 실행하면 태그가 `:latest`로 해석됩니다. **로컬에 이미 `:latest` 태그의 이미지가 캐시돼 있으면 `docker compose up -d`는 pull을 생략하고 그 캐시를 그대로 씁니다** — CD가 배포 때마다 `${DEPLOY_SHA}` 태그로만 pull하고 `:latest` 태그 자체는 갱신하지 않기 때문에, 그 캐시된 `:latest`는 몇 주~몇 달 전의, 심하면 스키마 마이그레이션 이전의 아주 오래된 이미지일 수 있습니다.

**이 문제로 실제 장애를 두 번 겪었습니다**: 낡은 이미지가 뜨면서 API 응답은 정상(200 OK)이지만 내부적으로는 완전히 다른(구버전) 코드와 스키마 매핑으로 동작해, 인증 목록 조회·채팅 세션 복구 등이 조용히 오작동했습니다. 에러 로그도 남지 않아 원인 파악이 매우 어려웠습니다.

**규칙**: 서버에서 `api`를 수동으로 재기동/재생성할 때는 반드시 먼저 최신 SHA를 지정하세요.

```bash
git fetch origin
export DEPLOY_SHA=$(git rev-parse origin/main)
docker compose pull api
docker compose up -d api
```

재기동 후에는 이미지가 실제로 최신인지 확인하는 습관을 들이는 게 좋습니다(예: `docker compose exec api python3 -c "import app.db.models as m; print('V2Channel' in dir(m))"`가 `True`인지 등).

## 자주 하는 실수

- ❌ `DEPLOY_SHA` 없이 `api`를 수동 재기동 — 위 섹션 참고. 캐시된 낡은 `:latest` 이미지가 뜰 수 있습니다.
- ❌ 컨테이너 경로를 이전 작업 때 확인한 값으로 가정 — 재배포 후 `WORKDIR`이 바뀔 수 있으니 `docker compose exec api pwd`로 매번 확인하세요.
- ❌ DBeaver 등 GUI 툴 연결 정보를 별도로 관리하는 경우, 그게 실제로 이 서버의 `db` 컨테이너를 보고 있는지 확인 없이 신뢰하기.

## 관련 코드

- `app/core/tunnel.py` — `ParamikoTunnel` (SSH_HOST가 설정된 경우에만 터널 생성, 현재는 비어있어 no-op)
- `app/core/database.py` — `create_db_engine(local_port)` (터널 유무에 따라 접속 대상 결정, 현재는 `config.DB_HOST` 직접 사용)
- `app/lifespan.py` — 앱 기동 시 위 두 개를 조합해 `app.state.SessionLocal` 초기화
