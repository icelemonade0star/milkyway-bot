# 🌌 Milkyway Bot (밀키웨이 봇)

**Milkyway Bot**은 치지직(Chzzk) 스트리밍 플랫폼을 위한 고성능 비동기 챗봇입니다.  
FastAPI와 SQLAlchemy(Async)를 기반으로 구축되었으며, 확장 가능한 구조를 통해 다양한 플랫폼 지원을 목표로 하고 있습니다.

업데이트 내역은 [CHANGELOG.md](CHANGELOG.md)를 참고하세요.

## ✨ 주요 기능

- **치지직 연동**: OAuth 인증, 실시간 채팅 수신 및 전송
- **후원·구독 이벤트 수신**: 채팅과 같은 세션에서 `DONATION`, `SUBSCRIPTION`을 수신하고 별도 핸들러에서 로그 기록
- **그림 도네이션**: 시청자용 그림 페이지에서 그리기 과정과 완성 PNG 저장, 후원 메시지의 해시태그로 OBS 재생 대기열에 등록 ([설치 및 사용](docs/drawing-donation.md))
- **비동기 처리**: `asyncio`와 `FastAPI`를 활용한 Non-blocking I/O
- **출석 체크**: 방송 세션 기반의 출석, 연속 출석, 총 출석 횟수 관리
- **명령어 시스템**:
  - 전역 명령어 (Global Commands)
  - 채널별 커스텀 명령어 (Custom Commands)
- **출석 명령어 커스터마이징**: 대시보드에서 채널별 출석 명령어와 출석/중복출석/방송 중 아님 응답 문구 관리
- **인사말 기능**: 특정 키워드에 반응하는 자동 응답 메시지
- **응답 치환자**: `[닉네임]`, `[출석일]`, `[연속출석일]` 치환 지원
- **스트리머 대시보드**: 치지직 OAuth 로그인 기반으로 채팅 관리(명령어, 출석, 인사말)와 알림을 메뉴별로 설정
- **대시보드 관리 기능**: 명령어/인사말 추가, 수정, 삭제 및 명령어 쿨타임/활성 상태 변경
- **채팅 오버레이**: OBS 브라우저 소스용 채팅창 링크 제공, 샘플/현재 채팅 미리보기, 옵션 기반 디자인 편집
- **오버레이 프리셋과 스킨**: 스타일 프리셋 저장/불러오기, 고급 CSS 편집, 이미지 스킨 적용을 위한 `.chat-frame`, `.chat-list`, `.chat-message` 구조 지원
- **데이터베이스**: PostgreSQL (SQLAlchemy ORM 사용)
- **디스코드 연동**: 치지직 방송 시작 시 실시간 채널 알림, 스트리머별 유튜브 새 영상 알림 ([설치 및 동작](docs/youtube-notifications.md))
- **보안**: SSH 터널링을 통한 안전한 DB 연결 지원, 관리자 API 토큰 인증 (서버에서 DB 직접 접속/디버깅이 필요하면 [docs/db-access.md](docs/db-access.md) 참고)

## 🛠️ 기술 스택

- **Language**: Python 3.13 (CI와 배포 버전은 [`.python-version`](.python-version) 참조)
- **Web Framework**: FastAPI
- **Database**: PostgreSQL, SQLAlchemy (Async)
- **Socket**: python-socketio, aiohttp
- **Infra/Tools**: Paramiko (SSH Tunneling), Uvicorn, Discord.py

## 📄 개발 환경 및 인코딩

- 소스 코드, 문서, 템플릿은 모두 **UTF-8** 기준으로 관리합니다.
- Windows PowerShell에서 한글이 깨져 보이면 터미널 코드 페이지를 UTF-8로 변경한 뒤 다시 확인하세요.

```powershell
chcp 65001
```

- 저장 시 에디터 인코딩은 `UTF-8`, 줄바꿈은 `LF`를 사용합니다. 기본 설정은 `.editorconfig`와 `.gitattributes`에 정의되어 있습니다.

## 🚀 설치 및 실행 가이드

### 1. 프로젝트 클론 및 가상환경 설정

CI와 동일한 Python 패치 버전을 사용하려면 `.python-version`과 `py -3.13 --version` 출력을 비교하세요. Python을 업데이트한 뒤에는 가상환경을 새로 만들고 의존성을 다시 설치하세요.

```bash
# 가상환경 생성 (Python 3.13 권장)
py -3.13 -m venv .venv

# 가상환경 활성화 (Windows)
.venv\Scripts\activate
```

### 2. 의존성 패키지 설치

```bash
pip install -r requirements.txt
```

### 3. 환경 변수 설정 (.env)

프로젝트 루트에 `.env` 파일을 생성하고 아래 내용을 채워주세요.

```ini
# Docker Config
DOCKERHUB_USERNAME=your_dockerhub_username

# Database Config
DB_USER=your_db_user
DB_PASSWORD=your_db_password
DB_HOST=your_db_host
DB_PORT=5432
DB_NAME=your_db_name

# SSH Tunnel Config (Optional)
SSH_HOST=ssh_host_address
SSH_PORT=22
SSH_USER=ssh_username
SSH_PASSWORD=ssh_password

# Chzzk API Config
CLIENT_SECRET=your_chzzk_client_secret
OPENAPI_BASE=https://openapi.chzzk.naver.com
PUBLIC_SITE_URL=https://milkywaybot.cloud
# 약관·처리방침에 표시할 운영자 이름과 문의 이메일. 실제 값은 .env에만 적고 커밋하지 않습니다.
POLICY_OPERATOR_NAME=
POLICY_CONTACT_EMAIL=
# 로컬 HTTP 테스트 시 false, 운영 HTTPS 환경에서는 true 권장
DASHBOARD_COOKIE_SECURE=true

# Chat Bot Config
# 봇 자신의 닉네임이나 다른 봇의 닉네임을 입력해 무한 응답 루프를 방지합니다. (쉼표로 구분)
BOT_NICKNAMES=밀키웨이 봇, 다른 봇닉네임
CHAT_DELAY=0.5
# 채널당 최대 명령어 등록 개수 (기본값: 100)
MAX_COMMANDS_PER_CHANNEL=100
# 명령어 이름 최대 글자 수 (기본값: 100)
MAX_COMMAND_NAME_CHARS=100
# 구분자(|)로 나눈 각 응답 항목의 최대 글자 수 (기본값: 100)
MAX_CHAT_RESPONSE_CHARS=100
# 채널당 최대 인사말 등록 개수 (기본값: 30)
MAX_GREETINGS_PER_CHANNEL=30

# Discord Config
DISCORD_TOKEN=your_discord_bot_token

# YouTube 새 영상 알림 (선택, 비워두면 기능을 끔)
YOUTUBE_API_KEY=your_youtube_data_api_key
# 스트리머당 등록 개수와 서비스 전체 유튜브 채널 수
MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL=2
MAX_YOUTUBE_CHANNELS_TOTAL=180

# Admin API Token
# /admin/*, /chat/send, /chat/create/session, /chat/close/session, /auth/list, /auth/refresh 보호
ADMIN_TOKEN=your_secure_admin_token_here

```

### 4. API 보안 (Admin Token)

관리자 전용 엔드포인트는 `X-Admin-Token` 헤더로 보호됩니다.

**보호 대상 엔드포인트:**

- `GET /admin/*` — 전체 관리자 API
- `GET /chat/send`
- `GET /chat/create/session`, `/chat/create/session/force`, `/chat/close/session`
- `GET /auth/list`
- `POST /auth/refresh/{channel_id}`

**대시보드 로그인:**

- `/auth/dashboard` 접속
- `/auth/dashboard/login`에서 치지직 OAuth 인증
- 치지직 redirect URI는 기존 `/auth/callback` 하나만 사용
- callback에서 등록된 채널 여부 확인 후 대시보드 세션 발급
- 대시보드 첫 화면은 로그인한 채널의 활성 상태를 한 번 확인하고 같은 채널 ID로 설정과 통계를 조회합니다. 이 화면을 열 때 치지직 인증 토큰은 조회하지 않습니다.

**채팅·후원·구독 이벤트 수신:**

- 서버 시작 및 일반 OAuth 재인증 시 채널별 사용자 토큰으로 `GET /open/v1/sessions/auth`를 호출해 소켓을 연결합니다. 방송 중이 아닐 때도 채팅 인사를 감지할 수 있도록 연결을 유지합니다. 대시보드 로그인은 세션을 교체하지 않습니다.
- 사용자 API가 HTTP 401을 반환하면 해당 채널의 토큰을 갱신하거나 이미 갱신된 토큰으로 한 번만 다시 요청합니다. 갱신 실패 시 저장된 인증 정보를 삭제하거나 앱 인증으로 전환하지 않습니다. 인증이 계속 거부되면 사용자 동의 상태를 확인하고 재인증하세요.
- 새 소켓에서 `CHAT` 구독이 확인된 후에 기존 연결을 교체하고 `DONATION`, `SUBSCRIPTION`을 각각 구독합니다.
- 치지직 애플리케이션과 사용자 인증에 `채팅 메시지 조회`, `후원 조회`, `구독 조회` 권한이 필요합니다. 기존 인증에 후원·구독 권한이 없다면 앱 권한과 사용자 동의 상태를 확인하고 재인증하세요.
- 후원·구독 구독 실패는 채팅 세션을 중단하지 않습니다. 권한 부족(`HTTP 403`)이나 `SYSTEM.revoked`는 로그로 알리고 해당 세션에서 자동 재시도를 중지합니다. 권한을 다시 부여한 뒤 세션을 재생성해야 합니다.
- `SYSTEM.subscribed`로 실제 구독 완료를 확인하고, 연결 복구 시 다시 구독합니다. 워치독은 일시적으로 실패하거나 취소된 구독도 재시도합니다.
- 후원·구독 데이터는 `app/features/chat/handling/events.py`의 개별 핸들러로 전달합니다. 후원 메시지에 그림 해시태그가 있으면 그림 도네이션 처리도 실행합니다.
- 후원·구독 수신 로그에는 후원 종류(`donationType`)와 구독 등급 번호(`tierNo`)만 남깁니다. 닉네임, 채널 ID, 금액, 메시지, 구독 개월 수는 기록하지 않습니다.
- 워치독은 `SESSION_WATCHDOG_INTERVAL_SECONDS`마다 점검합니다(기본 및 최소 60초). 최초 연결 중 인증 정보 DB 조회에 실패하거나 토큰을 읽은 뒤 연결에 실패하면 약 1분부터 최대 1시간까지 대기 시간을 늘려 재시도합니다. 조회 결과 채널이 비활성이거나 토큰이 없으면 재시도를 멈춥니다. 수동 종료 시에도 대기 목록에서 제거합니다.
- 관리자 헤더 `X-Admin-Token`을 사용해 `GET /chat/active-sessions`를 조회합니다. `count`와 `channels`는 등록된 세션을 나타냅니다. `connected`는 소켓 연결 수, `subscribed`는 연결된 소켓에서 확인한 이벤트별 구독 수, `pending`은 최초 연결 재시도 대기 수입니다. 이 값은 방송 중인 채널 수와 다를 수 있습니다.
- 후원 금액 `payAmount`는 API가 전달한 문자열을 그대로 유지합니다.
- [치지직 세션 공식 가이드](https://chzzk.gitbook.io/chzzk/chzzk-api/session)

**관리자 모니터링과 로컬 부하 테스트**

- [측정 방법과 지표 해석](docs/chat-monitoring.md)에서 `GET /admin/metrics`와 로컬 Socket.IO 부하 테스트 실행법을 확인하세요.

**테스트 앱으로 사용자 소켓 확인**

1. 테스트 앱에 `http://localhost:18765/auth/callback`을 등록하고 로컬 환경 변수 또는 저장소 루트의 비공개 `.env`에 `CHZZK_TEST_CLIENT_ID`와 `CHZZK_TEST_CLIENT_SECRET`을 설정합니다. 운영 앱 인증 정보를 사용하지 마세요.
2. `python scripts/probe_chzzk_user_session.py`를 실행하고 출력된 로컬 주소에서 테스트 계정으로 로그인합니다. 소켓 연결과 세션 키 수신을 확인하면 연결을 종료합니다. 봇 DB에 인증 정보를 저장하지 않습니다.
3. `--subscriptions`를 추가하면 세 가지 이벤트의 구독 승인까지 확인합니다. 하나라도 미확인이면 실패로 종료합니다. 채팅 조회만 허용한 앱에서는 후원·구독 요청에 HTTP 403이 올 수 있습니다. 구독 승인과 실제 메시지 수신은 별도로 검증하세요.

**대시보드에서 가능한 작업:**

- 채널 명령어 목록 조회
- 채널 명령어 추가, 응답 수정, 삭제
- 명령어별 쿨타임 초 단위 변경 및 활성 상태 토글
- 출석 명령어 1개 등록 및 출석/중복출석/방송 중 아님 응답 문구 수정
- 출석 명령어 쿨타임은 채널 전체가 아닌 시청자별로 적용
- 인사말 목록 조회
- 인사말 추가, 응답 수정, 삭제
  - `안녕|Hi`처럼 등록한 인사말은 대소문자를 구분하지 않습니다. `hi`로 수정하거나 삭제하면 묶음 전체에 적용됩니다. 여러 인사말에 겹치는 별칭은 등록된 키워드 전체를 그대로 입력하세요. 일부만 겹치는 새 묶음은 등록할 수 없습니다.
  - `안녕`과 `안녕|`이 함께 남아 있다면 `!인사삭제 안녕|`으로 뒤에 구분자가 붙은 항목만 삭제할 수 있습니다.
- 출석 랭킹 및 디스코드 알림 설정 상태 확인
- 채팅 오버레이 고정 OBS 링크 확인 및 복사
- 채팅 오버레이 샘플/실시간 미리보기 및 테스트 채팅 직접 전송
- 채팅 오버레이 글자 크기, 폭, 여백, 말풍선, 색상, 애니메이션, 유지시간 설정
- 시청자 닉네임 고정 색상 또는 랜덤 팔레트 설정
- 닉네임 기준 차단 및 스트리머/관리자 역할 기준 필터링
- 오버레이 스타일 프리셋 저장, 적용, 삭제
- 고급 CSS 모드로 이미지 스킨과 세부 스타일 직접 편집

**채팅 오버레이 사용 흐름:**

1. 대시보드의 채팅 오버레이 화면에서 닉네임과 메시지를 직접 입력해 테스트 채팅을 보내며 디자인을 확인합니다.
2. 옵션을 조정한 뒤 **적용**을 눌러 저장합니다.
3. 필요한 경우 프리셋으로 저장해 다른 스타일을 빠르게 불러옵니다.
4. 복사한 오버레이 링크를 OBS 브라우저 소스 URL에 넣습니다.
5. 오버레이 링크는 고정 주소라 OBS에 한 번 등록하면 계속 사용할 수 있습니다.

**채팅 오버레이 CSS 스킨 기준:**

- `.chat-overlay`: 오버레이 전체 배치와 크기 기준
- `.chat-frame`: 채팅창 프레임, 배경 이미지, 외곽 장식
- `.chat-list`: 메시지 영역의 여백, 정렬, 클리핑
- `.chat-message`: 개별 말풍선, 말풍선 이미지, 입장 애니메이션
- `.chat-name`: 닉네임 표시 영역
- `.chat-text`: 채팅 본문 영역

스킨이 없어도 기본 CSS만으로 동작하며, 고급 CSS 모드는 CSS를 아는 사용자가 이미지 프레임이나 말풍선 이미지를 얹는 용도로 사용할 수 있습니다.

**응답 치환자:**

- `[닉네임]`: 채팅을 입력한 시청자 닉네임
- `[출석일]`: 해당 시청자의 총 출석 횟수
- `[연속출석일]`: 해당 시청자의 연속 출석 횟수
- 일반 명령어는 `[닉네임]` 치환을 지원합니다.
- 출석 명령어와 인사말은 `[닉네임]`, `[출석일]`, `[연속출석일]` 치환을 지원합니다.

**출석 명령어 주의사항:**

- 방송 종료 후 1시간 안에 다시 켜면 같은 방송으로 계산합니다. 한 번만 출석할 수 있고, 다시 켠 방송에서 출석하지 않아도 연속 출석이 끊기지 않습니다.
- 대시보드에서 추가하는 출석 명령어는 채널마다 1개만 등록할 수 있습니다.
- 출석 명령어의 쿨타임은 시청자별로 적용되므로, 여러 시청자가 동시에 사용할 수 있습니다.
- 방송 시작 직후 많은 시청자가 출석 명령어를 사용하면 출석 응답이 채팅에 많이 표시될 수 있습니다.
- 기본 `!출석` 응답과 인사말 응답은 채널 단위 쿨타임 흐름을 따릅니다.

**Swagger UI에서 인증하기:**

1. `/api/swagger` 접속
2. 우측 상단 **Authorize** 버튼 클릭
3. `X-Admin-Token` 필드에 `.env`의 `ADMIN_TOKEN` 값 입력

**직접 호출 시:**

```bash
curl -H "X-Admin-Token: your_token" https://milkywaybot.cloud/auth/list
```

### 5. 서버 실행

```bash
# 개발 모드 실행 (코드 변경 시 자동 재시작)
uvicorn app.main:app --reload
```

### 출석 기록 보관

마지막으로 출석한 방송의 시작 시각부터 365일이 지난 시청자의 출석 기록을 삭제합니다. 서버 시작 시와 이후 24시간마다 확인하며, 비활성 채널의 기록도 포함합니다. 삭제된 시청자가 다시 출석하면 총 출석과 연속 출석이 1부터 시작합니다. 삭제한 기록은 보관 중인 DB 백업에서만 복원할 수 있습니다.

### 장기 미방송 채널

치지직 방송 상태를 조회할 때 약 1시간마다 장기 미방송 채널을 점검합니다. 등록·채널 정보 갱신과 마지막 방송 종료 후 모두 30일 이상 지났고 이번 조회에서 방송 종료가 확인되거나 치지직의 정상 응답에 방송 정보가 없으면 봇 연결과 재시도를 중단합니다. 방송 기록이 없는 채널도 같은 유예 기간을 적용합니다. 조회 실패, 알 수 없는 방송 상태, 방송 중인 채널과 `OPERATOR_CHANNEL_IDS`에 등록된 운영자는 제외합니다.

채널과 설정, 인증 정보, 방송 기록은 삭제하지 않습니다. 비활성 상태에서는 채팅·타이머 오버레이를 새로 열 수 없으며 방송을 다시 켜도 봇이 자동으로 연결되지 않습니다. 해당 치지직 계정으로 대시보드에 다시 로그인하거나 봇을 재인증하면 연결을 다시 시도하고 30일의 유예 기간이 시작됩니다. 활성 채널도 대시보드에 로그인할 때마다 유예 기간이 새로 시작됩니다.

운영자를 제외한 채널에는 봇 등록 완료 화면과 대시보드의 채널 설정에 30일 정책을 안내합니다. 비활성 채널은 일반 로그인 화면으로 이동하며, 다시 로그인하면 대시보드에 재활성화 안내가 한 번 표시됩니다. 별도의 사전 알림은 발송하지 않습니다.

### 채널 로그 백업

- 서버 시작 시와 이후 24시간마다 `logs/<채널>/chat_client.log`를 `logs/<채널>/archive/`에 gzip으로 백업합니다. 기존에 쌓인 채널 로그도 같은 방식으로 백업합니다.
- 백업 중 새 기록은 `chat_client.log`에 이어서 쓰며, 압축 파일 저장을 마친 뒤 백업한 원본을 삭제합니다. 압축에 실패한 원본은 다음 실행에서 다시 처리합니다.
- 압축 파일은 기본 30일 동안 보관합니다. `.env`의 `CHAT_LOG_BACKUP_RETENTION_DAYS`로 기간을 바꿀 수 있으며, `0`으로 설정하면 압축 파일을 계속 보관합니다.
- Docker에서는 운영 로그와 백업을 같은 호스트 디렉터리 `./logs`에 저장합니다.

### DB 백업

운영 서버에서 매일 전체 DB를 백업하고 14일 동안 보관합니다. 설치, 확인, 복원 방법은 [서버 DB 문서](docs/db-access.md#자동-백업과-복원)를 참고하세요.

### 밀키 타로

공개된 덱은 누구나 `/tarot`에서 섞고 뽑을 수 있습니다. [방송에서 사용하는 방법과 운영자 설정](docs/operator.md)에서 접근 권한, 이미지 파일명 규칙과 백업 절차를 확인할 수 있습니다.
