import { describe, expect, it } from "vitest";
import { version } from "../versions/test-harness";
import {
  CURRENT_EDIT,
  isFinished,
  progressPct,
  shareVersionLabel,
  versionOptions,
} from "./publish-options";

const list = [version(1, null), version(2, 1), version(3, 2)];

describe("versionOptions", () => {
  it("defaults to the draft's base version when the draft is clean", () => {
    const { options, selected } = versionOptions(
      { dirty: false, base_version_id: "ver-2" },
      list,
      null,
    );
    expect(selected).toBe("ver-2");
    expect(options.map((o) => o.label)).toEqual([
      "v3 · Name 3",
      "v2 · Name 2 (current)",
      "v1 · Name 1",
    ]);
  });

  it("offers and selects the current edit first when the draft is dirty", () => {
    const { options, selected } = versionOptions(
      { dirty: true, base_version_id: "ver-2" },
      list,
      null,
    );
    expect(options[0]).toEqual({
      value: CURRENT_EDIT,
      label: "Current edit (saves as 'Before export')",
    });
    expect(selected).toBe(CURRENT_EDIT);
  });

  it("offers the current edit when nothing was saved yet", () => {
    const { options, selected } = versionOptions({ dirty: false, base_version_id: null }, [], null);
    expect(options).toHaveLength(1);
    expect(selected).toBe(CURRENT_EDIT);
  });

  it("selects the opened version while viewing one", () => {
    expect(versionOptions({ dirty: true, base_version_id: "ver-2" }, list, "ver-1").selected).toBe(
      "ver-1",
    );
  });

  it("has no current-edit option before the draft loads", () => {
    const { options, selected } = versionOptions(undefined, list, null);
    expect(options).toHaveLength(3);
    expect(selected).toBe("ver-3");
  });
});

describe("render helpers", () => {
  it("knows when a render is finished", () => {
    expect(isFinished({ status: "running" })).toBe(false);
    expect(isFinished({ status: "done" })).toBe(true);
    expect(isFinished({ status: "failed" })).toBe(true);
    expect(isFinished(undefined)).toBe(false);
  });
  it("clamps progress", () => {
    expect(progressPct({ pct: 140 })).toBe(100);
    expect(progressPct({ pct: 42.4 })).toBe(42);
    expect(progressPct(undefined)).toBe(0);
  });
  it("labels share links", () => {
    const base = { slug: "s", url: "u", created_at: "2026-12-01T00:00:00Z" };
    expect(shareVersionLabel({ ...base, kind: "raw", version_id: null }, list)).toBe(
      "Original recording",
    );
    expect(shareVersionLabel({ ...base, kind: "cleaned", version_id: "ver-3" }, list)).toBe(
      "Edited video · v3",
    );
    expect(shareVersionLabel({ ...base, kind: "cleaned", version_id: "gone" }, list)).toBe(
      "Edited video",
    );
  });
});
