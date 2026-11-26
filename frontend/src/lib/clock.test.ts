import { describe, expect, it } from "vitest";
import { formatClock, formatLength, formatShorter, formatSpan, lengthChange } from "./clock";

describe("clock formatting", () => {
  it("rounds seconds and uses hours-free minutes through the recording limit", () => {
    expect(formatClock(59.4)).toBe("0:59");
    expect(formatClock(59.5)).toBe("1:00");
    expect(formatClock(900)).toBe("15:00");
    expect(formatClock(3600)).toBe("60:00");
    expect(formatLength(127)).toBe("2:07");
  });

  it("formats spans and time saved", () => {
    expect(formatSpan([42, 46])).toBe("0:42 to 0:46");
    expect(formatShorter(127, 0)).toBe("2:07 shorter");
  });

  it("U7: says a longer cleaned video is longer, and a near-equal one about the same", () => {
    expect(formatShorter(48, 49)).toBe("About the same length"); // within 5 %
    expect(formatShorter(48, 45.7)).toBe("About the same length");
    expect(formatShorter(48, 40)).toBe("0:08 shorter");
    expect(formatShorter(48, 60)).toBe("0:12 longer");
    expect(lengthChange(48, 60)).toEqual({ kind: "longer", by: "0:12" });
    expect(lengthChange(48, 49)).toEqual({ kind: "same" });
  });
});
