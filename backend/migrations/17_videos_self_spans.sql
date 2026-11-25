-- 17: seconds of a recording where the Stepwise tab itself was on screen.
-- Nullable: uploads from before the recorder sent marks, and captures that never hid the tab.
-- The API updates this column on confirm; video grants are column-level, so it needs its own grant.
alter table videos add column self_spans jsonb
  check (self_spans is null or jsonb_typeof(self_spans) = 'array');
grant update (self_spans) on videos to app_api;
