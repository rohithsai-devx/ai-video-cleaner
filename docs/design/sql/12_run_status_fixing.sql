-- 12: Fix with AI runs while the run is `fixing` (awaiting_review -> fixing -> awaiting_review).
-- A new enum label cannot be used in the transaction that adds it, so the transitions are in 13.
alter type run_status add value 'fixing';
