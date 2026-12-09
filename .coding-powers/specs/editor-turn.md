# Editor turn

The live editor turn: what the model sees, what the chat column shows while it runs, and how a saved draft is scored.

## Problem Statement

A person opens a recording in the editor and sends a message, or waits for the first draft. The turn used to finish in one blocking call. The chat column stayed quiet until the end, a steer never reached the running turn, stop was noticed only before and after the call, and the model saw a raw view plus storage paths instead of the playhead and the frames it can read. `look` showed the source picture, not the edit. Slow looks and speech tests never became jobs. Model calls were not costed. There was no score for a saved draft against a golden case.

## Solution

A turn streams into the chat while it runs. Stop and steer apply before the next model call and the next tool call. The message the model reads names mentions and maps the playhead onto a source second and a clip. The context index uses virtual frame paths and includes notes. `look` draws the edit. Work that passes 20 seconds becomes an agent job. Each model call is recorded with a cost, and a turn stops at the cost cap. A saved edit document can be scored against a case without launching a model.

## User Stories

1. As a person editing a recording, I want the reply to appear while the agent is still working, so that I can tell the turn is alive.
2. As a person editing a recording, I want the header to say when the agent is thinking and which tool it is running, so that a long turn does not look frozen.
3. As a person editing a recording, I want tool steps to show up as they happen, so that I can see what the agent changed.
4. As a person editing a recording, I want the chat stream to stay open during a quiet model call, so that the first tokens are not dropped.
5. As a person editing a recording, I want Stop to halt the turn before the next tool runs, so that I can keep the edits already applied.
6. As a person editing a recording, I want a steer to reach the running turn before its next model call, so that I can correct it without waiting for a new turn.
7. As a person editing a recording, I want "this" and "here" to mean the playhead, the selection, and the panel I was looking at, so that I do not have to name the clip.
8. As a person editing a recording, I want an @-mention to be words the agent can read, so that "cut this clip" points at that item.
9. As the editor agent, I want one source range of the index, so that I do not have to pull the whole recording into context.
10. As the editor agent, I want frame paths I can open and notes from earlier looks, so that I do not ask the same question twice.
11. As the editor agent, I want `look` to show the edit after zoom, crop, blur, captions, and title cards, so that I check the picture the person will see.
12. As the editor agent, I want a range of output times, or a contact sheet, so that I can check a span in one call.
13. As the editor agent, I want a slow look or speech test to hand me a job id, so that I can keep working and poll for the result.
14. As the editor agent, I want `job_status` to wait briefly for that job to change, so that I get the frames or the duration when they are ready.
15. As the person paying for the turn, I want each model call recorded with its token cost, so that a turn cannot run past its cap unnoticed.
16. As a reviewer of a golden case, I want a saved draft scored on what it kept, what it cut, and what the narration says, so that I can judge the edit without launching a model.

## Implementation Decisions

- One editor still serves the opening turn and later chat. Vision stays its only subagent. There is no code interpreter in the installed agent runtime, so the model reads one source range through a slice of the index instead of executing its own code.
- The turn is a stream of model and tool events. Text deltas and phase changes are live-only. Tool steps, the assistant reply, and the result are saved and published so a reconnect can replay them.
- The chat stream stays subscribed for the life of the connection. It does not close after a few quiet seconds.
- Stop and the cost cap end the turn before the next model call and skip a tool that has not started. Ops already applied stay on the draft.
- A steer saved on the running turn is appended to the model input before the next model call.
- The user message includes mention text and the playhead mapped through the current draft to a source second and a clip id. The panel and the selection are included when the client sent them.
- The index the agent reads rewrites each frame path to the virtual frame file and merges notes in. The stored index file stays unchanged.
- `look` samples up to 12 output times, either from an explicit list or from a start, end, and step. Each frame is the edit at that output time: the shared view window for zoom and crop, blur boxes, caption text, or a title card.
- A look or a speech test that is still running after 20 seconds inserts an agent job and returns its id. The job kind is `agent`. The tool payload is stored on the job row for `job_status`, not on the public job body. `job_status` waits up to 20 seconds for a status or progress change.
- Model calls from the editor are inserted into the provider-call log with token units and a dollar cost. The per-million rate and the per-turn cap are settings. Crossing the cap ends the turn.
- The draft score compares clip spans with the case's keep and go spans, and narration text with the case's required terms. It does not download video or call a model. A live turn is still the editor worker; the score reads the document that turn saved.

## Testing Decisions

- Test the behavior a caller can see: the text the model receives, the window `look` chooses, the stop and steer gate, the index the agent reads, and the score for a draft. Do not assert private stream-event names beyond those the chat column already renders.
- The prompt mapping, the stop/steer gate, the zoomed view window, the virtual index, and the draft score are unit checks with no network.
- Prior art is the existing editor tool tests, the context-file tests, the stills tests, and the eval case tests.
- A live recording in the browser is the check for typed text, tool rows, and focus while a turn runs. That check is still open. It needs a migrated database, the API, and the worker.

## Out of Scope

- A JavaScript interpreter or programmatic tool calling. The runtime in this repo does not provide one.
- Launching a model from the draft scorer, or downloading a golden video inside that score.
- Changing preview or export rendering. Those already draw the same effects. `look` is the agent's view of that picture.
- A GitHub issue for this work.

## Further Notes

- Apply the agent-jobs migration before a slow look or speech test can hand off. Without it, the 20-second path cannot insert the job.
- The default cost cap is $2 per turn at $5 per million tokens. Both are settings.
- One chat route test did not run here because the database it used has no draft table. That is an environment gap, not a change to message acceptance.
