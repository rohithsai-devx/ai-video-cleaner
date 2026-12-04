import type { InfiniteData } from "@tanstack/react-query";
import type { Video } from "@/api/types";

type Page = { items: Video[]; next_cursor: string | null };
export type LibraryData = InfiniteData<Page, string | undefined>;

/** The library list with one video replaced by its updated copy (after a rename). */
export function replaceVideo(data: LibraryData | undefined, video: Video): LibraryData | undefined {
  if (!data) return data;
  return {
    ...data,
    pages: data.pages.map((p) => ({
      ...p,
      items: p.items.map((v) => (v.id === video.id ? video : v)),
    })),
  };
}

/** The library list without a deleted video. */
export function removeVideo(data: LibraryData | undefined, id: string): LibraryData | undefined {
  if (!data) return data;
  return {
    ...data,
    pages: data.pages.map((p) => ({ ...p, items: p.items.filter((v) => v.id !== id) })),
  };
}
