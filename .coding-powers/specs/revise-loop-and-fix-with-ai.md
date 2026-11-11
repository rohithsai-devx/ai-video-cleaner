# Spec: revise loop, plain issues, and Fix with AI

Status: agreed with the owner 2026-11-02 (problem 2 of the post-upload quality series).
Depends on `script-writer-context.md` (problem 1): the scene packet (`build_packet`, `render_scenes`).
Problem 3 (hearing AI voice in preview, voice toggle) is a separate spec.

## Why

On run `96708ded` the agent used all 3 attempts per node and still shipped a broken draft, and the
review screen showed `block_2: edited 13.090000000000002s vs estimated 6.0s` with no clear action.

Verified causes:

- **Every retry is a blind, independent call.** `script_writer` gets the transcript summary,
  segments and the latest feedback, but not its own previous draft; `video_editor` never sees its
  previous plan. `feedback[target]` is overwritten each round. "Fix exactly that, keep the rest"
  is impossible: the model rewrites from scratch each time.
- Feedback is terse and numeric ("5.0s outside 7.0..9.0"); the reviewer critique is free text the
  writer cannot map to blocks.
- The last attempt ships even when an earlier one scored better.
- Review shows raw check text with internal ids; the only fix path is the pre-baked spot cards.

Research (sources at the end) backs the direction and shaped the details: specific, external,
evidence-backed feedback is what makes self-refinement work; instructions spread across many turns
lose ~39% vs one consolidated message; pressure wording barely helps; models favour their own text
when reviewing it; quality across rounds is not monotonic.

## Goals

- Three attempts are enough because each retry revises the previous draft with full context.
- What passed stays passed: a retry cannot break blocks that were fine.
- Review shows problems in plain words, anchored to a moment in the video, each with one obvious
  action: **Fix with AI**.
- One mechanism serves both the agent's retries and the user's Fix with AI.

## Non-goals

- Best-of-N sampling on the first attempt (possible later).
- Changes to render, the voice preview (problem 3), or the review editor's manual edits.

## Anti-goals

- A user-facing message that shows an internal id (`block_2`, `seg_04`), a check name, or a raw
  float like `13.090000000000002`.
- A Fix with AI result that skips the checks: anything it produces must be renderable.
- Retry prompts that rely on tone ("you failed twice") instead of specific open issues.

## Design (decided)

### 1. Data — Pydantic, `backend/app/contracts/pipeline.py`

```python
class Issue(BaseModel):
    where: str                         # item id: "block_1", "seg_02" (never shown to the user)
    span: Span                         # source time range; the UI shows this, e.g. 0:10–0:24
    problem: str                       # "5 s of narration for 7–9.8 s of picture"
    evidence: str                      # from the scene packet: what is said / done / on screen there
    fix: str                           # "add ~6 words about the hero headline and the offices"
    source: Literal["check", "reviewer", "user"]
    check: str | None = None           # check name when source == "check"
    structural: bool = False           # needs regrouping / adding items: full redraft, not a patch

class Attempt(BaseModel):
    n: int
    draft: dict[str, Any]              # full merged draft as JSON (Script / EditPlan / …)
    issues: list[Issue]
    score: float                       # share of checks passed; reviewer p_yes breaks ties

class AgentState(...):
    attempts_log: dict[str, list[Attempt]] = {}   # replaces `feedback` and `attempts`
```

Every check produces `Issue`s instead of a message string, with `evidence` and `fix` filled from
the scene packet where the check can (e.g. `length_fit` names the scene's headings and actions to
add; `no_repetition` quotes the repeated phrase). `CheckResult.message` stays for compatibility
and is derived from the issues.

### 2. Shared revise runner — `backend/app/agent/revise.py`

```python
class NodeSpec(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)
    name: str
    schema_: type[BaseModel]           # full draft, first attempt
    patch: type[BaseModel]             # changed items only, retries (item id + changed fields)
    goal: Callable[[AgentState], str]  # system prompt; may depend on voice
    task: Callable[[AgentState], str]  # the user message: render_scenes(...) + node inputs
    merge: Callable[[BaseModel, BaseModel], BaseModel]  # code applies the patch; others kept

def run_node(spec, state, runtime) -> BaseModel:
    prefix = [system(spec.goal(state)), user(spec.task(state))]     # stable → prompt-cache hits
    log = state.attempts_log.get(spec.name, [])
    if not log:
        return complete(spec.schema_, prefix)
    retry = user(render_retry(log[-1].draft, open_issues(log)))      # ONE consolidated message
    return spec.merge(log[-1].draft, complete(spec.patch, prefix + [retry]))
```

- **One consolidated retry message**, not alternating turns: the current draft plus every issue
  still open across all rounds (resolved ones are not listed). Older drafts are not resent.
- **Wording:** "These issues are still open. Fix each one using the scene evidence. Return only
  the items you change; everything else stays exactly as it is." No pressure or attempt-count wording.
- **Changed-items-only output + code merge**: passing items cannot regress because the model never
  returns them. Patch shapes: `script_writer` → `{blocks: [{block_id, text}]}`; `video_editor` →
  `{entries: [{entry_index?, seg_id, action, speed?, block_id?, reasoning?, src?}]}`; `transcript_context` →
  `{steps?, drops?, key_terms?}` (replace the listed lists); `spot_writer` uses the full schema.
  An editor patch may extend a trimmed source span within its original scene; code rejects
  source spans outside that scene.
- **Nodes on the runner:** `script_writer`, `video_editor`, `transcript_context`, `spot_writer`.
  `vlm_context` keeps its per-segment call (no check targets it) but uses the same message shape.
  Node functions become `return {"script": run_node(SCRIPT_WRITER, state, runtime)}`.
- **Prompt caching:** system + task first and byte-identical across attempts of the same node; the
  patch schema is the same object every retry.

### 3. Orchestrator (evaluator side)

```python
def review(state, runtime, node):
    draft = state.draft_for(node)
    issues = issues_from_checks(state)                       # external, reliable: first
    verdict = None
    if not issues:
        verdict = runtime.context.reviewer.judge(render_scenes(packet), draft)  # different model
        issues = verdict.issues if verdict.p_yes < accept_threshold else []
    log = state.attempts_log.get(node, []) + [Attempt(n=len(...)+1, draft=..., issues=issues,
                                                      score=score(issues, verdict))]
    if not issues:                  accept(draft)
    elif len(log) < max_attempts:   send_back(node, log)      # run_node revises
    else:                           accept(best(log), flags=["max_attempts"])   # best, not last
```

- **Reviewer:** a separate chat model setting, `REVIEWER_MODEL`, default `gpt-6-sol` (the writer
  is `gpt-6-luna`). The prompt does not say who wrote the draft. It returns
  `p_yes` plus structured `issues` (same `Issue` shape, `source="reviewer"`), judged against the
  rendered scenes with the rubric from problem 1's spec.
- `max_attempts` stays 3. When the cap is hit, the best-scoring attempt ships; its open issues are
  saved on the proposal and become review cards (section 5).
- Routing rules that exist today (route to a target that still has attempts; transcript-context
  fallback) are kept.

### 4. Fix with AI (review, outside the graph)

- **Trigger:** a **Fix with AI** button on each issue card, plus an optional free-text box
  ("tell it what you want"). The box alone, with no issue selected, is also allowed
  (`source="user"`, `span` = the selected moment or the whole video).
- **API:** `POST /runs/{run_id}/fix` with `{base_version, issue_ids?: [...], instruction?: str}`.
  Allowed only while the run is `awaiting_review`. It is a state change, so it writes an outbox
  row in the same transaction (CLAUDE.md rule); a worker runs it.
- **Worker:** seeds an `AgentState` from the stored proposal (packet inputs + current script and
  plan) with `attempts_log[node] = [Attempt(current draft, chosen issues + instruction)]`, invokes
  the graph at that node through the same runner, checks and reviewer, and saves the result as a
  **new proposal version** (`source="user"`, so undo and versioning work as for manual edits).
  The node is chosen from the issues' `where` (script blocks → `script_writer`, entries →
  `video_editor`); an instruction alone goes to `script_writer`.
- **Result UX** (Claude's call; owner did not decide): applied right away as the new version, with
  Undo; the review screen shows what changed. A failed fix leaves the current version untouched
  and shows a plain error.
- Progress uses the existing run event channel (a `run.progress`-style event), so the screen
  shows "Fixing…" while it runs.

### 5. Plain issues in review

- Issues are stored on the proposal (`issues: list[Issue]`, optional, default `[]`) and exposed in
  the proposal view; the frontend types are regenerated.
- Each card shows: the time range (`0:10–0:24`), the scene's step title if any, `problem` in plain
  words, and **Fix with AI**. Clicking the card seeks the player to the span. No ids, no check
  names, numbers rounded to one decimal.
- The approve button never shows raw check text again. If issues block approval, it says how many
  remain and points to the cards.
- `spot_writer` narrows to real judgment calls the user owns ("keep or cut this part?"). Check
  failures become issue cards with Fix with AI, not spots.

### 6. Decisions from the builder check (Claude's calls)

- **Fix with AI success and scope:** a fix succeeds when the chosen issues are resolved and no
  check that passed before now fails; other issues that were already open may stay open. It runs
  the graph from the chosen node to the end of the normal flow: a script fix continues through
  `video_editor` (AI narration length changes the plan) and `spot_writer`; a plan fix runs
  `video_editor` → `spot_writer`. On failure the base version stays current.
- **Structural issues get a full redraft:** `Issue.structural: bool` (set by `coverage_order`,
  impossible bands from grouping, missing plan entries, and user instructions that regroup). When any
  open issue is structural, the retry asks for the full schema (`schema_`) instead of the patch, and
  `merge` is skipped; "what passed stays passed" applies only to patch retries.
- **Best attempt with dependent stages:** "best" is chosen per node at that node's cap. When the
  script changes (accepted or picked as best), the editor's `attempts_log` resets and the editor
  plans against that script. A shipped plan therefore always belongs to the shipped script.
- **What blocks approval:** only check issues (recomputed for free on every edit, as today).
  Reviewer issues are advisory cards; an issue whose block or entry the user edits is cleared, not
  re-judged (no model call in the review API).
- **Run state during a fix:** new run status `fixing` (`awaiting_review → fixing → awaiting_review`,
  and `fixing → failed` on a terminal error) added to the enum and the `run_transitions` trigger
  by migration. While `fixing`, approve and manual edits are refused (409); the review screen shows
  "Fixing…". The fix task id uses stage `fix:v{base_version}:{request}` (a per-request nonce, added at build
  time: a failed fix leaves the same base version, and a reused id would be dropped by the outbox's unique
  `task_id`) so repeated fixes in one run attempt are distinct; it uses the existing `agent` queue. A fix whose `base_version` is no longer the
  latest is dropped.
- **Packet location:** `build_packet` / `render_scenes` live in `backend/app/runs/packet.py` (the
  agent already imports `app.runs`), so the review API's re-checks can build issue evidence too.

- **Original voice** (Claude's call; owner did not decide): Fix with AI acts on the video cut
  (`video_editor`: cut, speed, keep) and on regrouping script blocks, never on the words (the
  script is exactly what is heard). The instruction box says so in that mode.
- **Default reviewer model** (owner, 2026-11-02): `REVIEWER_MODEL` defaults to `gpt-6-sol` on the
  same OpenAI wire and key as the writer (`gpt-6-luna`), so writer and reviewer are different models.
  Authorship is still hidden in the prompt. CI asserts the configured value is used.

## Constraints

- Tenancy, outbox and run-status rules from CLAUDE.md apply to the new endpoint and worker task.
- Review stays outside the graph: Fix with AI starts a new graph invocation seeded from the stored
  proposal; it is not a resume of the original thread.
- The agent package still imports nothing from `app.pipeline` or the lifecycle.
- New `AgentState` field `attempts_log` replaces `feedback`/`attempts`; old checkpoints are not
  migrated (each run attempt uses a fresh thread).

## Acceptance

1. Unit: `run_node` sends `[system, task]` on attempt 1 and `[system, task, one retry message]`
   on attempts 2–3; the retry message contains the full current draft and exactly the open issues.
2. Unit: a patch that omits a block leaves it byte-identical after `merge`.
3. Unit: after 3 failed attempts the best-scoring attempt is accepted, not the last.
4. Unit: the reviewer is called with the configured reviewer model and no authorship wording.
5. API/worker test: `POST /runs/{id}/fix` with an issue writes an outbox row, and the worker
   produces version n+1 that passes checks or leaves version n unchanged on failure.
6. Frontend: issue cards show time ranges and plain text (no ids, no check names), clicking seeks,
   Fix with AI shows progress and lands on the new version with Undo.
7. Live (owner): record a walkthrough; if review shows an issue, Fix with AI resolves it.
8. All existing suites, frontend check and e2e stay green.

## Left to the builder

- Exact `Issue` wording per check, and how each check fills `evidence` and `fix`.
- `score` formula details beyond "checks first, reviewer breaks ties".
- Card layout and copy within the rules above.

## Sources (research summary, 2026-11-02)

- Self-Refine — https://arxiv.org/abs/2303.17651
- LLMs cannot self-correct reasoning yet — https://arxiv.org/abs/2310.01798
- When can LLMs actually correct their own mistakes? — https://aclanthology.org/2024.tacl-1.78
- CRITIC — https://arxiv.org/abs/2305.11738
- LLMs get lost in multi-turn conversation — https://arxiv.org/abs/2505.06120
- Emotional prompting replication — https://arxiv.org/abs/2409.20303
- LLM evaluators favour their own generations — https://arxiv.org/abs/2404.13076
- Scaling test-time compute — https://arxiv.org/abs/2408.03314
- OpenAI prompt caching — https://developers.openai.com/api/docs/guides/prompt-caching
- Anthropic prompt engineering best practices — https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-4-best-practices
