import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, declarative_base, mapped_column
from sqlalchemy.sql import func

Base = declarative_base()


class V2DrawingDonationSetting(Base):
    __tablename__ = "v2_drawing_donation_settings"

    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), primary_key=True)
    overlay_token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    options: Mapped[dict] = mapped_column(JSONB, nullable=False)


class V2DonationDrawing(Base):
    __tablename__ = "v2_donation_drawings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False, index=True)
    save_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    hashtag: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    recording: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # 기존 행 호환용 컬럼. 새 그림은 recording으로 재생하므로 빈 문자열을 저장한다.
    final_png: Mapped[str] = mapped_column(Text, nullable=False)
    # 저장 후 1시간의 사용 만료 시각. 만료 데이터는 주기적 정리 작업에서 삭제한다.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class V2DrawingDonationQueue(Base):
    __tablename__ = "v2_drawing_donation_queue"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    drawing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_donation_drawings.id", ondelete="CASCADE"), nullable=False)
    nickname: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="queued")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    playback: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('queued', 'playing', 'done')", name="check_drawing_donation_queue_status"),
        Index("idx_drawing_donation_queue_channel_status", "channel_id", "status", "created_at"),
    )

class V2Channel(Base):
    __tablename__ = "v2_channels"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    platform_channel_id: Mapped[str] = mapped_column(String(255), nullable=False)
    channel_name: Mapped[str] = mapped_column(String(255), nullable=False)
    profile_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("platform", "platform_channel_id", name="unique_v2_platform_channel"),
    )


class V2PlatformCredential(Base):
    __tablename__ = "v2_platform_credentials"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_token_response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("channel_id", "platform", name="unique_v2_platform_credentials_channel_platform"),
    )


class V2ChannelConfig(Base):
    __tablename__ = "v2_channel_configs"

    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), primary_key=True)
    command_prefix: Mapped[str] = mapped_column(String(10), nullable=False, default="!", server_default=text("'!'"))
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="ko", server_default=text("'ko'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class V2OverlaySetting(Base):
    __tablename__ = "v2_overlay_settings"

    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), primary_key=True)
    overlay_kind: Mapped[str] = mapped_column(String(20), primary_key=True, default="chat", server_default=text("'chat'"))
    style_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="options", server_default=text("'options'"))
    style_options: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    custom_css: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("style_mode IN ('options', 'custom')", name="check_v2_overlay_settings_style_mode"),
        CheckConstraint("overlay_kind IN ('chat', 'timer')", name="check_v2_overlay_settings_overlay_kind"),
    )


class V2OverlayPreset(Base):
    __tablename__ = "v2_overlay_presets"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    overlay_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="chat", server_default=text("'chat'"))
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    style_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="options", server_default=text("'options'"))
    style_options: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    custom_css: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("style_mode IN ('options', 'custom')", name="check_v2_overlay_presets_style_mode"),
        CheckConstraint("overlay_kind IN ('chat', 'timer')", name="check_v2_overlay_presets_overlay_kind"),
        UniqueConstraint("channel_id", "overlay_kind", "name", name="unique_v2_overlay_presets_channel_kind_name"),
        Index("idx_v2_overlay_presets_channel_kind", "channel_id", "overlay_kind"),
    )


class V2GlobalChatCommand(Base):
    __tablename__ = "v2_global_chat_commands"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    command: Mapped[str] = mapped_column(String(100), nullable=False)
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False, default="text", server_default=text("'text'"))
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default=text("5"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("command", name="unique_v2_global_chat_commands_command"),
    )


class V2ChannelChatCommand(Base):
    __tablename__ = "v2_channel_chat_commands"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    command: Mapped[str] = mapped_column(String(100), nullable=False)
    response: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False, default="text", server_default=text("'text'"))
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default=text("5"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("channel_id", "command", name="unique_v2_channel_chat_commands_channel_command"),
    )


class V2ChannelGreeting(Base):
    __tablename__ = "v2_channel_greetings"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    keyword: Mapped[str] = mapped_column(String(100), nullable=False)
    response: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("channel_id", "keyword", name="unique_v2_channel_greetings_channel_keyword"),
    )


class V2ViewerAttendance(Base):
    __tablename__ = "v2_viewer_attendance"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    platform_user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    user_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attendance_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    streak_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    last_attendance_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("channel_id", "platform_user_id", name="unique_v2_viewer_attendance_channel_user"),
    )

class V2StreamSession(Base):
    __tablename__ = "v2_stream_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stream_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str | None] = mapped_column(String(255), nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_live_response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("channel_id", "opened_at", name="unique_v2_stream_sessions_channel_opened_at"),
    )


Index("idx_v2_stream_sessions_channel_opened_at", V2StreamSession.channel_id, V2StreamSession.opened_at.desc())
Index("idx_v2_stream_sessions_open", V2StreamSession.channel_id, postgresql_where=V2StreamSession.closed_at.is_(None))


class V2ChannelLiveState(Base):
    __tablename__ = "v2_channel_live_states"

    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNKNOWN", server_default=text("'UNKNOWN'"))
    current_stream_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_stream_sessions.id", ondelete="SET NULL"), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_status: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('OPEN', 'CLOSE', 'UNKNOWN')", name="chk_v2_channel_live_states_status"),
        Index("idx_v2_channel_live_states_current_stream_session_id", "current_stream_session_id"),
    )


class V2LiveNotification(Base):
    __tablename__ = "v2_live_notifications"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    destination_platform: Mapped[str] = mapped_column(String(50), nullable=False)
    destination_channel_id: Mapped[str] = mapped_column(String(255), nullable=False)
    mention_role: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint(
            "channel_id",
            "destination_platform",
            "destination_channel_id",
            name="unique_v2_live_notifications_destination",
        ),
    )

class V2LiveNotificationDelivery(Base):
    __tablename__ = "v2_live_notification_deliveries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    notification_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("v2_live_notifications.id", ondelete="CASCADE"), nullable=False)
    stream_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_stream_sessions.id", ondelete="CASCADE"), nullable=False)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    delivery_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default=text("'pending'"))
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("notification_id", "stream_session_id", name="unique_v2_live_notification_delivery"),
        CheckConstraint("delivery_status IN ('pending', 'success', 'failed')", name="chk_v2_live_notification_deliveries_status"),
        Index("idx_v2_live_notification_deliveries_stream_session_id", "stream_session_id"),
    )


class V2YouTubeNotification(Base):
    __tablename__ = "v2_youtube_notifications"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("v2_channels.id", ondelete="CASCADE"), nullable=False)
    youtube_channel_id: Mapped[str] = mapped_column(String(64), nullable=False)
    youtube_channel_name: Mapped[str] = mapped_column(String(255), nullable=False)
    uploads_playlist_id: Mapped[str] = mapped_column(String(64), nullable=False)
    discord_channel_id: Mapped[str] = mapped_column(String(32), nullable=False)
    mention: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 비어 있으면 기본 문구를 쓴다.
    message: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("TRUE"))
    # 등록하거나 다시 켠 시각. 이전에 공개된 영상은 알리지 않는다.
    notify_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("channel_id", "youtube_channel_id", name="unique_v2_youtube_notification"),
    )


class V2YouTubeNotificationDelivery(Base):
    __tablename__ = "v2_youtube_notification_deliveries"

    notification_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("v2_youtube_notifications.id", ondelete="CASCADE"), primary_key=True)
    video_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'success', 'failed', 'skipped')", name="chk_v2_youtube_delivery_status"),
    )
