import { describe, expect, it } from "vitest";
import { formatDuration, statusBadge, statusHint, videoHref } from "./video-status";

const run = { run_id: "r1", status: "queued" as const };

describe("videoHref", () => {
  it("sends uploaded and ready videos to the video page", () => {
    expect(videoHref({ id: "v1", status: "uploaded", current_run: null })).toBe("/videos/v1");
    expect(videoHref({ id: "v1", status: "ready", current_run: run })).toBe("/videos/v1");
  });
  it("sends live and failed states to the run page", () => {
    for (const status of ["processing", "rendering", "failed"] as const) {
      expect(videoHref({ id: "v1", status, current_run: run })).toBe("/runs/r1");
    }
  });
  it("U1: sends a video that needs review straight to the review editor", () => {
    expect(videoHref({ id: "v1", status: "awaiting_review", current_run: run })).toBe(
      "/runs/r1/review",
    );
    expect(videoHref({ id: "v1", status: "awaiting_review", current_run: null })).toBe(
      "/videos/v1",
    );
  });
  it("falls back to the video page without a run", () => {
    expect(videoHref({ id: "v1", status: "processing", current_run: null })).toBe("/videos/v1");
  });
});

describe("statusHint", () => {
  const at = (stage: string | null, status: "processing" | "awaiting_review" = "processing") =>
    statusHint({ status, current_run: { run_id: "r1", status: "preprocessing", stage } });
  it("U2: follows the current run's stage while processing", () => {
    expect(at("preprocess")).toBe("Preparing your video");
    expect(at("agent")).toBe("Agent writing the script");
    expect(at("fix")).toBe("Applying your fix");
    expect(at("fix_running")).toBe("Applying your fix");
    expect(at("something_new")).toBe("Processing");
    expect(at(null)).toBe("Processing");
    expect(statusHint({ status: "processing", current_run: null })).toBe("Processing");
  });
  it("U2: says a fix is running while the video waits for review", () => {
    expect(at("fix", "awaiting_review")).toBe("Applying your fix");
    expect(at("review", "awaiting_review")).toBe("Waiting for your review");
  });
});

describe("statusBadge", () => {
  it("labels states", () => {
    expect(statusBadge({ status: "awaiting_review" })).toEqual({
      label: "Needs review",
      tone: "warning",
    });
    expect(statusBadge({ status: "uploaded" }).label).toBe("Uploaded");
  });
});

describe("formatDuration", () => {
  it("formats m:ss", () => {
    expect(formatDuration(207.4)).toBe("3:27");
    expect(formatDuration(null)).toBe("");
  });
});
