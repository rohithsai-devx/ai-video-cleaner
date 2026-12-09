-- Slow editor tools (look, speak_test) hand off as durable jobs when they run past 20s.
-- `result` is the tool payload the agent reads from job_status. It is not part of the public Job body.

do $$
declare
  name text;
begin
  select con.conname into name
  from pg_constraint con
  where con.conrelid = 'jobs'::regclass
    and con.contype = 'c'
    and pg_get_constraintdef(con.oid) like '%kind%'
    and pg_get_constraintdef(con.oid) like '%render%';
  if name is not null then
    execute format('alter table jobs drop constraint %I', name);
  end if;
end $$;

alter table jobs add constraint jobs_kind_check
  check (kind in ('render', 'voice', 'preprocess', 'agent'));

alter table jobs add column if not exists result jsonb;
