import type {
  DraftView,
  EditDocView,
  PlaybackPlan,
  VersionListItem,
  VersionView,
} from "@/api/types";
import type { components } from "@/api/generated/schema";
import { db, versionsOf, type VersionRow } from "./db";
import { SAMPLE_INDEX, sameDoc, type ContextIndex, type Doc } from "./doc";
import { POSTER_URL, SAMPLE_MP4_URL } from "./media";
import { buildPlan, mediaView } from "./plan";
import { audioFor } from "./voice";

import { toOpOut } from "./ops";

const SAMPLE_LOUDNESS = -38.8;

type VersionSummary = components["schemas"]["VersionSummary"];

/**
 * Read models: docs with line audio, PlaybackPlans and MediaViews. Every video plays the sample
 * recording and uses its context index (the mocks never analyse uploaded bytes).
 */
export function contextFor(videoId: string): ContextIndex {
  void videoId; // every video shares the sample's index
  return SAMPLE_INDEX;
}

export function docView(doc: Doc): EditDocView {
  return {
    ...structuredClone(doc),
    lines: doc.lines.map((l) => ({ ...l, audio: audioFor(doc, l) })),
  };
}

export function planFor(videoId: string, doc: Doc): PlaybackPlan {
  const ctx = contextFor(videoId);
  return buildPlan({
    doc,
    loudnessLufs: SAMPLE_LOUDNESS,
    mezzUrl: SAMPLE_MP4_URL,
    words: ctx.words,
    utterances: ctx.utterances,
    clicks: ctx.clicks,
    audioOf: (l) => audioFor(doc, l),
  });
}

export function isDirty(videoId: string): boolean {
  const draft = db.drafts.get(videoId);
  if (!draft) return false;
  const base = draft.base_version_id ? db.versions.get(draft.base_version_id) : undefined;
  return !base || !sameDoc(base.doc, draft.doc);
}

export function draftView(videoId: string): DraftView | null {
  const draft = db.drafts.get(videoId);
  if (!draft) return null;
  const ctx = contextFor(videoId);
  const doc = docView(draft.doc);
  const playback = planFor(videoId, draft.doc);
  return {
    rev: draft.rev,
    base_version_id: draft.base_version_id,
    dirty: isDirty(videoId),
    can_undo: draft.past.length > 0,
    can_redo: draft.future.length > 0,
    doc,
    playback,
    issues: issuesFor(doc, playback),
    media: mediaView(
      {
        duration: ctx.video.duration,
        w: ctx.video.w,
        h: ctx.video.h,
        poster_url: POSTER_URL,
        loudness_lufs: SAMPLE_LOUDNESS,
      },
      draft.doc.lines.map((l) => audioFor(draft.doc, l)),
    ),
  };
}

export function versionView(v: VersionRow): VersionView {
  return {
    id: v.id,
    n: v.n,
    parent_id: v.parent_id,
    name: v.name,
    author: v.author,
    created_at: v.created_at,
    doc: docView(v.doc),
    playback: planFor(v.video_id, v.doc),
  };
}

const json = (x: unknown) => JSON.stringify(x);

/** What changed against the parent version (all zero/false for a root). */
export function summarize(videoId: string, doc: Doc, parent: Doc | null): VersionSummary {
  if (!parent) {
    return {
      clips_added: 0,
      clips_removed: 0,
      length_delta_s: 0,
      lines_edited: 0,
      voice_changed: false,
      captions_changed: false,
      effects_changed: false,
    };
  }
  const ids = new Set(doc.clips.map((c) => c.id));
  const parentIds = new Set(parent.clips.map((c) => c.id));
  const parentLines = new Map(parent.lines.map((l) => [l.id, l]));
  const lineIds = new Set(doc.lines.map((l) => l.id));
  const linesEdited =
    doc.lines.filter((l) => {
      const p = parentLines.get(l.id);
      return !p || p.text !== l.text || p.clip_id !== l.clip_id || p.offset !== l.offset;
    }).length + parent.lines.filter((l) => !lineIds.has(l.id)).length;
  const length = (d: Doc) => planFor(videoId, d).duration;
  return {
    clips_added: doc.clips.filter((c) => !parentIds.has(c.id)).length,
    clips_removed: parent.clips.filter((c) => !ids.has(c.id)).length,
    length_delta_s: Math.round((length(doc) - length(parent)) * 10) / 10,
    lines_edited: linesEdited,
    voice_changed: json(doc.voice) !== json(parent.voice),
    captions_changed: json(doc.captions) !== json(parent.captions),
    effects_changed: json(doc.effects) !== json(parent.effects),
  };
}

export function versionList(videoId: string): VersionListItem[] {
  return versionsOf(videoId).map((v) => {
    const parent = v.parent_id ? (db.versions.get(v.parent_id)?.doc ?? null) : null;
    return {
      id: v.id,
      n: v.n,
      parent_id: v.parent_id,
      name: v.name,
      author: v.author,
      created_at: v.created_at,
      summary: summarize(videoId, v.doc, parent),
    };
  });
}

export function issuesFor(doc: EditDocView, plan: PlaybackPlan): DraftView["issues"] {
  const issues: DraftView["issues"] = [];
  for (const unit of plan.units) {
    const length = (unit.src[1] - unit.src[0]) / unit.speed + unit.freeze_s;
    if (length < 0.3)
      issues.push({
        rule: "clip_short",
        severity: "warning",
        ids: [unit.clip_id],
        src: unit.src,
        out: [unit.out_start, unit.out_end],
        message: "This clip is under 0.3 seconds. Extend or remove it.",
        fix: [toOpOut({ op: "clip.delete", clip_id: unit.clip_id })],
      });
    for (const line of doc.lines.filter((l) => l.clip_id === unit.clip_id)) {
      const ids = [line.id, unit.clip_id];
      const timing = plan.lines.find((l) => l.line_id === line.id);
      const end = line.offset + (timing?.dur ?? 0);
      const out: [number, number] = [unit.out_start + line.offset, unit.out_start + end];
      if (line.offset >= length) {
        issues.push({
          rule: "line_past_clip",
          severity: "warning",
          ids,
          src: unit.src,
          out,
          message: "This line starts past the end of its clip. Move it earlier.",
          fix: [toOpOut({ op: "line.move", line_id: line.id, clip_id: unit.clip_id, offset: 0 })],
        });
      } else if (doc.voice.mode === "ai" && end > length + 0.001) {
        issues.push({
          rule: "line_overrun",
          severity: "warning",
          ids,
          src: unit.src,
          out,
          message: "Narration holds the last frame. Shorten the line or extend the clip.",
          fix: null,
        });
      }
      if (line.audio?.status === "pending" || line.audio?.status === "failed") {
        const failed = line.audio.status === "failed";
        issues.push({
          rule: failed ? "audio_failed" : "audio_pending",
          severity: failed ? "error" : "info",
          ids,
          src: unit.src,
          out,
          message: failed
            ? "Voice audio failed. Save the line to retry."
            : "Voice audio is being prepared.",
          fix: failed ? [toOpOut({ op: "line.set", line_id: line.id, text: line.text })] : null,
        });
      }
    }
  }
  for (const [items, spans, rule, op] of [
    [doc.effects.zooms, plan.effects.zooms, "zoom_unused", "zoom.delete"],
    [doc.effects.blurs, plan.effects.blurs, "blur_unused", "blur.delete"],
  ] as const) {
    for (const item of items) {
      if (spans.some((span) => span.id === item.id)) continue;
      issues.push({
        rule,
        severity: "warning",
        ids: [item.id],
        src: item.src,
        out: null,
        message: "This effect lies outside the kept clips. Remove it or include its source range.",
        fix: [toOpOut({ op, id: item.id })],
      });
    }
  }
  return issues;
}
