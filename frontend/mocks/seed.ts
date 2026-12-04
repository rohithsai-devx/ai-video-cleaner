import { resetBus } from "./bus";
import { cancelTimers, nowIso } from "./clock";
import { clearDb, db, defaultPreferences } from "./db";
import { createDraft } from "./drafts";
import {
  applyFixture,
  firstDraft,
  SAMPLE_INTENT,
  SAMPLE_TITLE,
  TURN1_OPS,
  V3_OPS,
  writeSampleTurn,
  writeTurnZero,
} from "./fixtures";
import { newVideo, runPipeline, sampleMedia } from "./pipeline";
import { resetVoice, seedVoice } from "./voice";

/** Fixed ids, so a bookmarked editor URL still works after a reload (the mock state resets on load). */
export const IDS = {
  user: "5e7c0000-0000-4000-8000-000000000001",
  workspace: "5e7c0000-0000-4000-8000-000000000002",
  sample: "5e7c0000-0000-4000-8000-0000000000a1",
  processing: "5e7c0000-0000-4000-8000-0000000000a2",
  failed: "5e7c0000-0000-4000-8000-0000000000a3",
  v1: "5e7c0000-0000-4000-8000-0000000000b1",
  v2: "5e7c0000-0000-4000-8000-0000000000b2",
  v3: "5e7c0000-0000-4000-8000-0000000000b3",
  chat: "5e7c0000-0000-4000-8000-0000000000c1",
  turn0: "5e7c0000-0000-4000-8000-0000000000d0",
  turn1: "5e7c0000-0000-4000-8000-0000000000d1",
} as const;

const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();

/** Cancels simulated work and reseeds every store. Called by startMocks and by tests. */
export function resetMocks(opts: { processing?: boolean } = {}): void {
  cancelTimers();
  resetBus();
  resetVoice();
  clearDb();
  seed(opts.processing ?? true);
}

function seed(processing: boolean): void {
  db.me = {
    user: { id: IDS.user, email: "dev@stepwise.local", name: "Dev User" },
    workspaces: [{ id: IDS.workspace, name: "Stepwise dev", role: "owner" }],
  };
  const prefs = defaultPreferences();

  // The sample: ready, three versions (v1 agent draft, v2 user edit, v3 branch from v1), draft on v2.
  db.videos.set(
    IDS.sample,
    newVideo({
      id: IDS.sample,
      title: SAMPLE_TITLE,
      intent: SAMPLE_INTENT,
      settings: prefs,
      capture_surface: "browser",
      status: "ready",
      head_version_n: 2,
      created_at: ago(60 * 26),
      updated_at: ago(40),
      ...sampleMedia(),
    }),
  );
  const v1 = firstDraft().doc;
  const v2 = applyFixture(v1, TURN1_OPS);
  const v3 = applyFixture(v1, V3_OPS);
  const versions = [
    {
      id: IDS.v1,
      n: 1,
      parent_id: null,
      name: "AI draft",
      author: "agent" as const,
      doc: v1,
      at: ago(60 * 26),
    },
    {
      id: IDS.v2,
      n: 2,
      parent_id: IDS.v1,
      name: "Tighter intro",
      author: "user" as const,
      doc: v2,
      at: ago(60 * 25),
    },
    {
      id: IDS.v3,
      n: 3,
      parent_id: IDS.v1,
      name: "Bold captions, Ash voice",
      author: "user" as const,
      doc: v3,
      at: ago(50),
    },
  ];
  for (const v of versions) {
    db.versions.set(v.id, {
      id: v.id,
      video_id: IDS.sample,
      n: v.n,
      parent_id: v.parent_id,
      name: v.name,
      author: v.author,
      created_at: v.at,
      doc: v.doc,
    });
    seedVoice(v.doc);
  }
  // rev 5: turn 0 (1), the chat turn (2), checkout v1 (3), bold/Ash (4), checkout v2 (5).
  createDraft(IDS.sample, v2, IDS.v2, 5);
  db.chats.set(IDS.chat, {
    id: IDS.chat,
    video_id: IDS.sample,
    title: "Edit chat",
    created_at: ago(60 * 26),
    events: [],
    nextSeq: 1,
  });
  for (const [id, kind] of [
    [IDS.turn0, "draft"],
    [IDS.turn1, "chat"],
  ] as const) {
    db.turns.set(id, {
      id,
      chat_id: IDS.chat,
      video_id: IDS.sample,
      kind,
      status: "complete",
      stop_requested: false,
      steers: [],
    });
  }
  writeTurnZero(IDS.chat, IDS.turn0, 60 * 26);
  writeSampleTurn(IDS.chat, IDS.turn1, 60 * 25 + 5);

  // A recording still processing: processing → drafting → ready over ~25 s.
  db.videos.set(
    IDS.processing,
    newVideo({
      id: IDS.processing,
      title: "Share a Sheets file with the team",
      settings: prefs,
      capture_surface: "monitor",
      status: "processing",
      created_at: ago(1),
      updated_at: nowIso(),
    }),
  );
  if (processing) runPipeline(IDS.processing, 25_000);

  // A failed one.
  db.videos.set(
    IDS.failed,
    newVideo({
      id: IDS.failed,
      title: "Quarterly report walkthrough",
      settings: prefs,
      capture_surface: "window",
      status: "failed",
      error: "Processing failed: the recording has no video frames after 0:03. Record it again.",
      created_at: ago(60 * 50),
      updated_at: ago(60 * 50),
    }),
  );
}
