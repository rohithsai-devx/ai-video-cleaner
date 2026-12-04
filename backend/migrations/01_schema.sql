-- Baseline schema (Stepwise editor reset, docs/design/stepwise-editor.md §6 and §16).
-- Schemas: public = app tables (RLS on, see 02_rls.sql), app = helper functions.
create extension if not exists citext;
create schema if not exists app;

create type member_role   as enum ('owner','admin','member');
create type video_status  as enum ('uploading','uploaded','processing','drafting','ready','failed');
create type share_vis     as enum ('private','workspace','link');
create type share_kind    as enum ('cleaned','raw');

create table users (
  id          uuid primary key default gen_random_uuid(),
  email       citext unique not null,
  name        text,
  created_at  timestamptz not null default now()
);

-- password hashes live in their own table that no app role can read (see 02_rls.sql)
create table user_credentials (
  user_id       uuid primary key references users (id) on delete cascade,
  password_hash text not null,
  created_at    timestamptz not null default now()
);

create table workspaces (
  id          uuid primary key default gen_random_uuid(),
  name        text not null check (length(name) between 1 and 120),
  settings    jsonb not null default '{}',
  created_at  timestamptz not null default now()
);

create table workspace_members (
  workspace_id uuid not null references workspaces on delete cascade,
  user_id      uuid not null references users on delete cascade,
  role         member_role not null default 'member',
  primary key (workspace_id, user_id)
);
create index on workspace_members (user_id, workspace_id);     -- the RLS membership lookup

create table videos (
  id              uuid primary key default gen_random_uuid(),
  workspace_id    uuid not null references workspaces on delete cascade,
  owner_id        uuid not null references users,
  title           text not null default 'Untitled recording',
  status          video_status not null default 'uploading',
  raw_uri         text,
  duration_s      numeric(8,2) check (duration_s > 0),
  width int check (width > 0), height int check (height > 0), fps numeric(6,3) check (fps > 0),
  poster_uri      text,
  -- seconds where the Stepwise tab itself was on screen (the recorder cuts its own tab)
  self_spans      jsonb check (self_spans is null or jsonb_typeof(self_spans) = 'array'),
  intent          text,                        -- what this video is for, from the pre-record screen
  settings        jsonb not null default '{}'::jsonb,   -- preferences snapshot used for this recording
  context_uri     text,                        -- the context index written by preprocess
  capture_surface text check (capture_surface in ('browser','window','monitor')),   -- displaySurface
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (workspace_id, id),                   -- target for child composite FKs
  check (status not in ('uploaded','processing','drafting','ready') or raw_uri is not null)
);
create index on videos (workspace_id, created_at desc);

create table shares (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  slug         text unique not null check (slug ~ '^[A-Za-z0-9_-]{10,32}$'),
  visibility   share_vis not null default 'link',
  kind         share_kind not null default 'cleaned',
  expires_at   timestamptz,
  created_by   uuid not null references users,
  view_count   bigint not null default 0 check (view_count >= 0),
  created_at   timestamptz not null default now(),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade
);
create index on shares (video_id);

create table provider_calls (
  id           bigint generated always as identity primary key,
  workspace_id uuid not null references workspaces on delete cascade,
  video_id     uuid,
  stage        text not null,                  -- transcribe | vlm_context | tts | ...
  provider     text not null,
  model        text,
  units        numeric check (units >= 0),     -- seconds of audio, tokens, characters
  cost_usd     numeric(10,5) check (cost_usd >= 0),
  latency_ms   int check (latency_ms >= 0),
  ok           boolean not null,
  error        text,
  created_at   timestamptz not null default now(),
  -- cost history outlives the video
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete set null (video_id)
);
create index on provider_calls (workspace_id, created_at desc);
create index on provider_calls (video_id);

-- transactional outbox: rows written in the same transaction as the state change they announce
create table outbox (
  id            bigint generated always as identity primary key,
  workspace_id  uuid not null references workspaces on delete cascade,
  video_id      uuid not null,
  queue         text not null check (queue in ('preprocess','agent','voice','render')),
  task_id       text not null unique,          -- deterministic sha256 of the job identity; also the Cloud Tasks task id
  payload       jsonb not null,
  created_at    timestamptz not null default now(),
  sent_at       timestamptz,
  tries         int not null default 0,
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade
);
create index outbox_unsent on outbox (id) where sent_at is null;

-- updated_at maintained by the database, not by callers
create function app.touch_updated_at() returns trigger language plpgsql as $$
begin new.updated_at := now(); return new; end $$;
create trigger videos_touch before update on videos
  for each row execute function app.touch_updated_at();
