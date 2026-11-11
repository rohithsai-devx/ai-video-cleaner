-- 14: the optional "what this video is for" intent, carried into the agent and its scene packet.
-- Nullable with no default: empty means "no intent given"; table-level grants and the row's RLS
-- policies already cover the column.
alter table runs add column intent text;
