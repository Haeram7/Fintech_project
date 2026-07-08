-- create_bizinfo_tables.sql
-- 기업마당(Bizinfo) 지원사업 DB 스키마 (Supabase SQL Editor에서 실행)
-- 파괴적 DROP 없음 — IF NOT EXISTS 기반으로 재실행 안전
--
-- 실행 순서: 이 파일 전체를 한 번 실행
-- 이후: uv run python RM_AI_agent_projects/code/build_bizinfo_db.py

-- ── 1. support_programs (지원사업) ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS support_programs (
    program_id        BIGSERIAL PRIMARY KEY,
    program_name      TEXT NOT NULL,
    support_type      TEXT NOT NULL DEFAULT 'other'
                      CHECK (support_type IN ('loan', 'guarantee', 'subsidy', 'voucher', 'other')),
    institution_name  TEXT,
    target_summary    TEXT,
    region_scope      TEXT,
    is_active         BOOLEAN NOT NULL DEFAULT true,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (program_name)
);

CREATE INDEX IF NOT EXISTS idx_support_programs_active
    ON support_programs (is_active, updated_at DESC);

-- ── 2. announcements (공고) ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS announcements (
    announcement_id   TEXT PRIMARY KEY,          -- API pblancId
    program_id        BIGINT NOT NULL REFERENCES support_programs(program_id) ON DELETE RESTRICT,
    announcement_name TEXT NOT NULL,             -- API pblancNm
    summary_text      TEXT,                      -- strip HTML bsnsSumryCn
    apply_period_raw  TEXT,                      -- reqstBeginEndDe
    apply_method_raw  TEXT,                      -- reqstMthPapersCn
    apply_url         TEXT,                      -- rceptEngnHmpgUrl
    detail_url        TEXT,                      -- pblancUrl
    contact_info      TEXT,                      -- refrncNm
    registered_at     TIMESTAMPTZ,               -- creatPnttm
    fetched_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_announcements_program
    ON announcements (program_id);
CREATE INDEX IF NOT EXISTS idx_announcements_registered
    ON announcements (registered_at DESC NULLS LAST);

-- ── 3. announcement_files (첨부·인쇄 파일 메타) ────────────────────────────
-- parsed_documents가 참조하는 원본 파일 테이블 (사용자 목록에 누락되어 추가)
CREATE TABLE IF NOT EXISTS announcement_files (
    file_id           BIGSERIAL PRIMARY KEY,
    announcement_id   TEXT NOT NULL REFERENCES announcements(announcement_id) ON DELETE CASCADE,
    file_name         TEXT,
    file_url          TEXT NOT NULL,
    file_kind         TEXT NOT NULL DEFAULT 'attachment'
                      CHECK (file_kind IN ('attachment', 'print')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (announcement_id, file_url)
);

CREATE INDEX IF NOT EXISTS idx_announcement_files_announcement
    ON announcement_files (announcement_id);

-- ── 4. parsed_documents (PDF/HWP 파싱 원문) ────────────────────────────────
-- 수정: file_id PK 중복 → parsed_id(PK) + source_file_id(FK)로 분리
CREATE TABLE IF NOT EXISTS parsed_documents (
    parsed_id         BIGSERIAL PRIMARY KEY,
    announcement_id   TEXT NOT NULL REFERENCES announcements(announcement_id) ON DELETE CASCADE,
    source_file_id    BIGINT REFERENCES announcement_files(file_id) ON DELETE SET NULL,
    file_name         TEXT,
    file_url          TEXT,
    extracted_text    TEXT,
    parsed_at         TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_parsed_documents_announcement
    ON parsed_documents (announcement_id);

-- ── 5. announcement_details (구조화 상세 — PDF 파싱 2단계) ────────────────
CREATE TABLE IF NOT EXISTS announcement_details (
    detail_id             BIGSERIAL PRIMARY KEY,
    announcement_id       TEXT NOT NULL UNIQUE REFERENCES announcements(announcement_id) ON DELETE CASCADE,
    eligibility_text      TEXT,
    benefit_summary       TEXT,
    exception_notes       TEXT,
    industry_rules_text   TEXT,
    region_requirement    TEXT,
    support_type          TEXT CHECK (support_type IN ('loan', 'guarantee', 'subsidy', 'voucher', 'other')),
    min_business_age      INT,
    max_employees         INT,
    max_loan_limit        BIGINT,
    is_nationwide         BOOLEAN,
    eligible_region_tags  JSONB NOT NULL DEFAULT '[]'::jsonb,
    apply_start_date      DATE,
    apply_end_date        DATE,
    apply_period_note     TEXT,
    parsed_at             TIMESTAMPTZ,
    parse_source          TEXT
);

-- ── 6. required_documents (구비서류) ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS required_documents (
    doc_id              BIGSERIAL PRIMARY KEY,
    announcement_id     TEXT NOT NULL REFERENCES announcements(announcement_id) ON DELETE CASCADE,
    doc_group           TEXT NOT NULL DEFAULT 'common'
                        CHECK (doc_group IN ('common', 'conditional', 'additional')),
    doc_key             TEXT NOT NULL,
    doc_name            TEXT NOT NULL,
    doc_name_raw        TEXT,
    is_mandatory        BOOLEAN NOT NULL DEFAULT true,
    condition_note      TEXT,
    submit_to           TEXT,
    form_download_url   TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (announcement_id, doc_key)
);

CREATE INDEX IF NOT EXISTS idx_required_documents_announcement
    ON required_documents (announcement_id);

-- ── 7. application_channels (신청 경로) ──────────────────────────────────
CREATE TABLE IF NOT EXISTS application_channels (
    channel_id        BIGSERIAL PRIMARY KEY,
    announcement_id   TEXT NOT NULL REFERENCES announcements(announcement_id) ON DELETE CASCADE,
    step_order        INT NOT NULL CHECK (step_order >= 1),
    channel_type      TEXT NOT NULL CHECK (channel_type IN ('online', 'offline', 'both')),
    channel_name      TEXT NOT NULL,
    channel_detail    TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (announcement_id, step_order, channel_name)
);

CREATE INDEX IF NOT EXISTS idx_application_channels_announcement
    ON application_channels (announcement_id, step_order);
