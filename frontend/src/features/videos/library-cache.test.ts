import { describe, expect, it } from "vitest";
import type { Video } from "@/api/types";
import { removeVideo, replaceVideo, type LibraryData } from "./library-cache";

const v = (id: string, title = id) => ({ id, title }) as Video;
const data: LibraryData = {
  pageParams: [undefined, "c1"],
  pages: [
    { items: [v("a"), v("b")], next_cursor: "c1" },
    { items: [v("c")], next_cursor: null },
  ],
};

describe("library cache", () => {
  it("replaces a renamed video wherever it is", () => {
    const next = replaceVideo(data, v("c", "Renamed"))!;
    expect(next.pages[1].items[0].title).toBe("Renamed");
    expect(next.pages[0]).toEqual(data.pages[0]);
    expect(next.pageParams).toBe(data.pageParams);
  });

  it("removes a deleted video and keeps the cursors", () => {
    const next = removeVideo(data, "a")!;
    expect(next.pages.map((p) => p.items.map((x) => x.id))).toEqual([["b"], ["c"]]);
    expect(next.pages[0].next_cursor).toBe("c1");
  });

  it("leaves an empty cache alone", () => {
    expect(removeVideo(undefined, "a")).toBeUndefined();
    expect(replaceVideo(undefined, v("a"))).toBeUndefined();
  });
});
