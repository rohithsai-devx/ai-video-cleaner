import { describe, expect, it } from "vitest";
import { summary, version } from "./test-harness";
import {
  formatDelta,
  layoutVersionTree,
  nextVersionName,
  relativeTime,
  summaryText,
  validVersionName,
} from "./version-tree";

const ids = (rows: ReturnType<typeof layoutVersionTree>) =>
  rows.map((r) => `${r.item.n}@${r.depth}`);

describe("layoutVersionTree", () => {
  it("lists a single line newest first, connected", () => {
    const rows = layoutVersionTree([version(1, null), version(2, 1), version(3, 2)]);
    expect(ids(rows)).toEqual(["3@0", "2@0", "1@0"]);
    expect(rows.map((r) => [r.lineAbove, r.lineBelow])).toEqual([
      [false, true],
      [true, true],
      [true, false],
    ]);
  });

  it("puts the newest child on the main line and older siblings as indented branches", () => {
    // v1 → v2, v1 → v3 → v4 (v3 newer than v2)
    const rows = layoutVersionTree([version(1, null), version(2, 1), version(3, 1), version(4, 3)]);
    expect(ids(rows)).toEqual(["4@0", "3@0", "2@1", "1@0"]);
    const branch = rows[2];
    expect(branch.fork).toBe(true);
    expect(branch.lineBelow).toBe(false);
    expect(branch.through).toEqual([0]); // the main line runs past the branch to v1
    expect(rows[1].lineBelow).toBe(true);
  });

  it("keeps the line holding mainId on lane 0", () => {
    const rows = layoutVersionTree(
      [version(1, null), version(2, 1), version(3, 1), version(4, 3)],
      "ver-2",
    );
    expect(ids(rows)).toEqual(["2@0", "4@1", "3@1", "1@0"]);
    expect(rows[1].lineBelow).toBe(true); // v4 → v3 inside the branch
    expect(rows[2].fork).toBe(true);
    expect(rows[1].through).toEqual([0]);
  });

  it("nests branches of branches deeper and survives unknown parents", () => {
    const rows = layoutVersionTree([
      version(1, null),
      version(2, 1),
      version(3, 2),
      version(4, 2),
      version(5, 3),
      version(6, 99),
    ]);
    // v6's parent is missing: it is shown as another (newer) root.
    expect(ids(rows)).toEqual(["6@0", "4@0", "5@1", "3@1", "2@0", "1@0"]);
  });

  it("handles an empty list", () => {
    expect(layoutVersionTree([])).toEqual([]);
  });
});

describe("summaryText", () => {
  it("joins the changes into one line", () => {
    expect(
      summaryText(
        summary({ clips_removed: 2, length_delta_s: -18.2, lines_edited: 3, voice_changed: true }),
        false,
      ),
    ).toBe("−2 clips · −0:18 · 3 lines edited · voice changed");
    expect(
      summaryText(summary({ clips_added: 1, length_delta_s: 65, captions_changed: true }), false),
    ).toBe("+1 clip · +1:05 · captions changed");
    expect(summaryText(summary({ lines_edited: 1, effects_changed: true }), false)).toBe(
      "1 line edited · effects changed",
    );
  });

  it("says what an empty summary means", () => {
    expect(summaryText(summary(), true)).toBe("First version");
    expect(summaryText(summary({ length_delta_s: 0.3 }), false)).toBe("No changes");
  });

  it("formats deltas", () => {
    expect(formatDelta(-18)).toBe("−0:18");
    expect(formatDelta(125)).toBe("+2:05");
  });
});

describe("relativeTime", () => {
  const now = Date.UTC(2026, 11, 4, 12, 0);
  it("reads like the prototype", () => {
    expect(relativeTime(new Date(now - 20_000).toISOString(), now)).toBe("just now");
    expect(relativeTime(new Date(now - 5 * 60_000).toISOString(), now)).toBe("5 min ago");
    expect(relativeTime(new Date(now - 3 * 3600_000).toISOString(), now)).toBe("3 h ago");
    expect(relativeTime(new Date(now - 2 * 86400_000).toISOString(), now)).toBe("2 d ago");
    expect(relativeTime("nope", now)).toBe("");
  });
});

describe("version names", () => {
  it("defaults to the next number", () => {
    expect(nextVersionName(undefined)).toBe("Version 1");
    expect(nextVersionName([version(1, null), version(4, 1)])).toBe("Version 5");
  });
  it("accepts 1–80 characters after trimming", () => {
    expect(validVersionName("  Intro tightened ")).toBe("Intro tightened");
    expect(validVersionName("   ")).toBeNull();
    expect(validVersionName("x".repeat(80))).toHaveLength(80);
    expect(validVersionName("x".repeat(81))).toBeNull();
  });
});
