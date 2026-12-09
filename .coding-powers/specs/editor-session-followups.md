# Editor session follow-ups

Bugs seen on video `6d259c7f-9205-4ac5-93a8-014b035519d6`, plus the three product gaps named after that run. Logged 2026-12-08. Not a GitHub issue.

## Problem Statement

A person recorded a billing walkthrough, got a first draft, asked for a script, then asked for audible narration and effects, then tried to export. The video ended `ready`, but vision answers were empty, the agent edited a stale draft, generated speech could not be heard, export died on captions, one chat send was rejected, and the chat footer always shows `$0.00` and `0 tokens`. The library has no retry for a failed run. The editor has one chat thread and no way to start another. The chat column jumps and its thinking state does not hold a place in a long thread.

## Solution

Fix the evidenced failures, put a Retry control on every failed library run, let a video hold more than one saved chat, and make the chat column follow the Message Scroller rules: move only when the reader asked, anchor a new turn near the top, and show a thinking state that does not steal the reader's place.

## Findings from the run

1. Vision subagent answers are empty. All three `task` calls to vision (first draft, script, effects) saved `ok: true` with an empty summary, then a `subagent` event `done` with `answer: ""`. Preprocess vision did work: twelve `gpt-5.4` calls, all `ok`. The editor cut the opening and wrote the script without a visual answer.
2. `look` does not show the model a picture. The effects turn returned a `localhost:4443` file-store URL and `frames: null`.
3. The editor reads a stale draft. After the person edited the draft from rev 3 to rev 19, the next turn read `/edit/doc.json` and called `apply_ops` with `base_rev: 3`. The tool returned `stale_rev` at live rev 19. The retry at 19 succeeded.
4. Generated voice exists and was not audible. Six TTS calls succeeded. All six `voice_clips` are `ready`, with a file and a duration, and no error. The person wrote that they could not hear the generated audio. The agent only changed gains.
5. "What about the voice failure?" deleted narration. `check_draft` warned `line_overrun` on two lines. The agent deleted those lines. Four lines remain. The deleted lines still have ready clips.
6. Export fails on captions. Both render jobs died at 20% with `encoder_failed`. FFmpeg exited 234: `No option name near 'captions.ass'` while parsing `[layout]ass=captions.ass`. Captions are enabled. Each attempt failed in under 300 ms.
7. One chat send was rejected. `POST /chats/fa775fd5-…/messages` returned 401, then sign-in succeeded and the same send was accepted.
8. The token and dollar line on a finished turn is always zero. The chat footer renders `$0.00 · 0 tokens` from the result event. Every saved `result` has `tokens: 0` and `cost_usd: 0`, including the 70-second script turn. `agent_turns.cost_usd` is null. `provider_calls` has transcribe, vision, and TTS only, so the editor model call never reaches the number on screen.
9. The worker throws while closing the model client. `RuntimeError: Event loop is closed` from `httpx2` `AsyncClient.aclose()`, twice, after turns that still completed. The same stretch logs `Connection pool is full, discarding connection: localhost`.

## Additions

10. Any failed run in the library needs a Retry button. A failed preprocess, a failed export, or any other failed job on that video can be run again from the library without opening the editor and starting over.
11. The chat agent needs a new session. A `/new` command and a button start a fresh chat on the same video. Sessions are stored in the database. The previous session stays readable. One live turn per video still holds.
12. Scroll and the thinking animation are below the bar. The chat column should behave like a Message Scroller, using the rules below. The reference is the shadcn Message Scroller (`MessageScrollerProvider`, viewport, content, item, button). The product owns messages, persistence, and the model. The scroller owns the viewport only.
13. The dollar and token count shown after a turn are always zero. The footer under a finished turn reads `$0.00 · 0 tokens` even when the editor called the model. That footer must show the real token count and the real dollar cost. A turn that called the model cannot display `$0.00` and `0 tokens`.

### Scroll rules

1. Move only when the reader asked to move. Auto-scroll is not the default.
2. Follow only while they are at the live edge. Scrolling away leaves them there.
3. Selecting text, using the keyboard, opening a link, or searching also stops the view from moving.
4. A new turn anchors near the top of the viewport, with a peek of the previous turn still visible.
5. The answer then streams into the space below that anchor.
6. The prompt and the reply stay visually connected.
7. Content can keep arriving offscreen.
8. Show that a response is still streaming, or that new messages arrived, when that activity is out of view.
9. A "Jump to latest" control returns to the live edge and resumes following.
10. The reader can jump to any message.
11. A saved chat opens at the last meaningful turn, usually the last user message, not the absolute bottom.
12. Images, markdown, and older messages loading above must not move the reader.
13. Stop, retry, regenerate, and errors must not steal the reader's place.
14. Long threads stay responsive. Scroll state stays off the React render path for transcript rows.
15. The transcript is a keyboard-reachable region and a live log. Streamed tokens are not announced one by one. The thinking row is a transcript item, not a layout jump.

## User Stories

1. As a person editing a recording, I want a vision answer that contains what the frames showed, so that a cut is based on the picture.
2. As the editor agent, I want `look` to hand me the frames, so that I can see the edit I asked about.
3. As the editor agent, I want the live draft rev, so that my ops apply to the document the person just edited.
4. As a person watching the draft, I want to hear narration whose clips are ready, so that "write a script" includes the voice.
5. As a person who says the voice failed, I want the agent to fix playback, so that it does not delete lines that already have audio.
6. As a person exporting a captioned cut, I want the file to render, so that captions do not abort ffmpeg.
7. As a person whose session expired, I want the chat send to sign me back in and deliver the message, so that a 401 is not a lost turn.
8. As a person reading a finished turn, I want the footer to show the real token count and dollar cost, so that a model call is not shown as `$0.00` and `0 tokens`.
9. As an operator, I want the worker to close its model client without an event-loop error, so that a finished turn leaves a clean log.
10. As a person looking at the library, I want Retry on a failed run, so that I can run that job again.
11. As a person in the editor, I want New chat and `/new`, so that a fresh session does not erase the old one.
12. As a person reading a long chat, I want the column to hold my place, anchor my new message near the top, and show thinking without jumping, so that I can read while the agent streams.

## Implementation Decisions

- Vision tool results must carry the subagent text. An empty `done` answer is a failure the chat shows, not `ok: true`.
- `look` returns image content the model can read. A `localhost` emulator URL is not that content.
- The draft the agent reads is the live draft, including the current rev. `apply_ops` uses that rev. `/edit/doc.json` must not lag user edits.
- Ready `voice_clips` are what the preview plays. A "can't hear it" turn checks that path before it deletes lines.
- Captioned export uses a filter ffmpeg in this build accepts. `ass=captions.ass` is the string that failed.
- An expired chat send refreshes the session and retries the message once.
- Editor model calls write `provider_calls` and the turn's `cost_usd`. The chat footer reads that result and shows the token count and the dollar amount. Both stay zero only when the turn made no model call.
- The worker closes the HTTP client on the loop that created it.
- Library Retry re-queues the failed job for that video. It does not create a second video.
- A new chat is a new `chats` row on the same video. Events stay on that chat. The unique live turn per video stays. `/new` and a button both create the session.
- The chat column adopts the scroll rules above. User rows are the anchors. Opening position is the last anchor. A thinking row is an item in the transcript. Reduced motion skips entrance animation and keeps the same scroll behavior.

## Testing Decisions

- Test what a caller can see: vision result text, `look` image payload, the rev sent to `apply_ops`, preview audio for a ready clip, an export with captions enabled, a 401 chat send that is retried after refresh, a finished-turn footer that shows the real token count and dollar cost, a library Retry that enqueues the failed job, and a second chat row that does not delete the first.
- Scroll tests cover: no movement while the reader is away from the live edge, a new user message anchored near the top, prepended history keeping the visible row, and stop or error leaving the scroll position.
- Prior art is the chat column tests, the editor tool tests, and the render worker tests.
- The browser check is this video's thread: reload opens at the last user message, a new message anchors, thinking does not jump the column, and `/new` starts an empty session beside the old one.

## Out of Scope

- Switching the editor model to gpt-6.2-sol or moving the loop onto the Responses API.
- A GitHub issue.
- Replacing the rest of the editor chrome with the shadcn demo. Only the chat viewport takes the scroller behavior.
- Virtualizing the transcript. Real rows are enough until a thread is thousands of turns.

## Further Notes

- Evidence is the worker log, the API log, `chat_events` seq 1–92, four `agent_turns`, six ready `voice_clips`, and two failed render jobs on video `6d259c7f-9205-4ac5-93a8-014b035519d6`.
- The database already allows more than one `chats` row per video. The gap is the product: one thread in the UI, no `/new`.
- Message Scroller is the behavior reference the person pasted. It does not own messages, transport, or persistence.
