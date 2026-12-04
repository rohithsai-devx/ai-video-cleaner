import type { Job, RenderPreset, ShareLink, VersionListItem } from "@/api/types";

/** The picker value that means "save the current edit as a version first". */
export const CURRENT_EDIT = "current-edit";
export const BEFORE_EXPORT_NAME = "Before export";

export type VersionOption = { value: string; label: string };

/**
 * Versions the user can export or share (design §10). The draft's unsaved edit is offered first
 * (and selected) when it is dirty or was never saved; otherwise the opened version, else the
 * draft's base version, is selected.
 */
export function versionOptions(
  draft: { dirty: boolean; base_version_id: string | null } | undefined,
  versions: VersionListItem[] | undefined,
  viewingId: string | null,
): { options: VersionOption[]; selected: string } {
  const list = [...(versions ?? [])].sort((a, b) => b.n - a.n);
  const options: VersionOption[] = [];
  const baseId = draft?.base_version_id ?? null;
  const offerCurrent = Boolean(draft) && (draft?.dirty || baseId === null);
  if (offerCurrent) {
    options.push({ value: CURRENT_EDIT, label: `Current edit (saves as '${BEFORE_EXPORT_NAME}')` });
  }
  for (const v of list) {
    options.push({
      value: v.id,
      label: `v${v.n} · ${v.name}${v.id === baseId ? " (current)" : ""}`,
    });
  }
  const has = (id: string | null) => id !== null && list.some((v) => v.id === id);
  let selected = options[0]?.value ?? "";
  if (viewingId !== null && has(viewingId)) selected = viewingId;
  else if (offerCurrent) selected = CURRENT_EDIT;
  else if (has(baseId)) selected = baseId as string;
  return { options, selected };
}

export const PRESETS: { value: RenderPreset; label: string; hint: string }[] = [
  { value: "mp4_1080", label: "Video, full HD", hint: "MP4 · 1080p" },
  { value: "mp4_720", label: "Video, smaller file", hint: "MP4 · 720p" },
  { value: "gif", label: "Animated GIF", hint: "No sound" },
  { value: "srt", label: "Captions file", hint: ".srt subtitles" },
];

export function presetLabel(preset: RenderPreset): string {
  return PRESETS.find((p) => p.value === preset)?.label ?? preset;
}

export function isFinished(render: Pick<Job, "status"> | undefined): boolean {
  return render?.status === "done" || render?.status === "failed" || render?.status === "cancelled";
}

/** Clamps the server's pct (0–100) for the progress bar. */
export function progressPct(render: Pick<Job, "pct"> | undefined): number {
  const pct = render?.pct ?? 0;
  return Math.max(0, Math.min(100, Math.round(pct)));
}

/** "v3" for a share pointing at a known version, "Original" for raw, "" otherwise. */
export function shareVersionLabel(share: ShareLink, versions: VersionListItem[] | undefined) {
  if (share.kind === "raw") return "Original recording";
  const v = versions?.find((x) => x.id === share.version_id);
  return v ? `Edited video · v${v.n}` : "Edited video";
}
