import { describe, expect, it } from "vitest";
import demo from "../../../e2e/fixtures/proposal-demo.json";
import type { components } from "@/api/generated/schema";
import {
  blockVoicePending,
  buildReviewTracks,
  clipBlockId,
  playerSegmentsFromEntries,
  voiceBadge,
  voiceLineState,
} from "./review-track-model";

type ProposalView = components["schemas"]["ProposalView"];
const fixture = demo as unknown as ProposalView;

describe("review track model", () => {
  it("draws one Voice lane that follows the AI / My voice switch on an AI-voice run", () => {
    const input = {
      duration: 372,
      voice: "ai" as const,
      entries: fixture.proposal.edit_plan.entries,
      changes: fixture.changes,
      spots: fixture.spots,
      chapters: fixture.chapters,
      keyframes: fixture.keyframes,
      scriptLines: fixture.script_lines,
      waveform: { rate: 50, peaks: [0.1] },
    };
    const mine = buildReviewTracks({ ...input, voiceChoice: "mine" });
    expect(mine.filter((track) => track.label === "Voice")).toHaveLength(1);
    expect(mine[2]).toMatchObject({ sublabel: "My voice · removed parts shown faded" });
    expect(mine[2]?.waveform).toEqual({ rate: 50, peaks: [0.1] });
    const first = fixture.script_lines[0];
    const ai = buildReviewTracks({ ...input, clips: first ? { [first.block_id]: null } : {} });
    expect(ai[2]?.items[0]?.text).toMatch(/^Preparing voice…/);
  });

  it("badges what actually plays", () => {
    expect(voiceBadge("cleaned-preview", "ai", "ai")).toBe("Cleaned · AI voice");
    expect(voiceBadge("cleaned-preview", "ai", "mine")).toBe("Cleaned · My voice");
    expect(voiceBadge("cleaned-preview", "original", "ai")).toBe("Cleaned · My voice");
    expect(voiceBadge("file", "ai", "ai")).toBe("Full recording · My voice");
  });

  it("builds the four demo tracks with chapters, screen edits, spots, narration and waveform", () => {
    const tracks = buildReviewTracks({
      duration: 372,
      voice: "ai",
      entries: fixture.proposal.edit_plan.entries,
      changes: fixture.changes,
      spots: fixture.spots,
      chapters: fixture.chapters,
      keyframes: fixture.keyframes,
      scriptLines: fixture.script_lines,
      waveform: { rate: 50, peaks: [0.1, 0.7, 0.35] },
    });

    expect(tracks.map((track) => track.label)).toEqual(["Chapters", "Screen", "Voice"]);
    expect(tracks[2]?.sublabel).toBe("AI voice");
    expect(tracks[0]?.items).toHaveLength(4);
    expect(tracks[1]?.items.filter((item) => item.thumbnailUrl)).toHaveLength(8);
    expect(tracks[1]?.items.filter((item) => item.kind === "removed")).toHaveLength(6);
    expect(tracks[1]?.items.find((item) => item.kind === "speed")?.text).toBe("2×");
    expect(tracks[1]?.items.filter((item) => item.kind === "needs-you")).toHaveLength(3);
    expect(tracks[2]?.items.find((item) => item.kind === "overflow")?.text).toBe("+4 s");
    const publicLabels = tracks.flatMap((track) =>
      track.items.map((item) => `${item.text ?? ""} ${item.ariaLabel}`),
    );
    expect(publicLabels.join(" ")).not.toMatch(/spot-narration|pause-1|block-create/);
  });

  it("omits the AI voice track in my-voice mode and fades only removed source spans", () => {
    const tracks = buildReviewTracks({
      duration: 372,
      voice: "original",
      entries: fixture.proposal.edit_plan.entries,
      changes: fixture.changes,
      spots: fixture.spots,
      chapters: fixture.chapters,
      keyframes: fixture.keyframes,
      scriptLines: fixture.script_lines,
      waveform: null,
    });

    expect(tracks.map((track) => track.label)).toEqual(["Chapters", "Screen", "Voice"]);
    expect(tracks[2]).toMatchObject({ sublabel: "My voice · removed parts shown faded" });
    expect(tracks[2]?.waveform).toBeNull();
  });

  it("removes an undone cut from the timeline immediately", () => {
    const entries = fixture.proposal.edit_plan.entries.map((entry) =>
      entry.seg_id === "pause-1" ? { ...entry, action: "keep" as const } : entry,
    );
    const tracks = buildReviewTracks({
      duration: 372,
      voice: "original",
      entries,
      changes: fixture.changes,
      spots: fixture.spots,
      chapters: fixture.chapters,
      keyframes: fixture.keyframes,
      scriptLines: fixture.script_lines,
      waveform: null,
    });

    expect(tracks[1]?.items.some((item) => item.id === "change-pause-1")).toBe(false);
    expect(tracks[2]?.items.some((item) => item.start === 10 && item.end === 30)).toBe(false);
  });

  it("builds cleaned-preview segments from the current EDL, including undo state", () => {
    const entries = fixture.proposal.edit_plan.entries.map((entry) =>
      entry.seg_id === "pause-1" ? { ...entry, action: "keep" as const } : entry,
    );
    const segments = playerSegmentsFromEntries(entries, fixture.changes);

    expect(segments).toHaveLength(7);
    expect(segments.some((segment) => segment.start === 10 && segment.end === 30)).toBe(false);
    expect(segments.filter((segment) => segment.kind === "removed")).toHaveLength(5);
    expect(segments.filter((segment) => segment.kind === "speed")).toHaveLength(2);
  });
});

describe("voice line state", () => {
  it("marks unsaved text, failed voice and clips still being made, in that order", () => {
    const clips = { b1: null, b2: { url: "/c2.wav" } };
    expect(voiceLineState("b1", clips, [], ["b1"])).toBe("Save to hear the new line · ");
    expect(voiceLineState("b1", clips, ["b1"], [])).toBe("Voice failed · ");
    expect(voiceLineState("b1", clips, [], [])).toBe("Preparing voice… ");
    expect(voiceLineState("b2", clips, [], [])).toBe("");
  });

  it("treats line clips (block_id#k) as the block's voice: preparing while any line is null", () => {
    const clips = { "b1#0": { url: "/l0.wav" }, "b1#1": null, "b2#0": { url: "/m0.wav" } };
    expect(voiceLineState("b1", clips, [], [])).toBe("Preparing voice… ");
    expect(voiceLineState("b1", clips, ["b1"], [])).toBe("Voice failed · ");
    expect(voiceLineState("b2", clips, [], [])).toBe("");
    expect(voiceLineState("b3", clips, [], [])).toBe("Preparing voice… ");
  });
});

describe("clip keys", () => {
  it("maps a clip key to its block", () => {
    expect(clipBlockId("b1")).toBe("b1");
    expect(clipBlockId("b1#2")).toBe("b1");
  });

  it("finds a block's voice pending while it has no clip or any null line clip", () => {
    expect(blockVoicePending("b1", { b1: { url: "/c.wav" } })).toBe(false);
    expect(blockVoicePending("b1", { b1: null })).toBe(true);
    expect(blockVoicePending("b1", { "b1#0": { url: "/l0.wav" }, "b1#1": undefined })).toBe(true);
    expect(blockVoicePending("b1", { "b1#0": { url: "/l0.wav" }, "b10#0": null })).toBe(false);
    expect(blockVoicePending("b1", {})).toBe(true);
    expect(blockVoicePending("b1", undefined)).toBe(false);
  });
});
