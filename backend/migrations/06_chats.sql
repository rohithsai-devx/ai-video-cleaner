-- Chat log and agent turns (docs/design/stepwise-editor.md §6 and §10).
-- One queued or running turn per video. Saved chat events are append-only.

create table chats (
  id           uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  video_id     uuid not null,
  title        text not null check (length(title) between 1 and 120),
  created_by   uuid references users on delete set null,
  next_seq     bigint not null default 0 check (next_seq >= 0),
  created_at   timestamptz not null default now(),
  unique (workspace_id, id),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade
);
create index on chats (video_id, created_at);

create table agent_turns (
  id              uuid primary key default gen_random_uuid(),
  workspace_id    uuid not null,
  video_id        uuid not null,
  chat_id         uuid not null,
  status          text not null check (status in ('queued', 'running', 'complete', 'stopped', 'failed')),
  phase           text,
  kind            text not null check (kind in ('draft', 'chat')),
  base_rev        int,
  result_rev      int,
  stop_requested  bool not null default false,
  cost_usd        numeric(10, 5) check (cost_usd is null or cost_usd >= 0),
  started_at      timestamptz,
  finished_at     timestamptz,
  created_at      timestamptz not null default now(),
  unique (workspace_id, id),
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade,
  foreign key (workspace_id, chat_id) references chats (workspace_id, id) on delete cascade
);
create unique index agent_turns_one_live on agent_turns (video_id) where status in ('queued', 'running');
create index on agent_turns (chat_id, created_at);

create table chat_events (
  workspace_id uuid not null,
  chat_id      uuid not null,
  video_id     uuid not null,
  turn_id      uuid,
  seq          bigint not null check (seq > 0),
  type         text not null check (type in (
                 'user', 'thinking', 'assistant', 'tool_use', 'tool_result',
                 'draft_change', 'ui_focus', 'subagent', 'result', 'error')),
  data         jsonb not null check (jsonb_typeof(data) = 'object'),
  created_at   timestamptz not null default now(),
  primary key (chat_id, seq),
  foreign key (workspace_id, chat_id) references chats (workspace_id, id) on delete cascade,
  foreign key (workspace_id, video_id) references videos (workspace_id, id) on delete cascade,
  foreign key (workspace_id, turn_id) references agent_turns (workspace_id, id) on delete cascade
);

revoke all on chats, agent_turns, chat_events from public;
alter table chats owner to app_owner;
alter table agent_turns owner to app_owner;
alter table chat_events owner to app_owner;
alter table chats enable row level security;
alter table agent_turns enable row level security;
alter table chat_events enable row level security;
alter table chats force row level security;
alter table agent_turns force row level security;
alter table chat_events force row level security;

grant select, insert, update (next_seq) on chats to app_api;
grant select, insert, update (next_seq) on chats to app_worker;
grant select, insert, update (stop_requested) on agent_turns to app_api;
grant select, insert, update (
  status, phase, base_rev, result_rev, stop_requested, cost_usd, started_at, finished_at
) on agent_turns to app_worker;
grant select, insert on chat_events to app_api, app_worker;

create policy chats_api on chats for all to app_api
  using (workspace_id in (select app.my_workspaces()))
  with check (workspace_id in (select app.my_workspaces()));
create policy turns_api on agent_turns for all to app_api
  using (workspace_id in (select app.my_workspaces()))
  with check (workspace_id in (select app.my_workspaces()));
create policy events_api on chat_events for all to app_api
  using (workspace_id in (select app.my_workspaces()))
  with check (workspace_id in (select app.my_workspaces()));

create policy chats_worker on chats for all to app_worker
  using (workspace_id = app.wsid()) with check (workspace_id = app.wsid());
create policy turns_worker on agent_turns for all to app_worker
  using (workspace_id = app.wsid()) with check (workspace_id = app.wsid());
create policy events_worker on chat_events for all to app_worker
  using (workspace_id = app.wsid()) with check (workspace_id = app.wsid());
