-- 自然发现花园 FastAPI 业务库建表设计（PostgreSQL 16+）
--
-- 范围：FastAPI 主应用实际使用的 5 张业务表 + 账号登录用的 3 张表。
-- 说明：
--   * 业务表在 public schema（应用默认 search_path）；账号表在 wonder schema。
--   * 账号直接拥有观察和收藏（user_id），不经过 children；children 表属于历史设计，已不再维护。
--   * 图片文件存阿里云 OSS，media 表只存 object_key、image_url 等元数据。
--   * 该脚本用于全新环境初始化；已有库不要重跑，按 doc/FastAPI数据库结构与迁移.md 处理。

BEGIN;

-- ============ 账号（wonder schema，auth.py 直接 SQL 访问） ============

CREATE SCHEMA IF NOT EXISTS wonder;

CREATE TABLE IF NOT EXISTS wonder.accounts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    wechat_openid text UNIQUE CHECK (btrim(wechat_openid) <> ''),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS wonder.auth_credentials (
    account_id bigint PRIMARY KEY REFERENCES wonder.accounts(id) ON DELETE CASCADE,
    email text NOT NULL UNIQUE CHECK (email <> '' AND email = lower(email)),
    password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%')
);

CREATE TABLE IF NOT EXISTS wonder.auth_sessions (
    token_digest bytea PRIMARY KEY CHECK (octet_length(token_digest) = 32),
    account_id bigint NOT NULL REFERENCES wonder.accounts(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS auth_sessions_account_idx ON wonder.auth_sessions (account_id);
CREATE INDEX IF NOT EXISTS auth_sessions_expiry_idx ON wonder.auth_sessions (expires_at);

-- ============ 物种目录（跨账户共用） ============

CREATE TABLE IF NOT EXISTS public.species (
    species_id varchar(100) PRIMARY KEY,              -- 如 inat_14621、bird_001
    common_name varchar(200),
    scientific_name varchar(200),
    category varchar(40),                              -- 如 bird
    source varchar(40) NOT NULL,                       -- inaturalist / mock / legacy
    external_id varchar(100),                          -- iNaturalist taxon id
    summary text,                                      -- 原文简介
    source_url text,                                   -- 资料来源链接
    CONSTRAINT uq_species_source_external_id UNIQUE (source, external_id)
);

-- ============ 观察 ============

CREATE TABLE IF NOT EXISTS public.observations (
    observation_id varchar(40) PRIMARY KEY,            -- obs_xxxx
    user_id varchar(100) NOT NULL,                     -- 归属账户（account_id 字符串，或 demo_user）
    device_id varchar(100) NOT NULL,                   -- mobile_<account_id> 或 cam_demo_001
    capture_id varchar(120) NOT NULL,                  -- 同一次拍摄幂等键
    status varchar(40) NOT NULL DEFAULT 'queued',
    captured_at timestamptz NOT NULL,
    location json,
    reported_name varchar(120),                        -- 设备上报的原始名称
    recognition_status varchar(40),                    -- pending/matched/unmatched/ambiguous/unavailable/no_result/mock
    species_id varchar(100) REFERENCES public.species(species_id),
    common_name varchar(200),
    scientific_name varchar(200),
    confidence double precision,
    visible_evidence json,
    summary text,
    prompt json,
    recognizer_provider varchar(80),                   -- hardware / mock
    agent_state json,                                  -- 工作流内部状态快照
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_observation_device_capture UNIQUE (device_id, capture_id)
);
CREATE INDEX IF NOT EXISTS ix_observations_user_id ON public.observations (user_id);
CREATE INDEX IF NOT EXISTS ix_observations_device_id ON public.observations (device_id);
CREATE INDEX IF NOT EXISTS ix_observations_status ON public.observations (status);

-- ============ 媒体（图片元数据，文件在 OSS） ============

CREATE TABLE IF NOT EXISTS public.media (
    media_id varchar(40) PRIMARY KEY,                  -- med_xxxx
    device_id varchar(100) NOT NULL,
    observation_id varchar(40) REFERENCES public.observations(observation_id),
    capture_id varchar(120) NOT NULL,
    object_key varchar(500) NOT NULL UNIQUE,           -- OSS 对象路径
    image_url text,                                    -- 长期图片地址 https://Bucket.Endpoint/ObjectKey
    media_type varchar(20) NOT NULL,                   -- image / audio / video
    content_type varchar(120) NOT NULL,
    size_bytes integer NOT NULL,
    upload_token_hash varchar(64),                     -- 本地存储模式上传令牌哈希（OSS 模式为空）
    upload_expires_at timestamptz,
    uploaded_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_media_device_capture_type UNIQUE (device_id, capture_id, media_type)
);
CREATE INDEX IF NOT EXISTS ix_media_device_id ON public.media (device_id);
CREATE INDEX IF NOT EXISTS ix_media_capture_id ON public.media (capture_id);
CREATE INDEX IF NOT EXISTS ix_media_observation_id ON public.media (observation_id);

-- ============ 收藏（现有花园表，按用户+物种去重） ============

CREATE TABLE IF NOT EXISTS public.garden_entries (
    garden_entry_id varchar(40) PRIMARY KEY,           -- garden_xxxx
    user_id varchar(100) NOT NULL,
    species_id varchar(100) NOT NULL REFERENCES public.species(species_id),
    common_name varchar(200) NOT NULL,
    scientific_name varchar(200),
    zone_id varchar(80) NOT NULL DEFAULT 'forest',
    x double precision NOT NULL DEFAULT 0.5,
    y double precision NOT NULL DEFAULT 0.5,
    first_observation_id varchar(40) NOT NULL REFERENCES public.observations(observation_id),
    observation_count integer NOT NULL DEFAULT 1,      -- 已确认入园的观察次数，不是拍摄总次数
    added_at timestamptz NOT NULL DEFAULT now(),
    last_observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_garden_user_species UNIQUE (user_id, species_id)
);
CREATE INDEX IF NOT EXISTS ix_garden_entries_user_id ON public.garden_entries (user_id);

-- ============ 观察消息 ============

CREATE TABLE IF NOT EXISTS public.agent_messages (
    message_id varchar(40) PRIMARY KEY,                -- msg_xxxx
    observation_id varchar(40) NOT NULL REFERENCES public.observations(observation_id) ON DELETE CASCADE,
    speaker varchar(30) NOT NULL,                      -- system / agent / child
    content text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_agent_messages_observation_id ON public.agent_messages (observation_id);

COMMIT;
