import re

from pydantic import BaseModel, Field, field_validator


class YouTubeNotificationTarget(BaseModel):
    discord_channel_id: str
    mention: str | None = None
    message: str | None = Field(default=None, max_length=200)

    @field_validator("discord_channel_id")
    @classmethod
    def validate_discord_channel_id(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[0-9]{15,20}", value):
            raise ValueError("디스코드 채널 ID는 15~20자리 숫자로 입력해주세요.")
        return value

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @field_validator("mention")
    @classmethod
    def validate_mention(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if value in {"@everyone", "@here"}:
            return value
        if role := re.fullmatch(r"(?:<@&)?([0-9]{15,20})>?", value):
            return f"<@&{role[1]}>"
        raise ValueError("멘션은 비워두거나 @everyone, @here, 역할 ID 중 하나를 입력해주세요.")


class YouTubeNotificationCreateRequest(YouTubeNotificationTarget):
    youtube_channel: str = Field(min_length=1, max_length=300)


class YouTubeNotificationUpdateRequest(YouTubeNotificationTarget):
    key: str = Field(min_length=1, max_length=64)
    is_active: bool
