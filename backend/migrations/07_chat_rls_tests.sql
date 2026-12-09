\set ON_ERROR_STOP on
insert into chats (id, workspace_id, video_id, title, created_by, next_seq) values
  ('60000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','c1','00000000-0000-0000-0000-00000000000a',1);
insert into agent_turns (id, workspace_id, video_id, chat_id, status, kind, base_rev) values
  ('70000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','60000000-0000-0000-0000-000000000001','complete','draft',1);
insert into chat_events (workspace_id, chat_id, video_id, turn_id, seq, type, data) values
  ('10000000-0000-0000-0000-000000000001','60000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','70000000-0000-0000-0000-000000000001',1,'user','{"text":"hi","mentions":[],"steer":false}');
\set ON_ERROR_STOP off

-- T28 user A sees only the W1 chat log
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
select case when (select count(*) from chats) = 1 and (select count(*) from agent_turns) = 1
            and (select count(*) from chat_events) = 1
       then 'PASS T28 user sees only own chat rows' else 'FAIL T28' end;
rollback;

-- T29 user A cannot write a chat into W2
begin; set local role app_api; select set_config('app.user_id','00000000-0000-0000-0000-00000000000a',true);
do $$ begin
  insert into chats (workspace_id, video_id, title)
  values ('10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','nope');
  raise exception 'FAIL T29 cross-tenant chat insert allowed';
exception when insufficient_privilege then raise notice 'PASS T29 cross-tenant chat rejected'; end $$;
rollback;

-- T30 worker for W1 sees the chat; a write for W2 is rejected
begin; set local role app_worker; select set_config('app.workspace_id','10000000-0000-0000-0000-000000000001',true);
do $$ begin
  assert (select count(*) from chats) = 1, 'T30a';
  begin
    insert into chats (workspace_id, video_id, title)
    values ('10000000-0000-0000-0000-000000000002','20000000-0000-0000-0000-000000000002','nope');
    raise exception 'FAIL T30b';
  exception when insufficient_privilege then null; end;
  raise notice 'PASS T30 worker chat scope';
end $$;
rollback;

-- T31 one queued or running turn per video
begin;
do $$ begin
  insert into agent_turns (workspace_id, video_id, chat_id, status, kind)
  values ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','60000000-0000-0000-0000-000000000001','queued','chat');
  begin
    insert into agent_turns (workspace_id, video_id, chat_id, status, kind)
    values ('10000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','60000000-0000-0000-0000-000000000001','running','chat');
    raise exception 'FAIL T31 second live turn allowed';
  exception when unique_violation then raise notice 'PASS T31 one live turn per video'; end;
end $$;
rollback;
