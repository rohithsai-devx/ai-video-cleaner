# Cardboard backend

Static read of Cardboard 1.8.1 (`dist/main.js`, `dist/preload.js`, and `Contents/Resources/cli`). No process was started and no network capture was made. Credential values are omitted.

## Processes

| Process | Job |
| --- | --- |
| Renderer | Chat UI and editor. Sends logical requests. Applies `local-agent:event` into a Zustand store. |
| Preload | One bridge, `window.desktop`. |
| Main | Spawns the agent, proxies Director model calls, watches the project bundle. |
| Library worker | Project bundle IO: `projects.read`, `projects.write`, `projects.saveContextFile`, timeline generation keys, transcripts, mattes, voiceovers. |
| `cb` CLI | What the model runs. Edits `timeline.tsx` and calls hosted generation APIs. |

Electron channels are only `main:request` (`{ id, channel, data }`), `main:response` (`{ id, ok, data }`), and `main:event` (`{ channel, data }`). Names such as `local-agent:send` are the `channel` field.

## Chat send

`local-agent:send` data:

```json
{
  "projectId": "string",
  "chatId": "string",
  "text": "string",
  "launch": { "provider": "director", "model": "string", "effort": "medium" },
  "entryPoint": "director",
  "steer": false,
  "references": "string",
  "attachments": [],
  "mentions": []
}
```

`provider` is `claude`, `codex`, `director`, or `antigravity`. `effort` is `low`, `medium`, `high`, `xhigh`, `max`, or `ultra`. Home sets `entryPoint` to `"home"`. A message during a running turn sets `steer` true.

Attachment: `{ path, name, kind, projectPath?, mediaId?, copiedAt?, onlyOn? }` with `kind` of `video`, `audio`, `image`, or `file`. Mention: `{ id, label, type?, span?, tint? }`.

The string written to the agent is the typed text (figure spaces stripped), then `references`, then an attachment block. `references` looks like:

```text
The names above refer to:
- timeline item "<label>" (id <id>, <type>, <detail>)
- media "<label>" (id <id>, <type>, <detail>)
- timeline range "<label>" (<detail>), detailed below
```

The attachment block lists each file as project media, a copy inside the bundle, or a path that exists only on the machine it was attached on.

Claude and Desktop Director wrap that string as one stdin line:

```json
{"type":"user","message":{"role":"user","content":[{"type":"text","text":"<string above>"}]}}
```

Codex receives the same string as the prompt. On the first turn it is prefixed with the desktop instructions. Later turns in that session send only the new string.

Those desktop instructions are Claude’s `--append-system-prompt`, and Director’s system section. They name the open project and bundle, tell the model to use `cb` and `timeline.tsx`, and tell it not to write `project.json`. Director adds that it is Cardboard’s built-in agent.

## Who the model traffic goes to

The main process spawns the agent with the bundle as cwd and `cb` on `PATH`. It also sets `CARDBOARD_HOME`, `CARDBOARD_API_URL`, and `CARDBOARD_SOCKET`.

| Provider | Model traffic |
| --- | --- |
| `claude`, `codex` | The user’s own Claude Code or Codex login. Cardboard does not proxy it. |
| `director` | Local `http://127.0.0.1:<random>`. `ANTHROPIC_BASE_URL` points at that proxy. Upstream is `/director/v1/messages` on the agent host. Model string forced here is `claude-opus-5-5`. |
| `antigravity` | Same proxy, Gemini shape: `/v1beta/models/gemini-4-argon:streamGenerateContent?alt=sse` rewritten under `/director/gemini`. |

Agent host map: `https://www.cardboard.ai` → `https://app-agent.usecardboard.com`. `https://dev.cardboard.sh` and `https://plugin-dev.cardboard.sh` → `https://app-agent.cardboard.sh`. `http://localhost:3000` → `http://127.0.0.1:8080`. Default API origin is `https://www.cardboard.ai` (`CARDBOARD_API_URL` overrides it).

The Anthropic hop forwards `accept`, `anthropic-beta`, `anthropic-version`, and `x-claude-code-*`, and presents `authorization` as a bearer token. The Gemini hop presents `x-goog-api-key`. A proxy failure body is `{ error: { type: "cardboard_error", code, message, retryable } }`. The UI never reads that HTTP body. It reads the agent process stdout.

Stdout is normalized to `local-agent:event`. Persisted types include `session`, `user`, `thinking`, `assistant` (text or `tool_use`), `tool-result`, `result` (`durationMs`, `costUsd`), `question`, `error`, and `stopped`. `text-delta`, `reconnecting`, `queued`, and `preparing` are shown and not kept. Phase runs `thinking`, then `running-tool`, then `idle`.

In-app MCP tools, on `POST http://127.0.0.1:<port>/mcp`, are `ask_user`, `pick_voice`, and `clone_voice`. Each opens a question card. The answer returns on `local-agent:answer`.

## How an edit is applied

An edit is a change to the timeline document. The chat stream does not write frames.

A project is `<Name>.cardboard/`. `timeline.tsx` is a literal TSX projection of the timeline, regenerated on every save. The header carries `// cardboard:rev <milliseconds>`. The file is parsed as data. It is executed only for `cb source apply <file> --eval`.

1. `cb source print <project>` (MCP: `print_timeline`) prints the file and the rev.
2. The model changes JSX (`<clip>`, `<text>`, `<caption>`, `<audio>`, `<code>`, `<shader>`, …) or sends `apply_timeline({ project, rev, edits: [{ oldText, newText }] })`. `newText: ""` deletes. Items keep their `id`. Content that is not ready is `pending`.
3. `cb source apply` diffs that file against the printed rev and writes only the touched items onto the current project. A parse error leaves the timeline untouched. Success records a history rev (`cb undo` walks it) and regenerates `timeline.tsx`.

With the app open, the main process is watching the bundle. The apply lands as one undo step and the timeline and preview redraw. With the app closed, `cb source apply` is the write. `cb verify` reads `project.json` after that apply.

`cb look`, `cb media grab`, and `cb media scenes` are how the model sees pictures. Playback and export are a newline JSON-RPC socket (`CARDBOARD_SOCKET`): `player.seek`, `player.play`, `player.pause`, `frame.render`, `export.start`, `export.status`, `export.cancel`. The renderer handles those as `control:request`.

## Generation and other HTTP

Generation is a separate JSON API, polled, not the chat stream. `cb generate` places a pending clip first (`timeline.placePending`), then `POST /api/v1/generations`. When the file exists, `timeline.fillPending` clears `pending` on that same item.

| Call | Body / result |
| --- | --- |
| `POST /api/v1/generations` | `kind`, `clientKey`, `prompt`, `model`, `aspect`, `projectUid`, `placement`, plus video fields `durationSeconds`, `audio`, `resolution`, `image`, `references` |
| `GET /api/v1/generations/:id` and `GET /api/v1/generations/by-key/:key` | Poll. Status moves through running and storing; failure stays on the placeholder |
| `POST /api/v1/generations/:id/cancel` and `.../placed` | JSON |
| `POST /api/v1/sounds` | `{ kind: "music" \| "sfx", prompt, durationSeconds, projectUid }` |
| `POST /api/v1/voiceovers`, `GET /api/v1/voices` | JSON |
| `GET /api/v1/auth/config` | `clientId`, `issuer`, `authorizationEndpoint`, `tokenEndpoint`, `redirectUri`, `scopes` |
| `GET /api/v1/me` | Includes `directorAccountClass` and `balance.hasCapacity` |
| `GET /api/v1/agent-turns` | `{ data: { agentTime: { usedMs, allowanceMs } } }` |
| `POST /api/v1/desktop/access`, `activation`, `sync`, `telemetry`, `update` | Desktop app, not the chat turn |
| `POST /api/v1/feedback` | JSON |

Cloud chat delete/restore is `/api/v1/cloud-projects/{project}/chats/{chat}` with `action` of `delete` or `restore`. Local transcripts are `agent/chats/<id>/chat.json` and `agent/chat.jsonl`.

ChatGPT and Claude outside the Mac app use MCP at `https://mcp.cardboard.ai/mcp` and `https://mcp.cardboard.ai/claude` (`streamable-http`, JSON plus `text/event-stream`). That connector is a different client from Desktop Director. The edit tool there is the same `apply_timeline`.
