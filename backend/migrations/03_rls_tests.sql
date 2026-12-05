\set ON_ERROR_STOP on
-- seed as superuser (bypasses RLS)
insert into users (id, email) values
  ('00000000-0000-0000-0000-00000000000a','a@x.com'), ('00000000-0000-0000-0000-00000000000b','b@x.com');
insert into workspaces (id, name) values
  ('10000000-0000-0000-0000-000000000001','W1'), ('10000000-0000-0000-0000-000000000002','W2');
insert into workspace_members values
  ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','owner'),
  ('10000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000b','owner');
insert into videos (id, workspace_id, owner_id, status, raw_uri) values
  ('20000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','ready','gs://r1'),
  ('20000000-0000-0000-0000-000000000002','10000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000b','ready','gs://r2');
insert into user_preferences (workspace_id, user_id, prefs)
select workspace_id, user_id, '{}' from workspace_members;
insert into edit_versions (id, workspace_id, video_id, n, name, author, doc, doc_sha) values
  ('30000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001',1,'v1','agent','{}','first'),
  ('30000000-0000-0000-0000-000000000002','10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002',1,'v1','agent','{}','second');
insert into edit_drafts (workspace_id, video_id, base_version_id, rev, doc, history_cursor)
select workspace_id, video_id, id, 1, doc, 1 from edit_versions;
insert into edit_draft_revs (workspace_id, video_id, rev, doc, actor, history_pos)
select workspace_id, video_id, rev, doc, 'agent', 1 from edit_drafts;
insert into jobs (id, workspace_id, video_id, kind, subject_id, status, pct) values
  ('40000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','render','50000000-0000-0000-0000-000000000001','done',100),
  ('40000000-0000-0000-0000-000000000002','10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','render','50000000-0000-0000-0000-000000000002','done',100);
insert into renders (id, workspace_id, video_id, version_id, preset, job_id, uri) values
  ('50000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','30000000-0000-0000-0000-000000000001','mp4_1080','40000000-0000-0000-0000-000000000001','gs://cleaned1'),
  ('50000000-0000-0000-0000-000000000002','10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','30000000-0000-0000-0000-000000000002','mp4_1080','40000000-0000-0000-0000-000000000002','gs://cleaned2');
insert into voice_clips (workspace_id, key, text, voice_id)
select id, 'same-key', 'A line', 'coral' from workspaces;
insert into input_events (workspace_id, video_id, t, kind, x, y, source)
select workspace_id, id, 1, 'click', 0.25, 0.5, 'extension' from videos;
insert into shares (workspace_id, video_id, slug, created_by, kind, expires_at) values
  ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','okslug_00001','00000000-0000-0000-0000-00000000000a','raw', null),
  ('10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','oldslug_0001','00000000-0000-0000-0000-00000000000b','raw', now() - interval '1 day');
insert into outbox (workspace_id, video_id, queue, task_id, payload) values
  ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','preprocess','t1','{}'),
  ('10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','preprocess','t2','{}');
\set ON_ERROR_STOP off

-- T1 user A sees only W1
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
do $$ begin
  assert (select count(*) from videos) = 1 and (select count(*) from shares) = 1
     and (select count(*) from workspaces) = 1 and (select count(*) from users) = 1, 'T1 leak';
  raise notice 'PASS T1 user sees only own workspace rows'; end $$;
rollback;

-- T2 user A cannot insert into W2
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
do $$ begin
  insert into videos (workspace_id, owner_id) values ('10000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000a');
  raise exception 'FAIL T2 cross-tenant insert allowed';
exception when insufficient_privilege then raise notice 'PASS T2 cross-tenant insert rejected: %', sqlerrm; end $$;
rollback;

-- T3 no identity -> nothing
begin; set local role app_api;
do $$ begin assert (select count(*) from videos) = 0 and (select count(*) from shares) = 0, 'T3';
  raise notice 'PASS T3 unset identity sees 0 rows'; end $$;
rollback;

-- T4 user A cannot update a W2 video (0 rows)
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
do $$ declare n int; begin
  update videos set title = 'x' where id = '20000000-0000-0000-0000-000000000002'; get diagnostics n = row_count;
  assert n = 0, 'T4a';
  raise notice 'PASS T4 cross-tenant update touches 0 rows'; end $$;
rollback;

-- T5 worker scoped to W1
begin; set local role app_worker; select set_config('app.workspace_id','10000000-0000-0000-0000-000000000001',true);
do $$ declare n int; begin
  assert (select count(*) from videos) = 1, 'T5a';
  update videos set context_uri = 'gs://x' where id = '20000000-0000-0000-0000-000000000002'; get diagnostics n = row_count;
  assert n = 0, 'T5b';
  begin
    insert into provider_calls (workspace_id, video_id, stage, provider, ok)
    values ('10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','transcribe','x',true);
    raise exception 'FAIL T5c';
  exception when insufficient_privilege then null; end;
  raise notice 'PASS T5 worker confined to its workspace'; end $$;
rollback;

-- T12 public share
begin; set local role app_api;
select case when count(*) = 1 then 'PASS T12a live link resolves' else 'FAIL T12a' end from app.resolve_share('okslug_00001');
select case when count(*) = 0 then 'PASS T12b expired link does not resolve' else 'FAIL T12b' end from app.resolve_share('oldslug_0001');
rollback;

-- T12c raw links resolve before render; cleaned links resolve nothing until renders exist
begin;
update videos set status = 'uploaded' where id = '20000000-0000-0000-0000-000000000001';
insert into shares (workspace_id, video_id, slug, created_by, kind, version_id) values
  ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','rawslug_00001','00000000-0000-0000-0000-00000000000a','raw',null),
  ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','cleanedslug_01','00000000-0000-0000-0000-00000000000a','cleaned','30000000-0000-0000-0000-000000000001');
set local role app_api;
select case when count(*) = 1 then 'PASS T12c raw link resolves before ready' else 'FAIL T12c raw' end
  from app.resolve_share('rawslug_00001');
select case when count(*) = 1 then 'PASS T12c cleaned link resolves its export' else 'FAIL T12c cleaned' end
  from app.resolve_share('cleanedslug_01') where uri = 'gs://cleaned1';
reset role;
update jobs set status = 'running' where id = '40000000-0000-0000-0000-000000000001';
set local role app_api;
select case when count(*) = 0 then 'PASS T12c cleaned link does not resolve yet' else 'FAIL T12c cleaned' end
  from app.resolve_share('cleanedslug_01');
rollback;

-- T13 create_workspace
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
select app.create_workspace('W3') is not null as created;
select case when count(*) = 2 then 'PASS T13 creator now sees 2 workspaces' else 'FAIL T13 ' || count(*) end from workspaces;
rollback;
begin; set local role app_api;
do $$ begin perform app.create_workspace('W4'); raise exception 'FAIL T13b';
exception when insufficient_privilege then raise notice 'PASS T13b anonymous cannot create workspace'; end $$;
rollback;

-- T14 relay sees all outbox rows, nothing else
begin; set local role app_relay;
select case when count(*) = 2 then 'PASS T14a relay drains all workspaces' else 'FAIL T14a' end from outbox;
do $$ begin perform 1 from videos; raise exception 'FAIL T14b';
exception when insufficient_privilege then raise notice 'PASS T14b relay cannot read videos'; end $$;
rollback;

-- T15 owner obeys policies (FORCE)
begin; set local role app_owner;
select case when count(*) = 0 then 'PASS T15 table owner sees 0 rows (FORCE)' else 'FAIL T15' end from videos;
rollback;

-- T17 CI guard: every public table has RLS enabled and forced
select case when count(*) = 0 then 'PASS T17 all tables enabled+forced' else 'FAIL T17 ' || string_agg(relname, ',') end
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relkind = 'r' and not (c.relrowsecurity and c.relforcerowsecurity);

-- T18 transaction-local identity does not leak to the next transaction on the same connection
begin; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true); commit;
begin; set local role app_api;
select case when app.uid() is null and (select count(*) from videos) = 0 then 'PASS T18 identity cleared after commit' else 'FAIL T18' end;
rollback;

-- T19 concurrent CAS: the second identical compare-and-set finds 0 rows
begin; set local role app_worker; select set_config('app.workspace_id','10000000-0000-0000-0000-000000000001',true);
do $$ declare n1 int; n2 int; begin
  update videos set status = 'failed' where id = '20000000-0000-0000-0000-000000000001' and status = 'ready'; get diagnostics n1 = row_count;
  update videos set status = 'failed' where id = '20000000-0000-0000-0000-000000000001' and status = 'ready'; get diagnostics n2 = row_count;
  assert n1 = 1 and n2 = 0, 'T19'; raise notice 'PASS T19 CAS wins once'; end $$;
rollback;

-- AUTH (user_credentials + definer functions)
-- T20 app_api cannot read password hashes directly
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
do $$ begin perform 1 from user_credentials; raise exception 'FAIL T20 app_api can select user_credentials';
exception when insufficient_privilege then raise notice 'PASS T20 app_api cannot select user_credentials'; end $$;
rollback;

-- T21 register then look up: credentials_for returns the stored hash for that user
begin; set local role app_api;
do $$ declare uid uuid; r record; begin
  uid := app.register_credentials('new@x.com', 'New', 'argon2-hash-1');
  select * into r from app.credentials_for('NEW@x.com');
  assert r.user_id = uid and r.password_hash = 'argon2-hash-1', 'FAIL T21 credentials_for mismatch';
  assert (select count(*) from app.credentials_for('nobody@x.com')) = 0, 'FAIL T21b unknown email returned a row';
  raise notice 'PASS T21 credentials_for returns the registered hash'; end $$;
rollback;

-- T22 a second register for the same email is rejected
begin; set local role app_api;
do $$ begin
  perform app.register_credentials('dup@x.com', 'Dup', 'h1');
  perform app.register_credentials('DUP@x.com', 'Dup', 'h2');
  raise exception 'FAIL T22 duplicate register accepted';
exception when unique_violation then raise notice 'PASS T22 duplicate register rejected'; end $$;
rollback;

-- T23 workers cannot use the credential functions or table
begin; set local role app_worker;
do $$ begin perform 1 from app.credentials_for('a@x.com'); raise exception 'FAIL T23 worker can read credentials';
exception when insufficient_privilege then raise notice 'PASS T23 worker cannot read credentials'; end $$;
rollback;

-- T25 self_spans: the owner can set it, another workspace's api user cannot.
-- The check runs after reset role: as user a, workspace 2's row is invisible, so a count there proves nothing.
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
update videos set self_spans = '[[0, 1.5]]'::jsonb where id = '20000000-0000-0000-0000-000000000001';
update videos set self_spans = '[[0, 2]]'::jsonb where id = '20000000-0000-0000-0000-000000000002';
reset role;
do $$ begin
  assert (select self_spans from videos where id = '20000000-0000-0000-0000-000000000001') = '[[0, 1.5]]'::jsonb,
    'FAIL T25 owner update did not store self_spans';
  assert (select self_spans from videos where id = '20000000-0000-0000-0000-000000000002') is null,
    'FAIL T25 another workspace self_spans was written';
  raise notice 'PASS T25 owner can set self_spans; another workspace cannot';
end $$;
rollback;

-- T27 edits, jobs and media obey the same scope, with preferences private even to a co-member.
begin;
insert into workspace_members values
  ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000b','member');
insert into user_preferences (workspace_id, user_id, prefs) values
  ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000b','{}');
set local role app_api;
select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
do $$ begin
  assert (select count(*) from user_preferences) = 1 and (select count(*) from edit_versions) = 1
    and (select count(*) from edit_drafts) = 1 and (select count(*) from edit_draft_revs) = 1
    and (select count(*) from jobs) = 1 and (select count(*) from renders) = 1
    and (select count(*) from voice_clips) = 1 and (select count(*) from input_events) = 1, 'T27a leak';
  begin
    update edit_versions set name = 'changed';
    raise exception 'FAIL T27b version changed';
  exception when insufficient_privilege then null; end;
  begin
    update edit_drafts set base_version_id = '30000000-0000-0000-0000-000000000002';
    raise exception 'FAIL T27c accepted version from another workspace';
  exception when foreign_key_violation then null; end;
  raise notice 'PASS T27a editor rows scoped, T27b versions immutable, T27c composite FK';
end $$;
reset role;
set local role app_worker;
select set_config('app.workspace_id','10000000-0000-0000-0000-000000000002',true);
do $$ begin
  assert (select count(*) from user_preferences) = 1 and (select count(*) from edit_versions) = 1
    and (select count(*) from edit_drafts) = 1 and (select count(*) from edit_draft_revs) = 1
    and (select count(*) from jobs) = 1 and (select count(*) from renders) = 1
    and (select count(*) from voice_clips) = 1 and (select count(*) from input_events) = 1, 'T27d worker scope';
  raise notice 'PASS T27d worker sees only its workspace editor rows';
end $$;
rollback;

-- T24 child composite FKs: a provider call or outbox row cannot pair W1 with a W2 video
begin;
do $$ begin
  insert into provider_calls (workspace_id, video_id, stage, provider, ok) values
    ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000002','tts','x',true);
  raise exception 'FAIL T24a cross-workspace provider_calls.video_id accepted';
exception when foreign_key_violation then raise notice 'PASS T24a provider_calls composite FK'; end $$;
do $$ begin
  insert into outbox (workspace_id, video_id, queue, task_id, payload) values
    ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000002','render','t3','{}');
  raise exception 'FAIL T24b cross-workspace outbox.video_id accepted';
exception when foreign_key_violation then raise notice 'PASS T24b outbox composite FK'; end $$;
rollback;

-- T26 videos checks: capture_surface vocabulary; drafting/ready need raw_uri; outbox queue vocabulary
begin;
do $$ begin
  update videos set capture_surface = 'tab' where id = '20000000-0000-0000-0000-000000000001';
  raise exception 'FAIL T26a bad capture_surface accepted';
exception when check_violation then raise notice 'PASS T26a capture_surface outside browser|window|monitor rejected'; end $$;
do $$ begin
  update videos set capture_surface = 'monitor', intent = 'demo', settings = '{"voice":"ai"}'
   where id = '20000000-0000-0000-0000-000000000001';
  raise notice 'PASS T26b capture_surface monitor + intent + settings accepted'; end $$;
do $$ begin
  insert into videos (workspace_id, owner_id, status) values
    ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','drafting');
  raise exception 'FAIL T26c drafting without raw_uri accepted';
exception when check_violation then raise notice 'PASS T26c drafting without raw_uri rejected'; end $$;
do $$ begin
  insert into outbox (workspace_id, video_id, queue, task_id, payload) values
    ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','fix','t4','{}');
  raise exception 'FAIL T26d unknown queue accepted';
exception when check_violation then raise notice 'PASS T26d unknown outbox queue rejected'; end $$;
rollback;
