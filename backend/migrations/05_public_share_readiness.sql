-- Public cleaned share links: resolve_playback via app.resolve_share; readiness without counting a view.
create function app.cleaned_share_status(p_slug text)
  returns table (status text)
  language sql stable security definer set search_path = pg_catalog, public, pg_temp as $$
  select coalesce(j.status, 'queued')
  from public.shares s
  join public.videos v on (v.workspace_id, v.id) = (s.workspace_id, s.video_id)
  left join public.renders r
    on r.workspace_id = s.workspace_id and r.video_id = s.video_id
    and r.version_id = s.version_id and r.preset = 'mp4_1080'
  left join public.jobs j on (j.workspace_id, j.video_id, j.id) = (r.workspace_id, r.video_id, r.job_id)
  where s.slug = p_slug and s.visibility = 'link'
    and (s.expires_at is null or s.expires_at > now())
    and s.kind = 'cleaned'
    and (r.id is null or r.uri is null or j.status is distinct from 'done') $$;

alter function app.cleaned_share_status(text) owner to app_definer;
revoke execute on function app.cleaned_share_status(text) from public;
grant execute on function app.cleaned_share_status(text) to app_api;
