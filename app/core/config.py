# config.py
import os
from dotenv import load_dotenv
from pathlib import Path

load_dotenv()

# 디렉터리 설정
BASE_DIR = Path(__file__).resolve().parent.parent.parent
TEMPLATE_DIR = BASE_DIR / "app" / "templates"
STATIC_DIR = BASE_DIR / "app" / "static"

OPENAPI_BASE = "https://openapi.chzzk.naver.com"

# 치지직 API 토큰 정보
CLIENT_ID = '9ebe5989-29c5-4ab5-a4bc-19071b95245a'
CLIENT_SECRET = os.getenv('CLIENT_SECRET')
REDIRECT_URL = 'https://milkywaybot.cloud/auth/callback'
CHZZK_REDIRECT_URL = os.getenv("CHZZK_REDIRECT_URL", REDIRECT_URL)
DASHBOARD_COOKIE_SECURE = os.getenv("DASHBOARD_COOKIE_SECURE", "true").lower() == "true"
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "https://milkywaybot.cloud").rstrip("/")

# 약관과 처리방침에 표시할 운영자 정보. 공개 저장소에 실명과 이메일을 적지 않고 .env에서만 설정한다.
POLICY_OPERATOR_NAME = os.getenv("POLICY_OPERATOR_NAME", "").strip() or "별아레"
POLICY_CONTACT_EMAIL = os.getenv("POLICY_CONTACT_EMAIL", "").strip()

# --- 데이터베이스 설정 ---
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT", "5432")
DB_NAME = os.getenv("DB_NAME")

# --- SSH 터널링 설정 ---
SSH_HOST = os.getenv("SSH_HOST")
SSH_PORT = int(os.getenv("SSH_PORT", "22"))
SSH_USER = os.getenv("SSH_USER")
SSH_PASSWORD = os.getenv("SSH_PASSWORD")
SSH_PRIVATE_KEY_PATH = os.getenv("SSH_PRIVATE_KEY_PATH")

# --- Redis 설정 ---
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

# --- 기타 설정 ---
ALLOWED_PREFIXES = os.getenv("ALLOWED_PREFIXES", "!@#$%^&*")
# 여러 봇 닉네임을 쉼표로 구분하여 리스트로 변환 (예: "밀키웨이 봇,싹둑,나이트봇")
BOT_NICKNAMES = [name.strip() for name in os.getenv("BOT_NICKNAMES", "밀키웨이 봇").split(',')]

# 채팅 전송 딜레이 (초 단위, 기본값 0.1초)
CHAT_DELAY = float(os.getenv("CHAT_DELAY", "0.1"))

# 채널당 최대 인사말 등록 개수
MAX_GREETINGS_PER_CHANNEL = int(os.getenv("MAX_GREETINGS_PER_CHANNEL", "30"))

# 채널당 최대 명령어 등록 개수
MAX_COMMANDS_PER_CHANNEL = int(os.getenv("MAX_COMMANDS_PER_CHANNEL", "100"))

# 명령어 이름 최대 글자 수
MAX_COMMAND_NAME_CHARS = int(os.getenv("MAX_COMMAND_NAME_CHARS", "100"))

# 치지직 채팅 1회 전송 기준 응답 글자 수
MAX_CHAT_RESPONSE_CHARS = int(os.getenv("MAX_CHAT_RESPONSE_CHARS", "100"))

# --- Live state polling ---
LIVE_STATE_POLL_INTERVAL_SECONDS = int(os.getenv("LIVE_STATE_POLL_INTERVAL_SECONDS", "60"))
LIVE_STATE_POLL_CONCURRENCY = int(os.getenv("LIVE_STATE_POLL_CONCURRENCY", "5"))

# --- 채팅 세션 워치독 (끊긴 채팅 세션 자동 감지/재생성) ---
SESSION_WATCHDOG_INTERVAL_SECONDS = int(os.getenv("SESSION_WATCHDOG_INTERVAL_SECONDS", "60"))

# 채널 로그 압축 백업 보관 기간 (0이면 자동 삭제하지 않음)
CHAT_LOG_BACKUP_RETENTION_DAYS = int(os.getenv("CHAT_LOG_BACKUP_RETENTION_DAYS", "30"))

# 그림 데이터 정리 주기 (기본 30분)
DRAWING_DONATION_CLEANUP_INTERVAL_SECONDS = int(os.getenv("DRAWING_DONATION_CLEANUP_INTERVAL_SECONDS", "1800"))

# 공개 그림 저장 제한: IP별 요청 수와 전체 90분 요청량
DRAWING_DONATION_SAVE_PER_MINUTE = max(1, int(os.getenv("DRAWING_DONATION_SAVE_PER_MINUTE", "5")))
DRAWING_DONATION_SAVE_PER_HOUR = max(1, int(os.getenv("DRAWING_DONATION_SAVE_PER_HOUR", "30")))
DRAWING_DONATION_SAVE_BYTE_BUDGET = max(5_000_000, int(os.getenv("DRAWING_DONATION_SAVE_BYTE_BUDGET", "128000000")))
DRAWING_DONATION_TRUST_PROXY_HEADERS = os.getenv("DRAWING_DONATION_TRUST_PROXY_HEADERS", "false").lower() == "true"

# --- 유튜브 새 영상 알림 ---
# 비어 있으면 대시보드 설정과 주기 확인을 모두 끈다.
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")
MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL = int(os.getenv("MAX_YOUTUBE_NOTIFICATIONS_PER_CHANNEL", "2"))
# 하루 48회씩 조회하므로 180개면 기본 할당량 10,000 중 8,640을 쓴다.
MAX_YOUTUBE_CHANNELS_TOTAL = int(os.getenv("MAX_YOUTUBE_CHANNELS_TOTAL", "180"))

# --- 관리자 인증 ---
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")

OPERATOR_CHANNEL_IDS = frozenset(
    part.strip() for part in os.getenv("OPERATOR_CHANNEL_IDS", "").split(",") if part.strip()
)
TAROT_DIR = BASE_DIR / "data" / "tarot"
