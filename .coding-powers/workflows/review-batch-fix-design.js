// Design review of the review-screen "Fix with AI" interaction: batch selection + spot_writer's role.
// Read-only. Evidence sources per coding-powers frontend-workflow.md: vercel-react-best-practices
// (implementation/performance) and web-design-guidelines (UX/accessibility audit).
const task = `
OBJECTIVE
Review a proposed product/UI change in an existing React/Next app and return a specification-grade recommendation. Read-only: do not edit files, do not run git write commands, do not start servers.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136 (branch greeting-stepwise-check-i-a8d82136). Product is Stepwise: a browser screen recording is cleaned by an AI agent, reviewed, then rendered.

READ FIRST, IN THIS ORDER
1. CLAUDE.md (repo rules, including UI copy rules: no internal ids, no check names, no raw long floats, no em-dashes).
2. .coding-powers/specs/phase2.md (frontend layout and UI rules) and frontend/scripts/check-layout.mjs (the layout rule CI enforces).
3. ~/.agents/skills/vercel-react-best-practices/SKILL.md and ~/.agents/skills/web-design-guidelines/SKILL.md. Use the first as implementation/performance evidence and the second as the UX/accessibility audit lens; follow their own current-source requirements.
4. The code: frontend/src/features/review/{review-screen.tsx, issues-panel.tsx, needs-you-panel.tsx, issue-model.ts, review-model.ts} and, on the backend, backend/app/runs/{review.py (fix_issues, request_fix, save_fix, approve), schemas.py (FixRequest)}, backend/app/agent/run.py (fix_node, fix_state), backend/app/agent/nodes/orchestrator.py, backend/app/agent/revise.py.

CURRENT BEHAVIOUR (verified; do not re-derive)
- Two card kinds share one panel. A check issue blocks rendering and has a per-card "Fix with AI" button that sends issue_ids=[that id] plus an optional free-text instruction. A spot is a preference choice the agent offers at the end of its run (two or three concrete patches, no blocking, first fix applied by default at approval). Spot generation now drops any fix that would make a mechanical check fail, and approve no longer applies a default that fails.
- A fix runs asynchronously: POST /runs/{id}/fix returns 202 and moves the run to fixing; the worker seeds the graph with attempts_log[node] = [Attempt(n=0, draft=current version, issues=chosen)], so revise.py's first call already revises the stored draft and returns a patch that code merges. Success requires every chosen CHECK issue resolved and nothing that previously passed now failing; an advisory reviewer issue only vetoes when its target was untouched. On failure the base version stays and the UI shows "Fix with AI could not fix this. Your version is unchanged."
- Cards follow the unsaved draft while the draft is dirty (POST /runs/{id}/preview returns {units, issues}); Fix with AI and Save are gated: Render needs !dirty, Fix with AI needs !dirty.
- Measured today on the user's own run: 10 provider calls, ~6.5 s average, all successful.

THE PROPOSAL TO REVIEW
The owner wants, instead of one button per card: checkboxes on the cards, multi-select, and one batch action ("Fix N problems with AI"), still with the free-text box. Rationale: today selecting one card leaves the other cards in place, which reads as "nothing happened"; and the owner believes the context sent to the model is thin.

Open question 1: what is spot_writer for once batch fixing exists? Three candidates were floated: (A) keep both card kinds but separate them visually ("Problems" vs "Two ways to go"), (B) unify spots into the card model and drop the node, (C) drop spots entirely for now and rely on the instruction box.
Open question 2: save semantics for a batch. Today all-or-nothing on the chosen set: one stubborn issue discards the whole result. Candidate (b) is to land the version when nothing got worse and at least one chosen issue resolved, leaving the rest as cards.

WHAT TO RETURN
1. Verdict on (A)/(B)/(C) with reasoning grounded in this codebase, and a one-line fallback if the owner disagrees.
2. The interaction design, concretely: component/props changes, selection state shape and lifetime, what selection survives a fixing round, what clears on a landed fix, the batch button label and disabled rules, the free-text box relationship, and how a spot card renders differently from a check card (radio vs checkbox, implicit default, "ignore" affordance).
3. The state machine across request, fixing, landed and failed, including: 409 version conflict, 422 refusal, partial resolution, undo, concurrent save, and selection of an issue that the landed version no longer contains.
4. Accessibility and copy: focus order, keyboard multi-select, fieldset/legend, live-region announcements for "Fixing..." and "Fixed by AI as version N", screen-reader labels for selection, and exact user-facing strings that satisfy the repo copy rules.
5. React/Next implementation notes with performance evidence from the skill: query keys, memoisation, avoiding the per-keystroke preview POST storm, stable callbacks, and the existing player re-subscribe hazard.
6. Test plan: the vitest cases and the Playwright spec (frontend/e2e/review.spec.ts) that should exist, written as observable behaviour, plus what the backend tests must cover for the batch semantics you recommend.
7. Risks and the smallest shippable slice, ordered, so the owner can stop after any step.

RULES
- Judge this as a product/application UI, not a landing page. No creative restyling; respect the existing design system and check-layout.mjs.
- Where you disagree with the owner's framing, say so once with evidence, then give the design that works.
- Separate facts from hypotheses. Cite path:line for every claim about current behaviour.
- No new dependency suggestions unless you justify them against the repo's current stack.
- End with: the recommended decision (one line), the first commit-sized slice, and anything you would refuse to build.
`;

const out = await runs.run("design-review", {
  agent: "reviewer",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  task,
});

return { review: out };
