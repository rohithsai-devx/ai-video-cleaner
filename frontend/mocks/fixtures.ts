import type { Op } from "@/api/types";
import { appendSaved, toOpOut } from "./chat-store";
import { uuid } from "./clock";
import { SAMPLE_INDEX, type Doc } from "./doc";
import { framesIn } from "./media";
import { applyOps, idCounter } from "./ops";

/**
 * The seeded edit data for the sample recording (a real Google Sheets screen recording: the user renames
 * the "Pivot Table 2" tab to "Sales By Region", then opens "Sales By Category" and selects totals).
 * The first draft is built by really applying the turn-0 ops to an empty doc, so the chat transcript
 * and the draft agree.
 */
export const SAMPLE_TITLE = "Rename pivot table tabs in Google Sheets";
export const SAMPLE_INTENT = "Show a teammate how to give pivot table tabs readable names.";

export function emptyDoc(): Doc {
  return {
    schema: 1,
    clips: [],
    lines: [],
    voice: { mode: "ai", voice_id: "coral" },
    captions: { enabled: true, style: "box", position: "bottom" },
    audio: { source_gain_db: 0, narration_gain_db: 0, normalize: false },
    effects: {
      zooms: [],
      blurs: [],
      crop: null,
      cursor: { highlight: false, smooth: false },
      background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
      title_cards: [],
    },
  };
}

/** Turn 0: one clip per active scene, narration, voice, captions, a zoom on the tab click, a title. */
export const TURN0_OPS: Op[] = [
  { op: "clip.add", src: [12, 37], index: 0 },
  { op: "clip.add", src: [68, 87], index: 1 },
  { op: "clip.add", src: [134, 137], index: 2 },
  { op: "clip.speed", clip_id: "c1", speed: 1.5, freeze_s: 0 },
  {
    op: "line.add",
    clip_id: "c1",
    offset: 0.3,
    text: "Start on the Region pivot table and double-click its tab to rename it.",
  },
  { op: "line.add", clip_id: "c1", offset: 7.5, text: "Type Sales By Region and press Enter." },
  { op: "line.add", clip_id: "c2", offset: 0.3, text: "Next, open the Sales By Category tab." },
  {
    op: "line.add",
    clip_id: "c2",
    offset: 6,
    text: "Electronics brings in 8,910 of the 11,450 total.",
  },
  {
    op: "line.add",
    clip_id: "c3",
    offset: 0.2,
    text: "Finally, select the Accessories row to check one category on its own.",
  },
  { op: "voice.set", mode: "ai", voice_id: "coral" },
  { op: "captions.set", enabled: true, style: "box", position: "bottom" },
  { op: "zoom.upsert", src: [12.5, 20], x: 0.21, y: 0.935, scale: 2, ease_s: 0.4 },
  { op: "style.set", cursor: { highlight: true } },
  { op: "title.upsert", at: "start", text: SAMPLE_TITLE, dur: 2.5 },
];

/** Clip labels: the contract has no op that sets a label, so the draft writer sets them directly. */
const LABELS: Record<string, string> = {
  c1: "Rename Pivot Table 2 to Sales By Region",
  c2: "Open Sales By Category",
  c3: "Select the Accessories row",
};

const duration = SAMPLE_INDEX.video.duration;

function apply(doc: Doc, ops: Op[]): { doc: Doc; changed: string[] } {
  const res = applyOps(doc, ops, { duration, newId: idCounter(doc).next });
  if (!res.ok) throw new Error(`fixture op ${res.index}: ${res.message}`);
  return { doc: res.doc, changed: res.changed };
}

export function firstDraft(): { doc: Doc; changed: string[] } {
  const { doc, changed } = apply(emptyDoc(), TURN0_OPS);
  for (const c of doc.clips) c.label = LABELS[c.id] ?? c.label;
  return { doc, changed };
}

/** v2 (user saved after the chat turn below): a tighter intro. */
export const TURN1_OPS: Op[] = [
  { op: "line.set", line_id: "l1", text: "Double-click the pivot table's tab to rename it." },
  { op: "clip.trim", clip_id: "c1", start: 13, end: null },
];

/** v3, a branch from v1: bold captions and the Ash voice. */
export const V3_OPS: Op[] = [
  { op: "captions.set", style: "bold" },
  { op: "voice.set", mode: "ai", voice_id: "ash" },
];

export const applyFixture = (doc: Doc, ops: Op[]) => apply(doc, ops).doc;

const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();

/** Saved events of turn 0 (the first draft), as the agent loop would have written them. */
export function writeTurnZero(chatId: string, turnId: string, minutesAgo = 0): void {
  const at = (m: number) => (minutesAgo ? ago(minutesAgo - m) : undefined);
  const { changed } = firstDraft();
  const scenes = Object.keys(SAMPLE_INDEX.scenes).length;
  appendSaved(
    chatId,
    turnId,
    "thinking",
    {
      summary: `Reading the context index: ${scenes} scenes, ${SAMPLE_INDEX.utterances.length} short utterances, ${SAMPLE_INDEX.clicks.length} detected clicks. The work happens at 0:12-0:37 (renaming the tab), 1:08-1:27 (Sales By Category) and 2:14-2:17; the rest is idle.`,
    },
    at(0),
  );
  const read = uuid();
  appendSaved(
    chatId,
    turnId,
    "tool_use",
    {
      call_id: read,
      tool: "read_file",
      label: "Read the context index",
      input: { path: "/context/index.json" },
    },
    at(0),
  );
  appendSaved(
    chatId,
    turnId,
    "tool_result",
    {
      call_id: read,
      ok: true,
      summary: `150 s recording, ${scenes} scenes, ${SAMPLE_INDEX.clicks.length} clicks (vision)`,
      frames: null,
    },
    at(0),
  );
  appendSaved(
    chatId,
    turnId,
    "subagent",
    {
      name: "vision",
      status: "done",
      question: "What does the user do on screen between 0:12 and 0:37?",
      answer:
        "They double-click the Pivot Table 2 tab, type Sales By Region and press Enter; the new name shows at 0:36.",
    },
    at(0),
  );
  const applyId = uuid();
  appendSaved(
    chatId,
    turnId,
    "tool_use",
    {
      call_id: applyId,
      tool: "apply_ops",
      label: `Apply ${TURN0_OPS.length} edits`,
      input: { base_rev: 0, ops: TURN0_OPS },
    },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "tool_result",
    {
      call_id: applyId,
      ok: true,
      summary: "Draft rev 1: 3 clips, 5 lines, 1 zoom, 1 title card",
      frames: null,
    },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "draft_change",
    { rev_before: 0, rev_after: 1, ops: TURN0_OPS.map(toOpOut), changed },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "assistant",
    {
      text: "Here's a first draft. I kept the three parts where something happens: renaming the tab (sped up 1.5x), opening Sales By Category, and selecting Accessories. I wrote five narration lines in the Coral voice, added a zoom on the tab while you rename it, highlighted clicks and put a title card up front. The last line runs past its clip, so it holds the final frame for about two seconds.",
    },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "result",
    { status: "complete", duration_ms: 48210, cost_usd: 0.084, tokens: 18452 },
    at(1),
  );
}

/** Saved events of the seeded chat turn ("Make the intro shorter" on line l1). */
export function writeSampleTurn(chatId: string, turnId: string, minutesAgo: number): void {
  const at = (m: number) => ago(minutesAgo - m);
  appendSaved(
    chatId,
    turnId,
    "user",
    {
      text: "Make the intro shorter",
      mentions: [{ kind: "line", id: "l1" }],
      steer: false,
      view: null,
    },
    at(0),
  );
  appendSaved(
    chatId,
    turnId,
    "thinking",
    {
      summary:
        'The intro line "Start on the Region pivot table and double-click its tab to rename it." is 13 words over a 16.7 s clip. The first second is idle before the double-click at 0:13, so I can trim that and shorten the line.',
    },
    at(0),
  );
  const look = uuid();
  appendSaved(
    chatId,
    turnId,
    "tool_use",
    {
      call_id: look,
      tool: "look_at_frames",
      label: "Look at frames 0:12-0:21",
      input: { src: [12, 21] },
    },
    at(0),
  );
  appendSaved(
    chatId,
    turnId,
    "subagent",
    {
      name: "vision",
      status: "done",
      question: "When does the user start renaming the tab?",
      answer:
        "The double-click on Pivot Table 2 lands at 0:13; the tab turns into a text box at 0:15.",
    },
    at(0),
  );
  appendSaved(
    chatId,
    turnId,
    "tool_result",
    {
      call_id: look,
      ok: true,
      summary: "2 frames: idle at 0:12, rename box open at 0:21",
      frames: framesIn(12, 21),
    },
    at(0),
  );
  const applyId = uuid();
  appendSaved(
    chatId,
    turnId,
    "tool_use",
    {
      call_id: applyId,
      tool: "apply_ops",
      label: "Apply 2 edits",
      input: { base_rev: 1, ops: TURN1_OPS },
    },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "tool_result",
    { call_id: applyId, ok: true, summary: "Draft rev 2", frames: null },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "draft_change",
    { rev_before: 1, rev_after: 2, ops: TURN1_OPS.map(toOpOut), changed: ["l1", "c1"] },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "assistant",
    {
      text: 'Shortened the intro to "Double-click the pivot table\'s tab to rename it." and trimmed the idle second before the double-click, so the first clip now starts at 0:13.',
    },
    at(1),
  );
  appendSaved(
    chatId,
    turnId,
    "result",
    { status: "complete", duration_ms: 21450, cost_usd: 0.031, tokens: 7240 },
    at(1),
  );
}
