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
  duration_s      double precision check (duration_s > 0 and duration_s < 'Infinity'::float8),
  width int check (width > 0), height int check (height > 0),
  fps             double precision check (fps > 0 and fps < 'Infinity'::float8),
  poster_uri      text,
  mezz_uri        text,
  audio_uri       text,
  peaks_uri       text,
  loudness_lufs   double precision,
  error           text,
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

create table user_preferences (
  workspace_id uuid not null,
  user_id      uuid not null,
  prefs        jsonb not null check (jsonb_typeof(prefs) = 'object'),
  updated_at   timestamptz not null default now(),
  primary key (workspace_id, user_id),
  foreign key (workspace_id, user_id) references workspace_members (workspace_id, user_id) on delete cascade
);

create table edit_versions (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  parent_id    uuid,
  n            int not null check (n > 0),
  name         text not null check (length(name) between 1 and 80),
  author       text not null check (author in ('agent', 'user')),
  created_by   uuid references users on delete set null,
  doc          jsonb not null check (jsonb_typeof(doc) = 'object'),
  doc_sha      text not null,
  created_at   timestamptz not null default now(),
  unique (workspace_id, video_id, id),
  unique (video_id, n),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade,
  foreign key (workspace_id, video_id, parent_id) references edit_versions (workspace_id, video_id, id)
);

create table edit_drafts (
  workspace_id    uuid not null,
  video_id        uuid primary key,
  base_version_id uuid not null,
  rev             int not null check (rev > 0),
  doc             jsonb not null check (jsonb_typeof(doc) = 'object'),
  dirty           bool not null default false,
  history_cursor  int not null check (history_cursor > 0),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (workspace_id, video_id),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade,
  foreign key (workspace_id, video_id, base_version_id) references edit_versions (workspace_id, video_id, id)
);

create table edit_draft_revs (
  workspace_id uuid not null,
  video_id     uuid not null,
  rev          int not null check (rev > 0),
  doc          jsonb not null check (jsonb_typeof(doc) = 'object'),
  actor        text not null check (actor in ('agent', 'user')),
  turn_id      uuid,
  history_pos  int check (history_pos > 0),
  created_at   timestamptz not null default now(),
  primary key (video_id, rev),
  unique (video_id, history_pos),
  foreign key (workspace_id, video_id) references edit_drafts (workspace_id, video_id) on delete cascade
);

create table jobs (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  kind         text not null check (kind in ('render', 'voice', 'preprocess')),
  subject_id   uuid not null,
  status       text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed', 'cancelled')),
  pct          int not null default 0 check (pct between 0 and 100),
  error        jsonb check (error is null or jsonb_typeof(error) = 'object'),
  cancellable  bool not null default true,
  started_at   timestamptz,
  finished_at  timestamptz,
  created_at   timestamptz not null default now(),
  unique (workspace_id, id),
  unique (workspace_id, video_id, id),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade
);
create index on jobs (video_id, kind, created_at desc);

create table voice_clips (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspaces on delete cascade,
  key          text not null,
  status       text not null default 'pending' check (status in ('pending', 'ready', 'failed')),
  text         text not null,
  voice_id     text not null,
  job_id       uuid,
  uri          text,
  dur          double precision check (dur > 0 and dur < 'Infinity'::float8),
  error        text,
  created_at   timestamptz not null default now(),
  unique (workspace_id, key),
  check (status <> 'ready' or (uri is not null and dur is not null)),
  foreign key (workspace_id, job_id) references jobs (workspace_id, id) on delete set null (job_id)
);

create table renders (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  version_id   uuid not null,
  preset       text not null check (preset in ('mp4_1080', 'mp4_720', 'gif', 'srt')),
  job_id       uuid not null,
  uri          text,
  created_at   timestamptz not null default now(),
  unique (version_id, preset),
  foreign key (workspace_id, video_id, version_id) references edit_versions (workspace_id, video_id, id) on delete cascade,
  foreign key (workspace_id, video_id, job_id) references jobs (workspace_id, video_id, id) on delete cascade
);

create table input_events (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  t            double precision not null check (t >= 0 and t < 'Infinity'::float8),
  kind         text not null check (kind in ('click', 'scroll', 'key')),
  x            double precision not null check (x between 0 and 1),
  y            double precision not null check (y between 0 and 1),
  button       text check (button in ('left', 'right', 'middle')),
  source       text not null check (source in ('extension', 'desktop', 'vision')),
  confidence   double precision not null default 1 check (confidence between 0 and 1),
  created_at   timestamptz not null default now(),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade
);
create index on input_events (video_id, t, id);

create table shares (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  version_id   uuid,
  slug         text unique not null check (slug ~ '^[A-Za-z0-9_-]{10,32}$'),
  visibility   share_vis not null default 'link',
  kind         share_kind not null default 'cleaned',
  expires_at   timestamptz,
  created_by   uuid not null references users,
  view_count   bigint not null default 0 check (view_count >= 0),
  created_at   timestamptz not null default now(),
  check (kind <> 'cleaned' or version_id is not null),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade,
  foreign key (workspace_id, video_id, version_id) references edit_versions (workspace_id, video_id, id) on delete cascade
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
create trigger edit_drafts_touch before update on edit_drafts
  for each row execute function app.touch_updated_at();
create trigger user_preferences_touch before update on user_preferences
  for each row execute function app.touch_updated_at();
