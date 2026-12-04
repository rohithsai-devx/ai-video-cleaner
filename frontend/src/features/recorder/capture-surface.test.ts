import { describe, expect, it } from "vitest";
import { readCaptureSurface } from "./capture-surface";

describe("readCaptureSurface", () => {
  it("passes through the three surfaces getDisplayMedia reports", () => {
    expect(readCaptureSurface("browser")).toBe("browser");
    expect(readCaptureSurface("window")).toBe("window");
    expect(readCaptureSurface("monitor")).toBe("monitor");
  });

  it("is null when the browser does not report one or reports something unknown", () => {
    expect(readCaptureSurface(undefined)).toBeNull();
    expect(readCaptureSurface(null)).toBeNull();
    expect(readCaptureSurface("application")).toBeNull();
  });
});
