-- 16: what the review screen needs to stay truthful across fixes, undo and re-cleans.
--  videos.output_run_id  the run whose render is the video's output. A later re-clean that is
--                        cancelled or fails moves current_run_id but never this, so the Done screen
--                        keeps describing the run that made the file. Null on rows rendered before
--                        this migration: readers fall back to current_run_id.
--  runs.last_fix         the last Fix with AI outcome, {status, base_version, version, message, at},
--                        so a reloaded review screen can still show what happened.
--  proposals.origin      who made a version: agent | fix | edit | restore | approve. Null on rows
--                        saved before this migration (source still tells agent from user).
-- Table-level grants and the rows' RLS policies already cover new columns; the worker updates
-- videos and runs and inserts proposals, the API inserts proposals.
alter table videos add column output_run_id uuid;
alter table videos add foreign key (id, output_run_id) references runs (video_id, id);
alter table runs add column last_fix jsonb;
alter table proposals add column origin text
  check (origin in ('agent', 'fix', 'edit', 'restore', 'approve'));
