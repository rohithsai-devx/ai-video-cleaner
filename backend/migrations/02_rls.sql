-- ROLES. No app role has BYPASSRLS; the owner is NOLOGIN and FORCE makes even it obey policies.
-- migrate.py guards bare `create role` statements, so an existing cluster-wide role is skipped.
create role app_owner   nologin;                -- owns tables; migrations run as it (SET ROLE)
create role app_definer nologin;                -- owns the few SECURITY DEFINER functions, each with its own narrow policy
create role app_api     login;                  -- FastAPI; identity = app.user_id
create role app_worker  login;                  -- workers; identity = app.workspace_id
create role app_relay   login;                  -- outbox relay; sees only the outbox

-- identity, read from transaction-local settings; unset -> NULL -> every policy is false (fail closed)
create function app.uid()  returns uuid language sql stable
  as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;
create function app.wsid() returns uuid language sql stable
  as $$ select nullif(current_setting('app.workspace_id', true), '')::uuid $$;

-- membership helpers run as app_definer so the workspace_members policy does not recurse into itself
create function app.my_workspaces() returns setof uuid
  language sql stable security definer set search_path = pg_catalog, public, pg_temp
  as $$ select workspace_id from public.workspace_members where user_id = app.uid() $$;
create function app.has_role(ws uuid, roles member_role[]) returns boolean
  language sql stable security definer set search_path = pg_catalog, public, pg_temp
  as $$ select exists (select 1 from public.workspace_members
                       where workspace_id = ws and user_id = app.uid() and role = any (roles)) $$;

-- sign-in and workspace creation need rows before membership exists, so they go through definer functions
create function app.ensure_user(p_email citext, p_name text) returns uuid
  language sql volatile security definer set search_path = pg_catalog, public, pg_temp
  as $$ insert into public.users (email, name) values (p_email, p_name)
        on conflict (email) do update set name = coalesce(excluded.name, users.name)
        returning id $$;
create function app.create_workspace(p_name text) returns uuid
  language plpgsql volatile security definer set search_path = pg_catalog, public, pg_temp as $$
declare ws uuid;
begin
  if app.uid() is null then raise exception 'no user' using errcode = 'insufficient_privilege'; end if;
  insert into public.workspaces (name) values (p_name) returning id into ws;
  insert into public.workspace_members (workspace_id, user_id, role) values (ws, app.uid(), 'owner');
  return ws;
end $$;

-- AUTH: app_api reaches password hashes only through these two functions.
-- sign-up: upsert the user, then attach credentials; a second register raises unique_violation (primary key)
create function app.register_credentials(p_email citext, p_name text, p_hash text) returns uuid
  language plpgsql volatile security definer set search_path = pg_catalog, public, pg_temp as $$
declare uid uuid;
begin
  uid := app.ensure_user(p_email, p_name);
  insert into public.user_credentials (user_id, password_hash) values (uid, p_hash);
  return uid;
end $$;
-- sign-in: the stored hash for an email (zero rows when unknown); verification happens in the API
create function app.credentials_for(p_email citext) returns table (user_id uuid, password_hash text)
  language sql stable security definer set search_path = pg_catalog, public, pg_temp as $$
  select c.user_id, c.password_hash
  from public.users u join public.user_credentials c on c.user_id = u.id
  where u.email = p_email $$;

-- public share page: anonymous viewer, so no user id; returns only playback fields and counts the view.
-- A cleaned link opens its own version's finished 1080p export.
create function app.resolve_share(p_slug text)
  returns table (video_id uuid, title text, uri text, poster_uri text, kind share_kind)
  language sql volatile security definer set search_path = pg_catalog, public, pg_temp as $$
  update public.shares s set view_count = s.view_count + 1
  from public.videos v left join public.renders r
    on r.workspace_id = v.workspace_id and r.video_id = v.id and r.preset = 'mp4_1080'
  left join public.jobs j on (j.workspace_id, j.video_id, j.id) = (r.workspace_id, r.video_id, r.job_id)
  where s.slug = p_slug and s.visibility = 'link'
    and (s.expires_at is null or s.expires_at > now())
    and (v.workspace_id, v.id) = (s.workspace_id, s.video_id)
    and ((s.kind = 'raw' and v.raw_uri is not null)
      or (s.kind = 'cleaned' and r.version_id = s.version_id and r.uri is not null and j.status = 'done'))
  returning v.id, v.title, case when s.kind = 'raw' then v.raw_uri else r.uri end, v.poster_uri, s.kind $$;

alter function app.my_workspaces()                          owner to app_definer;
alter function app.has_role(uuid, member_role[])             owner to app_definer;
alter function app.ensure_user(citext, text)                 owner to app_definer;
alter function app.create_workspace(text)                   owner to app_definer;
alter function app.register_credentials(citext, text, text) owner to app_definer;
alter function app.credentials_for(citext)                  owner to app_definer;
alter function app.resolve_share(text)                      owner to app_definer;
revoke execute on all functions in schema app from public;
grant usage on schema app to app_api, app_worker, app_relay, app_definer;
grant execute on function app.uid(), app.wsid()                    to app_api, app_worker, app_definer;
grant execute on function app.my_workspaces(), app.has_role(uuid, member_role[]) to app_api;
grant execute on function app.ensure_user(citext, text), app.create_workspace(text),
                          app.register_credentials(citext, text, text), app.credentials_for(citext),
                          app.resolve_share(text)                   to app_api;

-- OWNERSHIP + RLS ON EVERY TABLE
do $$
declare t text;
begin
  foreach t in array array['users','user_credentials','workspaces','workspace_members','videos',
                           'user_preferences','edit_versions','edit_drafts','edit_draft_revs',
                           'jobs','voice_clips','renders','input_events','shares','provider_calls','outbox'] loop
    execute format('alter table public.%I owner to app_owner', t);
    execute format('alter table public.%I enable row level security', t);
    execute format('alter table public.%I force row level security', t);
  end loop;
end $$;
alter type member_role owner to app_owner;

-- TABLE PRIVILEGES (RLS narrows rows; GRANT narrows verbs)
revoke all on all tables in schema public from public;
grant usage on schema public to app_api, app_worker, app_relay, app_definer;
grant select, update (name)                                on users              to app_api;
grant select, update (name, settings)                      on workspaces         to app_api;
grant select, insert, update (role), delete                on workspace_members  to app_api;
grant select, insert, update (title, status, raw_uri, duration_s, width, height, fps, poster_uri,
                              self_spans, intent, capture_surface), delete
                                                           on videos             to app_api;
grant select, insert, update (visibility, expires_at), delete on shares          to app_api;
grant select                                               on provider_calls     to app_api;
grant insert                                               on outbox             to app_api, app_worker;
grant select                                               on workspaces         to app_worker;
grant select, update                                       on videos             to app_worker;
grant select, insert                                       on provider_calls     to app_worker;
grant select, update (sent_at, tries)                      on outbox             to app_relay;
grant select                                               on workspace_members  to app_definer;
grant select, insert, update (name)                        on users              to app_definer;
grant insert, select                                       on workspaces         to app_definer;
grant insert                                               on workspace_members  to app_definer;
grant select, update (view_count)                          on shares             to app_definer;
grant select                                               on videos             to app_definer;
grant select, insert                                       on user_credentials   to app_definer;
grant select, insert, update (prefs) on user_preferences to app_api;
grant select on user_preferences to app_worker;
grant select, insert on edit_versions to app_api, app_worker;
grant select, insert, update (base_version_id, rev, doc, dirty, history_cursor)
  on edit_drafts to app_api, app_worker;
grant select, insert, update (history_pos), delete on edit_draft_revs to app_api, app_worker;
grant select, insert, update (status, pct, error, cancellable, started_at, finished_at)
  on jobs to app_api, app_worker;
grant select, insert, update (status, job_id, uri, dur, error) on voice_clips to app_api, app_worker;
grant select, insert on renders to app_api, app_worker;
grant update (job_id, uri) on renders to app_api;
grant update (uri) on renders to app_worker;
grant select, insert on input_events to app_api, app_worker;
grant select (workspace_id, video_id, id, status) on jobs to app_definer;
grant select on renders to app_definer;
-- user_credentials: no grant to app_api, app_worker or app_relay

-- POLICIES. Shorthand: member(ws) = ws in (select app.my_workspaces()); the subselect is evaluated once per query.
-- users: yourself and people you share a workspace with
create policy u_read on users for select to app_api
  using (id = app.uid() or id in (select user_id from workspace_members));      -- members table is itself RLS-filtered
create policy u_self on users for update to app_api using (id = app.uid()) with check (id = app.uid());

-- workspaces and members
create policy ws_read  on workspaces for select to app_api using (id in (select app.my_workspaces()));
create policy ws_admin on workspaces for update to app_api
  using (app.has_role(id, '{owner,admin}')) with check (app.has_role(id, '{owner,admin}'));
create policy wm_read  on workspace_members for select to app_api using (workspace_id in (select app.my_workspaces()));
create policy wm_ins   on workspace_members for insert to app_api with check (app.has_role(workspace_id, '{owner,admin}'));
create policy wm_upd   on workspace_members for update to app_api
  using (app.has_role(workspace_id, '{owner,admin}')) with check (app.has_role(workspace_id, '{owner,admin}'));
create policy wm_del   on workspace_members for delete to app_api
  using (app.has_role(workspace_id, '{owner,admin}') or user_id = app.uid());  -- leave a workspace

-- workspace-scoped content, user context (API)
create policy v_read on videos for select to app_api using (workspace_id in (select app.my_workspaces()));
create policy v_ins  on videos for insert to app_api
  with check (workspace_id in (select app.my_workspaces()) and owner_id = app.uid());
create policy v_upd  on videos for update to app_api
  using (workspace_id in (select app.my_workspaces())) with check (workspace_id in (select app.my_workspaces()));
create policy v_del  on videos for delete to app_api
  using (owner_id = app.uid() or app.has_role(workspace_id, '{owner,admin}'));

create policy s_read on shares for select to app_api using (workspace_id in (select app.my_workspaces()));
create policy s_ins  on shares for insert to app_api
  with check (workspace_id in (select app.my_workspaces()) and created_by = app.uid());
create policy s_upd  on shares for update to app_api
  using (workspace_id in (select app.my_workspaces())) with check (workspace_id in (select app.my_workspaces()));
create policy s_del  on shares for delete to app_api using (workspace_id in (select app.my_workspaces()));

create policy pc_read on provider_calls for select to app_api using (app.has_role(workspace_id, '{owner,admin}'));
create policy ob_api  on outbox for insert to app_api with check (workspace_id in (select app.my_workspaces()));

create policy prefs_own on user_preferences for all to app_api
  using (workspace_id in (select app.my_workspaces()) and user_id = app.uid())
  with check (workspace_id in (select app.my_workspaces()) and user_id = app.uid());
create policy ev_read on edit_versions for select to app_api using (workspace_id in (select app.my_workspaces()));
create policy ev_insert on edit_versions for insert to app_api
  with check (workspace_id in (select app.my_workspaces()) and author = 'user' and created_by = app.uid());
create policy input_read on input_events for select to app_api using (workspace_id in (select app.my_workspaces()));
create policy input_insert on input_events for insert to app_api
  with check (workspace_id in (select app.my_workspaces()) and source in ('extension', 'desktop'));

do $$
declare t text;
begin
  foreach t in array array['edit_drafts','edit_draft_revs','jobs','voice_clips','renders'] loop
    execute format('create policy tenant_api on public.%I for all to app_api
      using (workspace_id in (select app.my_workspaces()))
      with check (workspace_id in (select app.my_workspaces()))', t);
  end loop;
  foreach t in array array['user_preferences','edit_versions','edit_drafts','edit_draft_revs',
                           'jobs','voice_clips','renders','input_events'] loop
    execute format('create policy tenant_worker on public.%I for all to app_worker
      using (workspace_id = app.wsid()) with check (workspace_id = app.wsid())', t);
  end loop;
end $$;

-- worker context: one task = one workspace, set from the task payload
create policy w_ws   on workspaces     for select to app_worker using (id = app.wsid());
create policy w_v    on videos         for all to app_worker using (workspace_id = app.wsid()) with check (workspace_id = app.wsid());
create policy w_pc   on provider_calls for all to app_worker using (workspace_id = app.wsid()) with check (workspace_id = app.wsid());
create policy w_ob   on outbox         for insert to app_worker with check (workspace_id = app.wsid());

-- relay: drains the outbox across workspaces, nothing else (by GRANT)
create policy rl_read on outbox for select to app_relay using (true);
create policy rl_upd  on outbox for update to app_relay using (true) with check (true);

-- definer functions: each table they touch has a policy for app_definer, scoped to what the function needs
create policy d_wm   on workspace_members for select to app_definer using (true);   -- membership lookups
create policy d_wm_i on workspace_members for insert to app_definer
  with check (user_id = app.uid() and role = 'owner');                              -- create_workspace only
create policy d_ws_i on workspaces for insert to app_definer with check (true);
create policy d_ws_s on workspaces for select to app_definer using (true);         -- needed by insert ... returning
create policy d_u    on users for all to app_definer using (true) with check (true); -- ensure_user (sign-in)
create policy d_uc_s on user_credentials for select to app_definer using (true);   -- credentials_for
create policy d_uc_i on user_credentials for insert to app_definer with check (true); -- register_credentials
create policy d_s    on shares for select to app_definer
  using (visibility = 'link' and (expires_at is null or expires_at > now()));
create policy d_s_u  on shares for update to app_definer
  using (visibility = 'link' and (expires_at is null or expires_at > now())) with check (true);
create policy d_v    on videos for select to app_definer
  using (exists (select 1 from shares s where (s.workspace_id, s.video_id) = (videos.workspace_id, videos.id)));
create policy d_render on renders for select to app_definer
  using (preset = 'mp4_1080' and exists (select 1 from shares s where s.kind = 'cleaned'
    and (s.workspace_id, s.video_id, s.version_id) = (renders.workspace_id, renders.video_id, renders.version_id)));
create policy d_job on jobs for select to app_definer
  using (exists (select 1 from renders r where (r.workspace_id, r.video_id, r.job_id) =
    (jobs.workspace_id, jobs.video_id, jobs.id)));
