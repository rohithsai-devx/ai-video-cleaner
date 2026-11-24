# Review UX fixes: Fix with AI, suggestions, and what comes after render

Status: revised after independent review, 2026-11-24. Where this section list and the
"Revision" section below disagree, the Revision wins. Source: the UX audit workflow (31 findings verified against the code by
a separate refuting agent). The map and every finding with file:line are on the page
https://app.superset.sh/page/stepwise-review-flow-map-za5zwq (source
`docs/plan/ux/review-flow-map.html`). Finding ids below are the audit's.

## Why

Fix with AI is a long-running job, but the review screen treats it as a local action:
- **No live updates.** The screen has no SSE. It polls the run every 1.5 s and infers the outcome
  by comparing version numbers against a `fixBase` held in React state.
- **Lost outcomes.** A reload or remount loses the outcome entirely.
- **Generic failures.** Every failure reads the same, because the server's reason is never shown.
- **Questions don't survive a fix.** Each fix mints new question ids, so answers vanish.
- **Undo can destroy work.** Undo outlives later saves and discards them.
- **A crashed fix kills the run.** It fails the whole run, and the run cannot be retried.
- **Counts disagree.** Six places count "needs you" six different ways.
- **Unstable editing.** Cards flicker while typing.
- **Stale history.** "Done by AI" and the Done screen describe only the agent's first pass.

## Principles

1. **The server is the source of truth for a fix's outcome.** The review screen listens to the run's
   SSE stream (the same `useRunEvents` the run screen uses) and refetches the proposal on
   `run.proposal_ready`, `run.fix_failed` and any status change out of `fixing`.
2. **A fix never destroys user work or the run.** Answered questions survive. A failed fix leaves the
   last good version editable.
3. **One count model, everywhere.** "Needs you" means blocking problems plus unanswered questions.
   Suggestions are shown apart, can be dismissed, and never gate anything.
4. **Migrations are frozen.** Any schema change is a new numbered file with RLS untouched. Run
   status changes go only through `lifecycle.advance`.

## Wave A: backend (lanes A1 + A2, parallel, disjoint files)

### Lane A1: review API (`backend/app/runs/review.py`, `backend/app/runs/changes.py`, `backend/app/runs/router.py`, tests)

**Questions survive a fix** (journeys-01, state-spots-regenerated-by-fix):
- `save_fix` carries the base version's spots forward with their `spot_id` and `fix_id` unchanged.
- It drops only spots whose target (block or segment) the fix changed.
- New spots from the fix graph are added only for changed targets.

**Undo restores the matching questions** (state-restore-keeps-fix-spots): `restore_version` writes
`old.spots` instead of `current.spots`.

**Free-text "Send to AI" is judged by no new failures** (state-send-to-ai-binds-all-issues):
- A request with an instruction and no `issue_ids` is a whole-video user issue.
- The frontend sends it that way.
- `save_fix` must not reject it for leaving unrelated cards open.

**Reviewer suggestions stop churning** (journeys-13):
- `save_fix` keeps the base version's reviewer issues for targets the fix did not change. It reuses
  `_untouched_reviewer` and `_changed_targets`.
- Reviewer `issue_id`s become stable: a hash of `where` plus the normalised problem.

**Changes come from the latest version** (journeys-09, state-changes-frozen-to-v1):
- `changes()` lists every non-keep entry of the latest plan.
- Each entry carries `origin`: `agent` (also in v1), `fix`, `you` (a user edit or spot choice).
- Agent v1 entries that are now `keep` stay listed as `undone`.
- The new field is optional, with a default, so old consumers keep working.

**One needs-you summary from the API** (journeys-06, state-needs-you-counts-disagree): the proposal
view and the video list return `needs_you = {blocking, questions, suggestions}`, built by one helper.
- `blocking`: failed checks that are not soft.
- `questions`: open spots with no choice.
- `suggestions`: soft and reviewer items.

**Tests:**
- **A1-1.** A fix on b2 keeps the answered spot on b1, with the same `spot_id`. The choice still applies after `save_fix`.
- **A1-2.** `restore_version` to v2 returns v2's spots.
- **A1-3.** `POST /fix` with an instruction and `issue_ids=[]` is accepted when no check newly fails, even with other cards open.
- **A1-4.** A reviewer issue with the same where and problem gets the same id on two versions.
- **A1-5.** A cut added by a fix appears in `changes()` with origin `fix`. A v1 cut set back to keep is `undone`.
- **A1-6.** `needs_you` for a proposal with 1 failed hard check, 1 failed soft check, 2 open spots (1 answered) and 1 reviewer note is `{blocking:1, questions:1, suggestions:2}`.

### Lane A2: fix stage and finished output (`backend/app/pipeline/stages.py`, `backend/app/runs/lifecycle.py`, a new migration `backend/migrations/16_videos_output_run.sql`, `backend/app/videos/*`, tests)

**A failed fix never fails the run** (journeys-05, state-fix-terminal-failure-dead-end):
- `_fix` catches a terminal `ProviderError` the way it catches the other failures.
- The run moves `fixing → awaiting_review` through `lifecycle.advance`, on the base version.
- It emits `run.fix_failed` with a plain message that suggests a next step.

**Last fix outcome is persisted:**
- The last fix outcome (`landed` with its version, or `failed` with its message) is stored on the run
  as `runs.last_fix jsonb`, in the same new migration.
- The review screen can read it after a reload. Without it, a reload loses the outcome and the
  message.

**Flags follow the current version** (journeys-11, state-stale-run-flags-after-fix):
- `_fix` writes the fix output's flags to `runs.flags` in the same transaction as `save_fix`.
- `max_attempts` is cleared when no hard check fails.

**The finished video stays tied to the run that made it** (state-done-screen-wrong-run):
- A new nullable column, `videos.output_run_id`, has a composite foreign key to `runs (video_id, id)`.
- It is set when a run reaches `done` (same transaction as `output_uri`).
- The video API returns it.
- Cancelling or failing a later re-clean never clears it.
- Backfill: `update videos set output_run_id = current_run_id where output_uri is not null`.
- RLS is unchanged (same table). Add an RLS-test case only if the migration guard requires it.

**Tests:**
- **A2-1.** A terminal `ProviderError` in `_fix` leaves the run in `awaiting_review` on the base version, with `last_fix.status = failed` and a `run.fix_failed` outbox/event row.
- **A2-2.** A fix whose output has no `max_attempts` clears it from `runs.flags`.
- **A2-3.** A done run sets `output_run_id`. A cancelled re-clean leaves `output_run_id` and `output_uri` unchanged.

## Wave B: frontend (lanes B1 + B2, parallel, disjoint files). Regenerate `schema.d.ts` between waves.

Frontend lanes must follow `~/.agents/skills/vercel-react-best-practices/SKILL.md` (state,
effects, query use) and `~/.agents/skills/web-design-guidelines/SKILL.md` (copy, focus,
accessibility). They must also follow the existing layout rules (`frontend/scripts/check-layout.mjs`,
`.coding-powers/specs/phase2.md`). Tests use vitest and Testing Library, as the existing feature
tests do.

**Shared interface, fixed before both lanes start:**
- `issue-model.ts` exports `needsYouSummary({issues, spots, choices}) => {blocking, questions, suggestions}`. Lane B2 owns it; lane B1 only imports it.
- `IssuesPanel` props: `onFix(ids: string[])`, `onSend(instruction: string)`, `onDismiss(issueId)`, `pending: boolean`. `onSend` resolves `true` when the request was accepted, and the panel clears its text then.

### Lane B1: review screen state (`frontend/src/features/review/review-screen.tsx`, new `use-fix-job.ts`, `frontend/src/api/events.ts`, `frontend/src/features/runs/use-run-events.ts`, tests)

**Fix outcome from the server** (journeys-03, state-fix-outcome-lost-on-remount, journeys-15,
state-fix-failure-events-ignored):
- `events.ts` adds `run.fix_failed`, which does not close the stream.
- The review screen subscribes with `useRunEvents`.
- `use-fix-job` owns the fix lifecycle:
  - `useMutation` for `POST /fix`.
  - The previous run status lives in a ref.
  - When the status leaves `fixing`, or on `run.proposal_ready` or `run.fix_failed`, it invalidates the proposal.
  - The outcome comes from the event, or from `last_fix` after a reload.
- A failure shows the server's message plus a next step.

**Guards** (journeys-14, journeys-16, state-optimistic-fixing-overwritten):
- `fix.isPending` disables every Fix button.
- `editable` is false while fixing, and Render is disabled while fixing.
- Before any optimistic status write, call `cancelQueries(runKey)`.

**Conflicts** (state-fix-409-never-refetches):
- On a 409 `version_conflict` from `/fix` and `/restore`, take the onSave path: clear the draft and Undo, show the notice "A newer version was saved (by you, the AI, or another tab)", and refetch.
- On a 409 `not_awaiting_review`, refetch the run.

**Undo bar** (journeys-02, state-undo-fix-outlives-later-saves):
- Store `{previous, landedVersion}` when a fix lands.
- Show the bar and allow Undo only while `proposal.version === landedVersion && !dirty`, and print `landedVersion`.
- Clear it on save, on a conflict and on approve.
- After a restore, reset the draft and the undo stack.
- The bar lists what the fix changed: "Cut 1:00–1:20, reworded 2 lines", using `changes` with origin `fix`. Each item seeks on click.

**Render dialog** (journeys-10): when questions are open, the dialog lists the AI's default for each one ("At 0:42 the AI will choose: …") and offers "Render anyway" and "Answer them".

**No flicker while typing** (journeys-08, state-draft-preview-flicker):
- Debounce the draft body by 400 ms.
- Use `placeholderData: keepPreviousData`.
- Show "Checking your edit…" while the check is pending, and an inline error when the dry run fails.

**No tab snapping** (journeys-07):
- Switch to Needs you only when the playhead enters a new open spot.
- Never switch within 3 s of a manual tab change, or while a text field has focus.

**Counts:** the badge, tab and banner use `needsYouSummary` (or the API's `needs_you`):
- When something is blocking or a question is open: "{blocking} to fix · {questions} to answer".
- When nothing is blocking: "Ready to render".

**Banner and flags:** the banner shows only for the current version's failed checks, not for raw run flags.

**Tests:**
- **B1-1.** Remount during `fixing`, then a `run.proposal_ready` event: the new version is shown and editable, and the next save succeeds.
- **B1-2.** A `run.fix_failed` event shows its message.
- **B1-3.** A double click sends one POST.
- **B1-4.** After a save following a fix, the Undo bar is gone.
- **B1-5.** Typing keeps the previous cards until the debounced check returns.
- **B1-6.** Switching to Script during playback inside a spot stays on Script.

### Lane B2: panels, counts, Done screen (`frontend/src/features/review/issue-model.ts`, `issues-panel.tsx`, `frontend/src/features/runs/found-so-far.tsx` + `run-progress.ts`, `frontend/src/features/shares/done-screen.tsx`, `frontend/src/features/videos/{video-screen.tsx,past-attempts.tsx}`, `frontend/src/app/(app)/videos/[id]/video-with-share.tsx`, tests)

**One instruction box, sent on its own** (journeys-04, state-send-to-ai-binds-all-issues, state-instruction-survives-fix):
- A card's "Fix with AI" sends only its issue.
- "Send to AI" sends the instruction with no issue ids. The text clears when the request is accepted, and stays when it fails to start.

**Suggestions apart:**
- Each card's label is "Blocks rendering" or "Suggestion".
- Suggestions can be dismissed. The dismissal is kept per version in local state and never sent.
- One empty state replaces the two that render today.

**Counts:** `needsYouSummary` in `issue-model.ts`. `readySummary` on the run screen uses the API's `needs_you` and excludes undone changes.

**Done screen** (journeys-12, state-done-screen-wrong-run):
- Read stats, voice and changes from `video.output_run_id`, falling back to `current_run_id` for old rows.
- Take duration and chapters from the approved version's preview units, not from `changes`.
- Show skeletons and an error state for the stats.
- Show Past attempts for ready videos.
- "Clean again" seeds voice, voice_id, mode and fix options from the output run, and warns: "This starts over. Your earlier edits are not kept."

**Tests:**
- **B2-1.** The per-card fix sends `[id]` with no instruction. Send to AI sends `[]` plus the text, then clears it.
- **B2-2.** A dismissed suggestion is hidden and does not change the counts.
- **B2-3.** `needsYouSummary` matches A1-6's literal case.
- **B2-4.** The Done screen with `output_run_id` ≠ `current_run_id` shows the output run's stats.
- **B2-5.** "Clean again" is prefilled with the output run's voice and options.

## Out of scope (owner decision)

**"Edit this version" on a finished video.** This would start a run seeded from the rendered
proposal and skip preprocess and the agent. It needs a new run-creation path and a decision on how
a finished run re-enters review. For now this spec only fixes the "Clean again" defaults.

## Order and checks

- **Wave A:** A1 + A2, then `backend: uv run pyright app && uv run pytest -q tests ../evals/tests`.
- **Between waves:** export openapi and run `npm run gen:api`.
- **Wave B:** B1 + B2, then `frontend: npm run typecheck && npm run lint && npx vitest run && node scripts/check-layout.mjs`.
- **Commits:** one per wave.


## Revision (after independent review): supersedes the lane text above where they differ

### Done before the waves (coordinator)
- Migration `16_review_outcomes.sql`, applied and checked:
  - `videos.output_run_id` (composite FK to `runs (video_id, id)`),
  - `runs.last_fix jsonb`,
  - `proposals.origin` (`agent|fix|edit|restore|approve`, nullable).
  - RLS test T24 is added. There is no SQL backfill: old rows have no `output_run_id`, and readers
    fall back to the current run.
- `lifecycle.advance(..., "done")` sets `output_run_id` in the same statement as `output_uri`.

### Ownership (disjoint)
- **A1 (review API)**: `runs/review.py`, `runs/changes.py`, `runs/router.py`, `runs/schemas.py`,
  `contracts/pipeline.py`, `runs/lifecycle.py`, and a new pure `runs/needs_you.py`.
  - Reviewer ids are re-keyed in `review.py` when a version is saved. `orchestrator.py` is not
    touched.
  - A1 exposes `last_fix` on `Run`, `output_run_id` where the video's run is read,
    `needs_you_summary` and `default_fix_id`.
- **A2 (fix stage and video API)**: `pipeline/stages.py`, `videos/*`. It writes `last_fix`, flags,
  `proposals.origin='fix'` (through `save_fix`'s new argument, agreed with A1) and the failure paths.
- **B1 (review-screen state)**: `review-screen.tsx`, a new `use-fix-job.ts`, `api/events.ts`,
  `runs/use-run-events.ts`, `runs/run-progress.ts`. `applyRunEvent` gains a `run.fix_failed` case
  that returns the run unchanged.
- **B2 (panels, counts, Done screen)**: `issue-model.ts`, `issues-panel.tsx`, `runs/found-so-far.tsx`,
  `shares/done-screen.tsx`, `videos/{video-screen.tsx,past-attempts.tsx,run-request.ts}`, and
  `app/(app)/videos/[id]/video-with-share.tsx`.

### Semantics fixed by the review

**Origin**
- `save_fix` writes `origin='fix'`, `save_edit` writes `'edit'` (spot choices included),
  `restore_version` writes `'restore'`, and `approve`'s default-filling save writes `'approve'`.
  The agent's v1 is `'agent'`.
- `changes()` tags each entry with the origin of the earliest version that has it. Rows with a
  null origin read as `agent` for v1 and `edit` otherwise.
- `Change.origin` is optional. `change_id` stays as it is, but duplicates (one segment, several
  cuts) get a stable suffix.

**Spot validity across a fix**
- A spot's targets are all of its fixes' patch targets.
- `save_fix` carries a base spot forward (same ids) only when none of its targets changed or
  disappeared. `_changed_targets` is extended with ids that were removed.

**Undo answers**
- `restore_version` writes `old.spots`.
- It also writes `fix_chosen` rows on the new version that set each answer back to its value at
  the restored version. `fix_id: null` clears an answer.

**A fix never fails the run**
- In `_fail`, when `run.status == 'fixing'`, the run moves to `awaiting_review` (an allowed
  transition, migration 13), writes `last_fix={status:'failed', ...}` and emits `run.fix_failed`.
- This covers terminal provider errors and any exception in `save_fix`, recheck or measuring.
- The stale-base drop path also writes `last_fix`.

**`last_fix` shape**
- `{status: 'landed'|'failed'|'dropped', base_version, version?, message, at}`.
- The UI shows it only while `proposal.version` equals `version` (landed) or `base_version`
  (failed or dropped), and ignores it while the run is `fixing`.
- With `base_version` stored, the Undo bar survives a reload.

**Counts**
- `needs_you_summary = {blocking, questions, suggestions}`, in card units:
  - `blocking`: cards from `issues_of` with `source=='check'` and `blocking != false`;
  - `questions`: spots with no chosen fix;
  - `suggestions`: soft and reviewer cards.
- It is a new field. `RunListItem.needs_you` stays an int.
- A1-6, restated: 1 blocking card, 1 soft card, 2 spots of which 1 is answered, and 1 reviewer
  note give `{blocking:1, questions:1, suggestions:2}`.

**Reviewer issues on a fix**
- Keep the base's reviewer issues only for targets that did not change, using `_changed_targets`.
  Do not use `_edited_ids`, which compares `est_dur`.
- Take the fix graph's reviewer issues only for changed targets.
- After a structural fix, drop the base's whole-video notes (`draft`/`video`).
- `issue_id` is a hash of where, problem and fix.

**Flags after a fix**
- The fix output's flags replace `runs.flags`.
- `max_attempts` is dropped when no hard check fails.
- `run.proposal_ready` carries the new flags.

**Render dialog defaults**: A1 returns `default_fix_id` for each open spot (the server's own
choice, or null). The dialog shows "At 0:42 the AI will choose: <label>", or "the AI will leave it
as is" when there is none.

**Undo bar**: the client diffs `previous` against the landed proposal: cuts added or removed and
lines reworded. It does not use `changes`.

**Draft check**
- The query key includes `proposal.version`.
- `isPlaceholderData` counts as pending.
- Render and Approve never read draft issues: they stay gated on `!dirty` and the saved version.

**Fix job robustness**
- Keep a 10 s run poll while `fixing`, because Redis publishing is best effort.
- Stay read-only from leaving `fixing` until the proposal refetch lands.

**IssuesPanel props**
- `issues`, `canFix`, `pending`, `onFix(ids)`, `onSend(text): Promise<boolean>`,
  `onDismiss(id)`, `dismissed: Set<string>`, `onSeek`, `chapters`, `voice`.
- Dismissals live in `review-screen` and are keyed by proposal version.

**Done screen**: the video API exposes `output_run_id` (A2). Done reads it and falls back to
`current_run.run_id`.

### Added tests
- **A1-7.** A carried spot whose patch block the fix deleted is dropped, and approve does not 500.
- **A1-8.** Restore v2 after an answer given on v3: the spot reads unanswered when it was
  unanswered at v2.
- **A2-4.** `save_fix` raising inside `_fix` leaves the run in `awaiting_review` with
  `last_fix.status='failed'`, and the returned events include `run.fix_failed`.
- **A2-5.** The stale-base drop writes `last_fix.status='dropped'`.
- **B1-7.** A reload with `last_fix` landed shows the Undo bar for `landedVersion`.
- **B2-6.** The render-dialog copy uses `default_fix_id`.
