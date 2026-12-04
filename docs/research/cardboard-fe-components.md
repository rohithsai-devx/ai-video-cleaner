# Cardboard frontend components

Static read of Cardboard 1.8.1 (`ai.cardboard.desktop`, `/Applications/Cardboard.app`). REA inventoried `Contents/Resources/app.asar` (1,590 files) and did a structure-only pass on `package.json`, `dist/renderer/index.html`, `dist/renderer/assets/index-DDSnbXNP.js`, and `dist/renderer/assets/EditorRoute-J6fCVLv7.js`. Panel chunk bodies were not extracted. Names like `nse` and `Pze` are minified; the names below are export strings, DOM ids, and user-facing copy.

## Shell

`dist/renderer/index.html` is a dark page (`class="dark"`, `color-scheme: dark`, `antialiased`) with one `#root`.

| Load | Role |
| --- | --- |
| `assets/index-DDSnbXNP.js` | Main renderer bundle |
| `assets/styles-Do3neQ0V.js` | Shared runtime (IPC client, settings labels) |
| `assets/installErrorTelemetry-1FDd7czV.js` | Error telemetry and event subscriptions |
| `assets/plate-D1dl4k21.js` | Imported by the shell; no Plate component was found in the editor bundle |
| `assets/styles-BFsY-s_R.css` | Main stylesheet (not extracted) |
| `assets/index-D2PHOeHp.css` | Logo shine and dialog motion |

Bootstrap: `createRoot(#root)` → `StrictMode` → error boundary (“This tab hit a snag”) → router. React 19, `react-router` 7, Zustand, TanStack Query, Tailwind 4, Motion, Phosphor icons, Sonner toasts, Radix, `cmdk`. The renderer patches `indexedDB`, `navigator.storage`, and `caches` so those go through `@/platform/*`.

`tabs.html` is a second window (`tabs-BpiVt6lk.js`). Its component tree was not in the extracted bundles.

## Routes

| Path | Screen |
| --- | --- |
| `/app/home/*` | Dashboard: greeting, the same composer as the editor, project browser (workspace, recipes, local drafts, shared) |
| `/app/projects` | Redirect to `/app/home` |
| `/app/settings` | Sections: library, agents, account, usage, shortcuts, privacy, developer (developer only when unlocked) |
| `/app/warm` | Renders nothing; warms the code-clip sandbox |
| `/app/editor/:id` | Lazy `EditorRoute` |
| `*` | Redirect to `/app/home` |

`/app/credits` and `/app/subscribe` are billing URLs. `/app/watch/:uid` opens on the account API origin. A local recovery project navigates to `/app/recovery/:id`, which has no `Route` in this bundle.

In-app screens that are not routes: sign-in, welcome, plan offer, agent setup, what’s-new, update/recall, report-issue, sharing, recipes.

## Editor layout

`data-editor-root` is a column, height `100vh - var(--browser-banner-height)`, with `editor-overscroll-locked` on `documentElement` and `body`.

```
editor-root
├─ row
│  ├─ column (flex 1)
│  │  ├─ row
│  │  │  ├─ icon bar          data-editor-icon-bar     analytics: editor-rail
│  │  │  └─ column
│  │  │     ├─ left tool panel data-editor-left-panel  analytics: editor-panel-${tab}
│  │  │     └─ preview         data-editor-preview-pane analytics: editor-preview
│  │  └─ timeline              analytics: editor-timeline
│  └─ chat                     data-testid=local-agent-panel  analytics: editor-chat
├─ export host (lazy ExportDialog)
└─ file-rejection dialogs
```

A drop overlay covers the center column (`variant: "project"`) or the chat (`variant: "reference"`).

### Icon bar

`cloud: true` removes `voiceover` from the bar. Comments are appended only when a comments source is visible.

| Tab | Label | Lazy export | Chunk |
| --- | --- | --- | --- |
| `media` | Library | `MediaPanel` | `index-C0dHjFwN.js` |
| `layouts` | Layout | `LayoutsPanel` | `LayoutsPanel-B0sDSylG.js` |
| `music` | Audio | `SoundsPanel` | `SoundsPanel-lk9B86wB.js` |
| `captions` | Captions | `CaptionsPanel` | `CaptionsPanel-Cz7Mz-ad.js` |
| `text` | Text | `TextPanel` | `TextPanel-BvAvtrYN.js` |
| `transitions` | Transitions | `TransitionsPanel` | `TransitionsPanel-BCGfWkMa.js` |
| `effects` | Effects | `EffectsPanel` | `EffectsPanel-Cr20TTe7.js` |

`PropertiesPanel` and `TransitionPropertiesPanel` reuse the left slot when `activeLeftTab` is `properties` or `transition-props`. Default left-panel widths nearby are 320 and 480 (`editor-left-panel-width`).

### Preview

Reads the editor Zustand store: playback, `previewMode`, `previewMediaId`, aspect, crop, LUT, effects, shader, canvas transform, export progress. `previewEngine=coordinated` is a query flag. Aspect choices: Free, Original, 1:1, 16:9, 9:16, 4:3, 4:5. The picture is a WebGL compositor (matte shader, subject occlusion, timeline scrub cache).

### Timeline

Tracks, zoom (`pixelsPerSecond`), snapping, keyframe lanes, collision, media-pool drag. Notch and range actions that feed chat: `timeline-notch-ask`, `timeline-notch-hand-over`, `timeline-range-ask-director`, `timeline-range-add-to-chat`.

### Shortcuts

`PLAY_PAUSE`, `TOGGLE_CHAT_PANEL`, `TOGGLE_LEFT_PANEL`, `TOGGLE_TIMELINE`, `TOGGLE_FULLSCREEN`, `TOGGLE_SNAPPING`, `TOGGLE_KEYFRAME_LANES`, `FOCUS_CHAT`, `SPLIT_AT_PLAYHEAD`, `TRIM_START_TO_PLAYHEAD`, `TRIM_END_TO_PLAYHEAD`, `ADD_TRANSITION`, `DELETE_SELECTED`, `COPY_SELECTED`, `CUT_SELECTED`, `PASTE`, `DUPLICATE_SELECTED`, `MUTE_SELECTED`, `REMOVE_SILENCES`, `IMPORT_MEDIA`, `EXPORT_FRAME`, `UNDO`, `REDO`, `SELECT_ALL`, `PREVIOUS_FRAME`, `NEXT_FRAME`, `JUMP_TO_BEGINNING`, `JUMP_TO_END`, `EXPORT`.

## Chat column

Right column, width key `editor-chat-panel-width`, collapsed with `chatPanelCollapsed`. Header is the conversation list (history, find, new). The field is `Pze`, the same component Home mounts. Placeholder when ready: “Describe the edit…”. Read-only chats say “This chat is read-only in this version”. Generation, voice-clone, and question cards replace the slot above the field.

Submit builds `{ references, files, mentions }` and calls `onSend(text, payload)`, or `onSteer` while a turn is in flight. Both wait for in-flight project saves, then send `local-agent:send`. Stop is `local-agent:stop`. The panel also listens for `editor:submit-chat-prompt` and `editor:reference-in-chat`.

Transcript entry kinds include `user`, `assistant`, `tool`, `question`, and `thinking`. Session phases include `idle`, `warming`, `planning`, `thinking`, `running-tool`, `reconnecting`, `held`, `complete`, and `error`. Assistant markdown is lazy `Streamdown`.

## Visual system

Tokens referenced in these bundles: `--desktop-page`, `--desktop-chrome`, `--desktop-panel`, `--desktop-raised`, `--desktop-content`, `--desktop-popover`, `--desktop-composer`, `--desktop-composer-image`, `--notch-bg`, `--primary`, `--color-timeline-toolbar-bg`, `--browser-banner-height`, `--surface-elevated`. Utility classes: `text-ui-xs|sm|md|lg`, `rounded-ui-md|xl|2xl`, `h-control-sm|lg`, `bg-surface-raised`, `border-border-subtle`, `shadow-surface-raised`, `text-muted-foreground`, `bg-accent`.

Caption and title presets name Inter, Satoshi, Manrope, Geist, Anton, Oswald, Rubik, Montserrat, Playfair Display, Cormorant Garamond, Gambarino, and Caveat. The chrome face itself is in the unextracted stylesheet. Logo shine and dialog scale honor `prefers-reduced-motion`. Motion uses `initial` / `animate` / `layoutId` with `reducedMotion: "user"`.

`@cardboard/lottie`, `@cardboard/p5`, `@react-three/fiber`, and `three` are an allowlist for user-authored JSX graphics. They are not the app chrome.
