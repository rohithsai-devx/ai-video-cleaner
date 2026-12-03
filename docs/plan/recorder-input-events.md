# Recording clicks and typing for narration sync: options

**Status:** draft for the owner's decision, 2026-11-26. No code yet.

## Why

Line-anchored narration needs to know *when* things happen.
- Phase B guessed the moments from picture change. That was its weak spot: picture change finds scene starts, scrolls, animations and noise, and misses small clicks.
- Tools that sync well take the moments from **input events recorded as they happen**:
  - Tutorial AI creates a "sync marker" for each click and typing event;
  - Trupeer detects clicks during recording.
- Our recorder is a web page using `getDisplayMedia`. It sees nothing that happens in other tabs or apps, only the pixels.

## Options

| | A. Chrome extension | B. Desktop recorder (macOS/Windows app) | C. Stay pixels-only, improve detection |
|---|---|---|---|
| **Sees** | Clicks, key presses (not the text), focus and navigation in **web pages** in Chrome; tab switches | Clicks and key presses in **any app** (Photoshop, Excel desktop, GIMP) | Nothing new; better guesses from frames and the cursor |
| **Misses** | Desktop apps; Chrome's own UI; other browsers | Little | Small clicks, hovers, typing with no visible change |
| **Event detail** | Element role and label ("button: Export"), page URL | Screen position; app name; window title. Element labels only through accessibility APIs | None |
| **Timing** | Exact (ms), on the same clock as the recording if the extension also records | Exact (ms) | ±1 s at best (1 fps samples) |
| **Install for users** | Chrome Web Store install, plus a permission prompt for "read and change data on all sites" | App download, plus OS permissions (macOS Screen Recording, Accessibility / Input Monitoring) | None |
| **Build cost** | Medium: Manifest V3 extension, content script, event upload, store review | High: native app, signing and notarisation, two OSes, updates | Low to medium |
| **Privacy risk** | High scrutiny: keystroke capture on all sites. Must record only that a key was pressed, never the characters. Mask password fields. | Highest: system-wide input monitoring | None new |
| **Fits our eval set** | Partly: Figma, Google Sheets and Google Slides are web apps; Photoshop, GIMP, Excel desktop, Premiere, CapCut, PowerPoint mostly are not | Fully | Fully, but weakly |

## What it would change in the pipeline

- **Upload:** the recorder sends `input_events: [{t, kind: click|key|scroll|navigate, label?, x?, y?}]` with the video, the same way `self_spans` goes up now. That means a new nullable column, an RLS test, and validation.
- **Moments:** become the input events (merged within 1.5 s), plus scene starts. The vision step then only *names* each moment, and with A it already has a label ("clicks Export").
- **Everything after that stays as built in Phase B:**
  - the line writer;
  - per-line voice;
  - the placer;
  - the `line_on_time` check.

## Recommendation

1. **Don't build an extension or app yet.** First, check how much input events would actually help. The 24-case benchmark is running now, and moment quality may not be the top failure.
2. **Run a cheap experiment.** Hand-label the true click and typing moments on the 4 build videos (about 30 minutes of work), then rerun Phase B with those moments instead of the picture-change ones.
   - If sync clearly beats today on a fresh held-out pair, perfect moments are worth building for.
   - Then choose A (web apps only, medium cost) or B (everything, high cost) based on what users mostly record.
3. **If the experiment does not help,** stay with C and spend the effort elsewhere.

## Questions for the owner

- What do our users mostly record: web apps in Chrome, or desktop apps?
- Is a browser extension acceptable for the product, given the permission prompt and store review?
