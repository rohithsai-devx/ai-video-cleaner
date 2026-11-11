-- 13: legal moves for `fixing`. The video stays awaiting_review throughout (no video status change);
-- cancel is allowed so a stuck fix can be abandoned like a review.
insert into run_transitions values
  ('awaiting_review','fixing'), ('fixing','awaiting_review'), ('fixing','failed'), ('fixing','cancelled');
