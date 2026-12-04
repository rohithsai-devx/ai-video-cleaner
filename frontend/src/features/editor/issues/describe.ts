import type { EditDocView, Issue, ItemKind } from "@/api/types";

/** Doc-level resources a conflict can name instead of an item id (StaleRev.conflicts). */
const RESOURCES: Record<string, string> = {
  clip_order: "clip order",
  voice: "Voice",
  captions: "Captions",
  audio: "Audio",
  crop: "Crop",
  cursor: "Cursor",
  background: "Background",
};

function shorten(text: string, max = 24): string {
  const t = text.trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

/** The kind of a doc item, or null for a doc-level resource or an id the doc does not hold. */
export function itemKind(doc: EditDocView | null | undefined, id: string): ItemKind | null {
  if (!doc) return null;
  if (doc.clips.some((c) => c.id === id)) return "clip";
  if (doc.lines.some((l) => l.id === id)) return "line";
  if (doc.effects.zooms.some((z) => z.id === id)) return "zoom";
  if (doc.effects.blurs.some((b) => b.id === id)) return "blur";
  if (doc.effects.title_cards.some((t) => t.id === id)) return "title";
  return null;
}

/**
 * Names an item the way the user sees it: Clip 3, Line "Open the…", Zoom 2, Blur 1, Title, Voice,
 * clip order. Looks in each doc in turn (e.g. the newest draft, then the one the user edited).
 */
export function describeItem(docs: (EditDocView | null | undefined)[], id: string): string {
  if (id in RESOURCES) return RESOURCES[id];
  if (id.startsWith("new:")) return "a new item";
  for (const doc of docs) {
    if (!doc) continue;
    const clip = doc.clips.findIndex((c) => c.id === id);
    if (clip >= 0) return `Clip ${clip + 1}`;
    const line = doc.lines.find((l) => l.id === id);
    if (line) return `Line "${shorten(line.text)}"`;
    const zoom = doc.effects.zooms.findIndex((z) => z.id === id);
    if (zoom >= 0) return `Zoom ${zoom + 1}`;
    const blur = doc.effects.blurs.findIndex((b) => b.id === id);
    if (blur >= 0) return `Blur ${blur + 1}`;
    if (doc.effects.title_cards.some((t) => t.id === id)) return "Title";
  }
  return "An item";
}

/** "A", "A and B", "A, B and C" (duplicates dropped). */
export function joinNames(names: string[]): string {
  const unique = [...new Set(names)];
  if (unique.length <= 1) return unique[0] ?? "";
  return `${unique.slice(0, -1).join(", ")} and ${unique[unique.length - 1]}`;
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Same issue across two reads: same rule over the same items. */
export function sameIssue(a: Issue, b: Issue): boolean {
  return a.rule === b.rule && a.ids.join("\n") === b.ids.join("\n");
}

const RANK = { error: 0, warning: 1, info: 2 } as const;

/** The most severe level among `issues`, or null when there are none. */
export function worstSeverity(issues: Issue[]): Issue["severity"] | null {
  let worst: Issue["severity"] | null = null;
  for (const i of issues) if (worst === null || RANK[i.severity] < RANK[worst]) worst = i.severity;
  return worst;
}
