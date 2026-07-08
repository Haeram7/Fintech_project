-- application_channels: 동일 step에 병렬 선택지 허용
-- Supabase SQL Editor에서 실행

ALTER TABLE application_channels
    DROP CONSTRAINT IF EXISTS application_channels_announcement_id_step_order_key;

ALTER TABLE application_channels
    ADD CONSTRAINT application_channels_announcement_id_step_order_channel_name_key
    UNIQUE (announcement_id, step_order, channel_name);
