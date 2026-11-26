-- Fix with AI gets its own queue, so a fix never waits behind another run's agent stage.
alter table outbox drop constraint outbox_queue_check;
alter table outbox add constraint outbox_queue_check
  check (queue in ('pre-cpu','pre-io','agent','post-io','post-cpu','fix'));
