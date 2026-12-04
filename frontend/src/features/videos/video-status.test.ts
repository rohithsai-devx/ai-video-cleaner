import { describe, expect, it } from "vitest";
import { formatDuration, statusBadge, statusHint, videoHref } from "./video-status";

describe("videoHref", () => {
  it("sends every video to its video page", () => {
    expect(videoHref({ id: "v1" })).toBe("/videos/v1");
  });
});

describe("statusHint", () => {
  it("describes each status", () => {
    expect(statusHint({ status: "uploaded" })).toBe("Original recording");
    expect(statusHint({ status: "drafting" })).toBe("Agent writing the first draft");
    expect(statusHint({ status: "failed" })).toBe("Something went wrong");
  });
});

describe("statusBadge", () => {
  it("labels states", () => {
    expect(statusBadge({ status: "drafting" })).toEqual({ label: "Drafting", tone: "accent" });
    expect(statusBadge({ status: "uploaded" }).label).toBe("Uploaded");
  });
});

describe("formatDuration", () => {
  it("formats m:ss", () => {
    expect(formatDuration(207.4)).toBe("3:27");
    expect(formatDuration(null)).toBe("");
  });
});
