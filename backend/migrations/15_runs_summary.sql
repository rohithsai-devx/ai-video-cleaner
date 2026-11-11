-- 15: the whole-video summary the screen analyst writes after describing the scenes; shown in the
-- scene packet under the intent. Nullable with no default: empty means "no summary"; table-level
-- grants and the row's RLS policies already cover the column.
alter table runs add column summary text;
