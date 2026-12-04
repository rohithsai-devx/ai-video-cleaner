import { isVoiceId } from "./voice-catalog";
import type { Preferences, Video } from "@/api/types";
import { emitVideo } from "./bus";
import { later, nowIso, uuid } from "./clock";
import { db, workspaceId } from "./db";
import { SAMPLE_INDEX } from "./doc";
import { createDraft, saveVersion } from "./drafts";
import { firstDraft, writeTurnZero } from "./fixtures";
import { POSTER_URL, SAMPLE_MP4_URL } from "./media";
import { requestVoice } from "./voice";

/**
 * Simulated preprocess + turn 0. The mocks do not analyse uploaded bytes: every recording becomes the
 * sample recording, with its context index, first draft, v1 and turn-0 chat.
 */
export function newVideo(fields: Partial<Video> & Pick<Video, "id" | "title">): Video {
  const at = nowIso();
  return {
    capture_surface: null,
    created_at: at,
    updated_at: at,
    duration_s: null,
    error: null,
    fps: null,
    head_version_n: null,
    height: null,
    width: null,
    intent: null,
    original_download_url: null,
    playback_url: null,
    poster_url: null,
    settings: null,
    status: "uploading",
    workspace_id: workspaceId(),
    ...fields,
  };
}

/** The media fields of a processed video (all point at the sample recording). */
export function sampleMedia(): Pick<
  Video,
  | "duration_s"
  | "fps"
  | "width"
  | "height"
  | "playback_url"
  | "poster_url"
  | "original_download_url"
> {
  const v = SAMPLE_INDEX.video;
  return {
    duration_s: v.duration,
    fps: v.fps,
    width: v.w,
    height: v.h,
    playback_url: SAMPLE_MP4_URL,
    poster_url: POSTER_URL,
    original_download_url: SAMPLE_MP4_URL,
  };
}

export function setStatus(
  videoId: string,
  status: Video["status"],
  stage: string | null = null,
): void {
  const video = db.videos.get(videoId);
  if (!video) return;
  db.videos.set(videoId, { ...video, status, updated_at: nowIso() });
  emitVideo(videoId, { type: "video.status", data: { status, stage } });
}

/** Creates the first draft (rev 1), saves it as v1 "AI draft" (agent) and writes the turn-0 chat. */
export function finishFirstDraft(videoId: string, prefs: Preferences | null): void {
  const { doc } = firstDraft();
  if (prefs) {
    doc.voice = {
      mode: prefs.voice.mode,
      voice_id: isVoiceId(prefs.voice.voice_id) ? prefs.voice.voice_id : doc.voice.voice_id,
    };
    doc.captions = { ...doc.captions, ...prefs.captions };
    doc.effects.cursor.highlight = prefs.style.cursor_highlight;
    doc.effects.background.enabled = prefs.style.background;
    if (!prefs.style.zoom) doc.effects.zooms = [];
  }
  createDraft(videoId, doc, null, 1);
  saveVersion(videoId, 1, "AI draft", "agent");
  requestVoice(videoId, doc);
  const chatId = uuid();
  db.chats.set(chatId, {
    id: chatId,
    video_id: videoId,
    title: "Edit chat",
    created_at: nowIso(),
    events: [],
    nextSeq: 1,
  });
  const turnId = uuid();
  db.turns.set(turnId, {
    id: turnId,
    chat_id: chatId,
    video_id: videoId,
    kind: "draft",
    status: "complete",
    stop_requested: false,
    steers: [],
  });
  writeTurnZero(chatId, turnId);
}

/** Walks a video through processing → drafting → ready over `ms` total (default ~20 s). */
export function runPipeline(videoId: string, ms = 20_000): void {
  later(ms * 0.05, () => setStatus(videoId, "processing", "transcribe"));
  later(ms * 0.25, () => setStatus(videoId, "processing", "frames"));
  later(ms * 0.45, () => setStatus(videoId, "processing", "scenes"));
  later(ms * 0.6, () => setStatus(videoId, "drafting", "turn 0"));
  later(ms, () => {
    const video = db.videos.get(videoId);
    if (!video) return;
    db.videos.set(videoId, { ...video, ...sampleMedia() });
    finishFirstDraft(videoId, video.settings);
    setStatus(videoId, "ready");
  });
}
