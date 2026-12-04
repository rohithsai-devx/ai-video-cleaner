import type { components } from "@/api/generated/schema";
import type { ChatEvent, Preferences, Render, ShareLink, Video } from "@/api/types";
import type { Doc } from "./doc";
import type { Counters } from "./ops";

/**
 * The mock layer's in-memory database. Plain maps, emptied by `clearDb` (seed.ts reseeds them).
 * Rows hold generated API types wherever the API returns them as-is.
 */
export type VersionRow = {
  id: string;
  video_id: string;
  n: number;
  parent_id: string | null;
  name: string;
  author: "agent" | "user";
  created_at: string;
  doc: Doc;
};

export type DraftRow = {
  video_id: string;
  rev: number;
  base_version_id: string | null;
  doc: Doc;
  /** Undo stack (one entry per PATCH) and redo stack; a new PATCH clears redo. */
  past: Doc[];
  future: Doc[];
  counters: Counters;
  revisions: Map<number, Doc>;
};

export type ChatRow = {
  id: string;
  video_id: string;
  title: string;
  created_at: string;
  /** Saved events only (design §10); live events go straight to the stream. */
  events: ChatEvent[];
  nextSeq: number;
};

export type TurnRow = {
  id: string;
  chat_id: string;
  video_id: string;
  kind: "draft" | "chat";
  status: "queued" | "running" | "complete" | "stopped" | "failed";
  stop_requested: boolean;
  /** Steer messages not yet acknowledged by the running turn. */
  steers: string[];
};

export type RenderRow = Render & { video_id: string };
export type ShareRow = ShareLink & { video_id: string };
export type UploadRow = { received: number; complete: boolean };
type Me = components["schemas"]["Me"];

/** Same defaults as backend/app/contracts/preferences.py. */
export function defaultPreferences(): Preferences {
  return {
    voice: { mode: "ai", voice_id: "coral" },
    cleanup: { pauses: true, filler: true, retakes: true, slow_parts: true },
    captions: { enabled: true, style: "box" },
    style: { zoom: true, cursor_highlight: true, background: false },
  };
}

export const db = {
  me: null as Me | null,
  prefs: null as Preferences | null,
  videos: new Map<string, Video>(),
  drafts: new Map<string, DraftRow>(),
  versions: new Map<string, VersionRow>(),
  chats: new Map<string, ChatRow>(),
  turns: new Map<string, TurnRow>(),
  renders: new Map<string, RenderRow>(),
  shares: [] as ShareRow[],
  uploads: new Map<string, UploadRow>(),
};

export function clearDb(): void {
  db.me = null;
  db.prefs = null;
  db.videos.clear();
  db.drafts.clear();
  db.versions.clear();
  db.chats.clear();
  db.turns.clear();
  db.renders.clear();
  db.shares = [];
  db.uploads.clear();
}

export function workspaceId(): string {
  return db.me?.workspaces[0]?.id ?? "";
}

export function versionsOf(videoId: string): VersionRow[] {
  return [...db.versions.values()].filter((v) => v.video_id === videoId).sort((a, b) => a.n - b.n);
}

export function chatsOf(videoId: string): ChatRow[] {
  return [...db.chats.values()].filter((c) => c.video_id === videoId);
}

/** The queued or running turn of a video, if any (one per video, design §11). */
export function activeTurn(videoId: string): TurnRow | undefined {
  return [...db.turns.values()].find(
    (t) => t.video_id === videoId && (t.status === "queued" || t.status === "running"),
  );
}
