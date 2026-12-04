import type { EditDocView, LineView } from "@/api/types";
import sampleIndex from "./fixtures/sample-index.json";

/** A line as drafts and versions store it: audio is derived on read (design §7), never stored. */
export type Line = Omit<LineView, "audio">;
/** The stored edit document: EditDocView without line audio. */
export type Doc = Omit<EditDocView, "lines"> & { lines: Line[] };

/** The context index shape (design §8), as the sample fixture has it. */
export type ContextIndex = typeof sampleIndex;
export type IndexWord = ContextIndex["words"][number];
export type IndexClick = ContextIndex["clicks"][number];

export const SAMPLE_INDEX: ContextIndex = sampleIndex;

export function cloneDoc(doc: Doc): Doc {
  return structuredClone(doc);
}

export function sameDoc(a: Doc, b: Doc): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function wordCount(text: string): number {
  return text.trim().split(/\s+/).filter(Boolean).length;
}

export const round3 = (n: number) => Math.round(n * 1000) / 1000;
