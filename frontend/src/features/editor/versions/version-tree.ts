import type { VersionListItem, VersionSummary } from "@/api/types";

/** One row of the versions dropdown, top to bottom (newest first along each line). */
export type TreeRow = {
  item: VersionListItem;
  /** Lane: 0 = the main line, 1+ = branches (indented). */
  depth: number;
  /** This row's lane continues down to its parent (same lane, further down the list). */
  lineBelow: boolean;
  /** The row above in this lane is this row's child. */
  lineAbove: boolean;
  /** Lanes (all shallower than `depth`) whose line passes through this row. */
  through: number[];
  /** The bottom row of a branch: its parent sits in the lane to the left. */
  fork: boolean;
};

function byNewest(a: VersionListItem, b: VersionListItem): number {
  return b.created_at.localeCompare(a.created_at) || b.n - a.n;
}

/**
 * Lays out the version tree (parent ids) as a git-style list. Each node's children are ordered
 * newest first; the line holding `mainId` (else the newest child) continues the parent's lane and
 * is listed first, older siblings follow as indented branches, then the parent itself.
 */
export function layoutVersionTree(items: VersionListItem[], mainId?: string | null): TreeRow[] {
  const ids = new Set(items.map((v) => v.id));
  const kids = new Map<string | null, VersionListItem[]>();
  for (const v of items) {
    const parent = v.parent_id && ids.has(v.parent_id) ? v.parent_id : null;
    kids.set(parent, [...(kids.get(parent) ?? []), v]);
  }
  for (const list of kids.values()) list.sort(byNewest);

  // Which nodes lie on the path from a root to `mainId`.
  const onMain = new Set<string>();
  const byId = new Map(items.map((v) => [v.id, v]));
  for (let cur = mainId ? byId.get(mainId) : undefined; cur;) {
    if (onMain.has(cur.id)) break;
    onMain.add(cur.id);
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined;
  }

  const out: { item: VersionListItem; depth: number }[] = [];
  const seen = new Set<string>();
  function walk(node: VersionListItem, depth: number) {
    if (seen.has(node.id)) return;
    seen.add(node.id);
    const children = kids.get(node.id) ?? [];
    const primary = children.find((c) => onMain.has(c.id)) ?? children[0];
    if (primary) walk(primary, depth);
    for (const c of children) if (c !== primary) walk(c, depth + 1);
    out.push({ item: node, depth });
  }
  const roots = kids.get(null) ?? [];
  const mainRoot = roots.find((r) => onMain.has(r.id)) ?? roots[0];
  if (mainRoot) walk(mainRoot, 0);
  for (const r of roots) if (r !== mainRoot) walk(r, 0);

  const index = new Map(out.map((r, i) => [r.item.id, i]));
  const rows: TreeRow[] = out.map((r) => ({
    ...r,
    lineBelow: false,
    lineAbove: false,
    through: [],
    fork: false,
  }));
  rows.forEach((row, i) => {
    const p = row.item.parent_id ? index.get(row.item.parent_id) : undefined;
    if (p === undefined) return;
    const parent = rows[p];
    if (parent.depth === row.depth) {
      row.lineBelow = true;
      parent.lineAbove = true;
      for (let k = i + 1; k < p; k++) {
        if (!rows[k].through.includes(row.depth)) rows[k].through.push(row.depth);
      }
    } else {
      row.fork = true;
    }
  });
  return rows;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "−0:18" / "+1:05" for a length change in seconds. */
export function formatDelta(seconds: number): string {
  const sign = seconds < 0 ? "−" : "+";
  const s = Math.round(Math.abs(seconds));
  return `${sign}${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** One line such as "−2 clips · −0:18 · 3 lines edited · voice changed". */
export function summaryText(summary: VersionSummary, isRoot: boolean): string {
  const parts: string[] = [];
  if (summary.clips_removed) parts.push(`−${plural(summary.clips_removed, "clip")}`);
  if (summary.clips_added) parts.push(`+${plural(summary.clips_added, "clip")}`);
  if (Math.round(Math.abs(summary.length_delta_s)) >= 1) {
    parts.push(formatDelta(summary.length_delta_s));
  }
  if (summary.lines_edited) parts.push(`${plural(summary.lines_edited, "line")} edited`);
  if (summary.voice_changed) parts.push("voice changed");
  if (summary.captions_changed) parts.push("captions changed");
  if (summary.effects_changed) parts.push("effects changed");
  if (parts.length) return parts.join(" · ");
  return isRoot ? "First version" : "No changes";
}

/** "just now", "5 min ago", "3 h ago", "2 d ago", then a short date. */
export function relativeTime(iso: string, now: number = Date.now()): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const min = Math.floor((now - then) / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.floor(min / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.floor(h / 24);
  if (d < 7) return `${d} d ago`;
  return new Date(then).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** Default name for the next save: "Version {max n + 1}". */
export function nextVersionName(items: VersionListItem[] | undefined): string {
  const max = (items ?? []).reduce((m, v) => Math.max(m, v.n), 0);
  return `Version ${max + 1}`;
}

export const VERSION_NAME_MAX = 80;

/** A trimmed name of 1–80 characters, or null. */
export function validVersionName(raw: string): string | null {
  const name = raw.trim();
  return name.length >= 1 && name.length <= VERSION_NAME_MAX ? name : null;
}
