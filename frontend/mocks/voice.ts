import type { LineAudio } from "@/api/types";
import { emitVideo } from "./bus";
import { between, later } from "./clock";
import { db } from "./db";
import { type Doc, type Line } from "./doc";
import { estimateDur } from "./plan";
import { voiceSampleUrl } from "./media";

/**
 * Line audio as a content-addressed cache keyed by (text, voice_id), like voice_clips (design §6).
 * A new key is pending and becomes ready 1.5-3 s later, then audio.ready goes out on the video stream
 * for every line of that video's draft that uses the key. The audio file is the voice's sample clip
 * (a real mp3 in public/); its duration is estimated using the selected voice.
 */
type ClipRow = { status: LineAudio["status"]; dur: number | null; url: string | null };

const clips = new Map<string, ClipRow>();

const keyOf = (text: string, voiceId: string) => `${voiceId}\u0000${text}`;

export function resetVoice(): void {
  clips.clear();
}

/** The audio a read response shows for `line`; null when the doc's voice mode is not "ai". */
export function audioFor(doc: Doc, line: Line): LineAudio | null {
  if (doc.voice.mode !== "ai") return null;
  const clip = clips.get(keyOf(line.text, doc.voice.voice_id));
  if (!clip) return { status: "pending", dur: null, url: null };
  return { status: clip.status, dur: clip.dur, url: clip.url };
}

function readyClip(text: string, voiceId: string): ClipRow {
  return {
    status: "ready",
    dur: estimateDur(text, voiceId),
    url: voiceSampleUrl(voiceId),
  };
}

/** Marks every line of `doc` ready at once (seeded fixtures). */
export function seedVoice(doc: Doc): void {
  if (doc.voice.mode !== "ai") return;
  for (const l of doc.lines)
    clips.set(keyOf(l.text, doc.voice.voice_id), readyClip(l.text, doc.voice.voice_id));
}

/** Enqueues voice jobs for lines of `doc` whose (text, voice) is not cached yet. */
export function requestVoice(videoId: string, doc: Doc): void {
  if (doc.voice.mode !== "ai") return;
  const voiceId = doc.voice.voice_id;
  for (const line of doc.lines) {
    const key = keyOf(line.text, voiceId);
    if (clips.has(key)) continue;
    clips.set(key, { status: "pending", dur: null, url: null });
    later(between(1500, 3000), () => {
      const ready = readyClip(line.text, voiceId);
      clips.set(key, ready);
      const draft = db.drafts.get(videoId);
      if (!draft || draft.doc.voice.voice_id !== voiceId) return;
      for (const l of draft.doc.lines) {
        if (l.text !== line.text) continue;
        emitVideo(videoId, {
          type: "audio.ready",
          data: { line_id: l.id, dur: ready.dur ?? 0, url: ready.url ?? "" },
        });
      }
    });
  }
}
