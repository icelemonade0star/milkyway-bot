-- 유튜브 새 영상 알림 신규 테이블. 기존 테이블과 데이터를 변경하지 않는다.
BEGIN;
CREATE TABLE IF NOT EXISTS v2_youtube_notifications (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel_id UUID NOT NULL REFERENCES v2_channels(id) ON DELETE CASCADE,
    youtube_channel_id VARCHAR(64) NOT NULL,
    youtube_channel_name VARCHAR(255) NOT NULL,
    uploads_playlist_id VARCHAR(64) NOT NULL,
    discord_channel_id VARCHAR(32) NOT NULL,
    mention VARCHAR(32),
    message VARCHAR(200),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    notify_after TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_v2_youtube_notification UNIQUE (channel_id, youtube_channel_id)
);
CREATE TABLE IF NOT EXISTS v2_youtube_notification_deliveries (
    notification_id BIGINT NOT NULL REFERENCES v2_youtube_notifications(id) ON DELETE CASCADE,
    video_id VARCHAR(32) NOT NULL,
    status VARCHAR(10) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (notification_id, video_id),
    CONSTRAINT chk_v2_youtube_delivery_status CHECK (status IN ('pending', 'success', 'failed', 'skipped'))
);
COMMIT;
