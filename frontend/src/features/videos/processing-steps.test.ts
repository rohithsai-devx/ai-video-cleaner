import { describe, expect, it } from "vitest";
import { failureText, processingSteps } from "./processing-steps";

const states = (s: Parameters<typeof processingSteps>[0]) => processingSteps(s).map((x) => x.state);

describe("processingSteps", () => {
  it("marks earlier steps done and the current one in progress", () => {
    expect(states("uploading")).toEqual(["current", "next", "next"]);
    expect(states("uploaded")).toEqual(["done", "current", "next"]);
    expect(states("processing")).toEqual(["done", "current", "next"]);
    expect(states("drafting")).toEqual(["done", "done", "current"]);
    expect(states("ready")).toEqual(["done", "done", "done"]);
  });

  it("describes only the current step", () => {
    const steps = processingSteps("drafting");
    expect(steps.map((s) => s.label)).toEqual(["Upload", "Prepare", "First draft"]);
    expect(steps[2].detail).toMatch(/agent/);
    expect(steps[0].detail).toBeUndefined();
  });
});

describe("failureText", () => {
  it("uses the video's error, with a fallback", () => {
    expect(failureText({ error: "The recording has no audio." })).toBe(
      "The recording has no audio.",
    );
    expect(failureText({ error: null })).toMatch(/went wrong/);
    expect(failureText({ error: "  " })).toMatch(/went wrong/);
  });
});
