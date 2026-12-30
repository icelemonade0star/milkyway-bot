"""YouTube Data API 조회. 키는 URL 로그에 남지 않도록 헤더로 보낸다."""
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import unquote, urlsplit

import httpx

from app.core import config

API_BASE = "https://www.googleapis.com/youtube/v3"
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
HANDLE = re.compile(r"@[^\s/@?#&]{1,100}")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
MAX_IDS = 50


class YouTubeApiError(Exception):
    def __init__(self, status: int, reason: str = ""):
        super().__init__(f"HTTP {status} {reason}".strip())
        self.status = status
        self.reason = reason

    @property
    def quota_exceeded(self) -> bool:
        return self.status == 429 or self.reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}


@dataclass(frozen=True)
class YouTubeChannel:
    id: str
    name: str
    uploads_playlist_id: str
    image_url: str | None = None


@dataclass(frozen=True)
class YouTubeVideo:
    id: str
    title: str
    broadcast: str  # none, upcoming, live
    published_at: datetime
    started_at: datetime | None = None
    thumbnail_url: str | None = None
    duration: str | None = None  # 1:02:03 형식. 진행 중인 라이브는 없음

    @property
    def available_at(self) -> datetime:
        """예약 라이브와 최초 공개는 등록 시각이 아니라 실제 시작 시각을 쓴다."""
        return self.started_at or self.published_at


def parse_channel_reference(value: str) -> dict[str, str] | None:
    """채널 ID, @핸들 또는 유튜브 채널 주소를 channels.list 조건으로 바꾼다."""
    value = value.strip()
    if "/" in value:
        try:
            parts = urlsplit(value if "://" in value else f"https://{value}")
        except ValueError:
            return None
        if parts.scheme not in {"http", "https"} or parts.hostname not in YOUTUBE_HOSTS:
            return None
        segments = [unquote(part) for part in parts.path.split("/") if part]
        if len(segments) >= 2 and segments[0] == "channel":
            value = segments[1]
        elif segments and segments[0].startswith("@"):
            value = segments[0]
        else:
            return None
    if CHANNEL_ID.fullmatch(value):
        return {"id": value}
    if HANDLE.fullmatch(value):
        return {"forHandle": value}
    return None


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _parse_duration(value: str | None) -> str | None:
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value or "")
    if not match:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    hours += days * 24
    if not (hours or minutes or seconds):
        return None
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def _largest_image(thumbnails: dict | None) -> str | None:
    thumbnails = thumbnails or {}
    return next((thumbnails[size]["url"] for size in ("maxres", "standard", "high", "medium", "default")
                 if size in thumbnails), None)


def _parse_channel(item: dict) -> YouTubeChannel:
    snippet = item["snippet"]
    return YouTubeChannel(
        id=item["id"],
        name=snippet["title"],
        uploads_playlist_id=item["contentDetails"]["relatedPlaylists"]["uploads"],
        image_url=_largest_image(snippet.get("thumbnails")),
    )


def _parse_video(item: dict) -> YouTubeVideo | None:
    snippet = item.get("snippet") or {}
    published_at = _parse_time(snippet.get("publishedAt"))
    if not published_at:
        return None
    return YouTubeVideo(
        id=item["id"],
        title=snippet.get("title") or "새 영상",
        broadcast=snippet.get("liveBroadcastContent") or "none",
        published_at=published_at,
        started_at=_parse_time((item.get("liveStreamingDetails") or {}).get("actualStartTime")),
        thumbnail_url=_largest_image(snippet.get("thumbnails")),
        duration=_parse_duration((item.get("contentDetails") or {}).get("duration")),
    )


class YouTubeClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(
            timeout=10.0, transport=transport, headers={"X-Goog-Api-Key": config.YOUTUBE_API_KEY or ""},
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self._http.aclose()

    async def _items(self, resource: str, params: dict[str, str]) -> list[dict]:
        response = await self._http.get(f"{API_BASE}/{resource}", params=params)
        if response.status_code != 200:
            try:
                reason = response.json()["error"]["errors"][0]["reason"]
            except (ValueError, LookupError, TypeError):
                reason = ""
            raise YouTubeApiError(response.status_code, reason)
        return response.json().get("items") or []

    async def find_channel(self, reference: dict[str, str]) -> YouTubeChannel | None:
        items = await self._items("channels", {"part": "snippet,contentDetails", **reference})
        return _parse_channel(items[0]) if items else None

    async def channels(self, channel_ids: list[str]) -> dict[str, YouTubeChannel]:
        found = {}
        for start in range(0, len(channel_ids), MAX_IDS):
            for item in await self._items("channels", {
                "part": "snippet,contentDetails", "id": ",".join(channel_ids[start:start + MAX_IDS]),
            }):
                found[item["id"]] = _parse_channel(item)
        return found

    async def recent_video_ids(self, playlist_id: str) -> list[str]:
        try:
            items = await self._items("playlistItems", {
                "part": "contentDetails", "playlistId": playlist_id, "maxResults": str(MAX_IDS),
            })
        except YouTubeApiError as exc:
            # 공개 영상이 하나도 없는 채널은 업로드 목록이 404로 응답한다.
            if exc.status == 404:
                return []
            raise
        return [item["contentDetails"]["videoId"] for item in items]

    async def videos(self, video_ids: list[str]) -> dict[str, YouTubeVideo]:
        found = {}
        for start in range(0, len(video_ids), MAX_IDS):
            for item in await self._items("videos", {
                "part": "snippet,contentDetails,liveStreamingDetails", "id": ",".join(video_ids[start:start + MAX_IDS]),
            }):
                if video := _parse_video(item):
                    found[video.id] = video
        return found
