import type { components } from "@/api/generated/schema";
import { formatClock, formatRate, formatSeconds } from "@/lib/clock";
import { segmentsFromChanges, type PlayerSegment } from "@/lib/cut-map";
import type { TimelineItem, TimelineTrack, WaveformData } from "@/ui/timeline";

type Entry = components["schemas"]["EDLEntry"];
type Change = components["schemas"]["Change"];
type Spot = components["schemas"]["Spot"];
type Chapter = components["schemas"]["Chapter"];
type Keyframe = components["schemas"]["KeyframeThumb"];
type ScriptLine = components["schemas"]["ScriptLine"];

export type ReviewTrackInput = {
  duration: number;
  voice: "ai" | "original";
  /** Which voice the Voice lane (and the player) uses on an AI-voice run. Ignored otherwise. */
  voiceChoice?: VoiceChoice;
  /** Review clips per block_id; null while the voice task is still making it. */
  clips?: Record<string, unknown>;
  /** Blocks whose voice task gave up; the lane offers a retry. */
  failedBlocks?: string[];
  /** Blocks whose text changed in the unsaved draft; they still play the old clip. */
  changedBlocks?: string[];
  entries: Entry[];
  changes: Change[];
  spots: Spot[];
  chapters: Chapter[];
  keyframes: Keyframe[];
  scriptLines: ScriptLine[];
  waveform: WaveformData | null;
};

export function playerSegmentsFromEntries(entries: Entry[], changes: Change[]): PlayerSegment[] {
  const changeById = new Map(changes.map((change) => [change.change_id, change]));
  const activeChanges: Change[] = entries.flatMap((entry) => {
    if (entry.action === "keep") return [];
    const original = changeById.get(entry.seg_id);
    const kind: Change["kind"] =
      entry.action === "speed"
        ? "speed"
        : original && original.kind !== "speed"
          ? original.kind
          : "cut";
    return [
      {
        change_id: entry.seg_id,
        kind,
        span: [entry.src[0], entry.src[1]],
        speed: entry.action === "speed" ? entry.speed : null,
        reason: original?.reason ?? entry.reasoning,
        undone: false,
      },
    ];
  });
  return segmentsFromChanges(activeChanges);
}

function labelForEntry(entry: Entry, change: Change | undefined): string {
  if (change) {
    if (change.kind === "pause") return "Pause removed";
    if (change.kind === "filler") return "Filler word removed";
    if (change.kind === "retake") return "Retake removed";
    if (change.kind === "speed") return `Sped up ${formatRate(entry.speed)}×`;
    return "Cut";
  }
  if (entry.action === "speed") return `Sped up ${formatRate(entry.speed)}×`;
  return "Removed in the cleaned version";
}

function screenItems(
  duration: number,
  keyframes: Keyframe[],
  changes: Change[],
  spots: Spot[],
  entries: Entry[],
): TimelineItem[] {
  const frames = keyframes.slice().sort((a, b) => a.t - b.t);
  const items = frames.map((frame, index): TimelineItem => {
    const start = frame.t;
    const nextTime = frames[index + 1]?.t ?? duration;
    return {
      id: frame.frame_id,
      start,
      end: Math.max(start, nextTime),
      kind: "frame",
      ariaLabel: `Screen at ${formatClock(start)}`,
      thumbnailUrl: frame.url,
    };
  });
  const changeById = new Map(changes.map((change) => [change.change_id, change]));

  for (const entry of entries) {
    if (entry.action === "keep") continue;
    const change = changeById.get(entry.seg_id);
    const label = labelForEntry(entry, change);
    const kind = entry.action === "cut" ? "removed" : "speed";
    const text = entry.action === "speed" ? `${formatRate(entry.speed)}×` : "Removed";
    items.push({
      id: `change-${entry.seg_id}`,
      start: entry.src[0],
      end: entry.src[1],
      kind,
      text,
      ariaLabel: `${label}, ${formatClock(entry.src[0])} to ${formatClock(entry.src[1])}${change ? ` · ${change.reason}` : ""}`,
    });
  }

  for (const spot of spots) {
    items.push({
      id: `spot-${spot.spot_id}`,
      start: spot.span[0],
      end: spot.span[1],
      kind: "needs-you",
      text: "Needs you",
      ariaLabel: `${spot.question} · ${formatClock(spot.span[0])}`,
    });
  }

  return items;
}

export type VoiceChoice = "ai" | "mine";

/** The block a voice clip belongs to: a clip key is the block id, or `block_id#k` for line k. */
export function clipBlockId(clipKey: string): string {
  return clipKey.split("#")[0]!;
}

/** A block's voice is not ready while it has no clip yet or any of its line clips is still null. */
export function blockVoicePending(
  blockId: string,
  clips: Record<string, unknown> | undefined,
): boolean {
  if (!clips) return false;
  const own = Object.entries(clips).filter(([key]) => clipBlockId(key) === blockId);
  return own.length === 0 || own.some(([, clip]) => clip == null);
}

/** The lane prefix for a voice line: why it does not (yet) play the new clip, or nothing. */
export function voiceLineState(
  blockId: string,
  clips: Record<string, unknown> | undefined,
  failedBlocks: string[],
  changedBlocks: string[],
): string {
  if (changedBlocks.includes(blockId)) return "Save to hear the new line · ";
  if (failedBlocks.includes(blockId)) return "Voice failed · ";
  if (blockVoicePending(blockId, clips)) return "Preparing voice… ";
  return "";
}

/** The player badge: what is actually playing, never what will be rendered. */
export function voiceBadge(
  picture: "cleaned-preview" | "file",
  voice: "ai" | "original",
  choice: VoiceChoice,
): string {
  if (picture === "file") return "Full recording · My voice";
  return `Cleaned · ${voice === "ai" && choice === "ai" ? "AI voice" : "My voice"}`;
}

export function buildReviewTracks({
  duration,
  voice,
  voiceChoice = "ai",
  clips,
  failedBlocks = [],
  changedBlocks = [],
  entries,
  changes,
  spots,
  chapters,
  keyframes,
  scriptLines,
  waveform,
}: ReviewTrackInput): TimelineTrack[] {
  const chapterTrack: TimelineTrack = {
    id: "chapters",
    label: "Chapters",
    sublabel: "Sections in this recording",
    items: chapters.map((chapter, index) => ({
      id: `chapter-${index}`,
      start: chapter.start,
      end: chapter.end,
      kind: "chapter",
      text: chapter.title,
      ariaLabel: `${chapter.title}, ${formatClock(chapter.start)} to ${formatClock(chapter.end)}`,
    })),
  };

  const screenTrack: TimelineTrack = {
    id: "screen",
    label: "Screen",
    sublabel: "cuts and speed-ups",
    items: screenItems(duration, keyframes, changes, spots, entries),
  };

  const tracks: TimelineTrack[] = [chapterTrack, screenTrack];

  if (voice === "ai" && voiceChoice === "ai") {
    const narrationItems: TimelineItem[] = [];
    for (const line of scriptLines) {
      narrationItems.push({
        id: `script-${line.block_id}`,
        start: line.start,
        end: line.end,
        kind: "voice-line",
        text: `${voiceLineState(line.block_id, clips, failedBlocks, changedBlocks)}${line.text}`,
        ariaLabel: `AI narration: ${line.text}`,
      });
      if (line.overflow_s > 0) {
        narrationItems.push({
          id: `overflow-${line.block_id}`,
          start: line.end,
          end: line.end + line.overflow_s,
          kind: "overflow",
          text: `+${formatSeconds(line.overflow_s)} s`,
          ariaLabel: `Narration continues ${formatSeconds(line.overflow_s)} seconds past this screen span`,
        });
      }
    }
    tracks.push({ id: "voice", label: "Voice", sublabel: "AI voice", items: narrationItems });
    return tracks;
  }

  const removedItems = entries
    .filter((entry) => entry.action === "cut")
    .map((entry): TimelineItem => ({
      id: `faded-${entry.seg_id}`,
      start: entry.src[0],
      end: entry.src[1],
      kind: "faded",
      ariaLabel: `Removed part, ${formatClock(entry.src[0])} to ${formatClock(entry.src[1])}`,
    }));
  tracks.push({
    id: "voice",
    label: "Voice",
    sublabel: "My voice · removed parts shown faded",
    items: removedItems,
    waveform,
  });

  return tracks;
}
