import { describe, expect, it } from "vitest";
import { cardMeta, relativeTime } from "./card-meta";

const now = new Date("2026-12-04T12:00:00Z");

describe("relativeTime", () => {
  it("reads naturally at each scale", () => {
    expect(relativeTime("2026-12-04T11:59:30Z", now)).toBe("just now");
    expect(relativeTime("2026-12-04T11:55:00Z", now)).toBe("5 minutes ago");
    expect(relativeTime("2026-12-04T09:00:00Z", now)).toBe("3 hours ago");
    expect(relativeTime("2026-12-03T10:00:00Z", now)).toBe("yesterday");
    expect(relativeTime("2026-11-13T12:00:00Z", now)).toBe("3 weeks ago");
    expect(relativeTime("not a date", now)).toBe("");
  });
});

describe("cardMeta", () => {
  it("shows the saved version when there is one", () => {
    expect(cardMeta({ head_version_n: 3, updated_at: "2026-12-04T11:00:00Z" }, now)).toBe(
      "v3 · Updated 1 hour ago",
    );
  });

  it("leaves the version out before the first save", () => {
    expect(cardMeta({ head_version_n: null, updated_at: "2026-12-04T11:59:50Z" }, now)).toBe(
      "Updated just now",
    );
  });
});
