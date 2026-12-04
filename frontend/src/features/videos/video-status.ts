import type { components } from "@/api/generated/schema";

type Video = components["schemas"]["Video"];
type Tone = "neutral" | "accent" | "success" | "warning" | "danger";

export type StatusBadge = { label: string; tone: Tone };

export function statusBadge(video: Pick<Video, "status">): StatusBadge {
  switch (video.status) {
    case "uploading":
      return { label: "Uploading", tone: "neutral" };
    case "uploaded":
      return { label: "Uploaded", tone: "neutral" };
    case "processing":
      return { label: "Processing", tone: "accent" };
    case "drafting":
      return { label: "Drafting", tone: "accent" };
    case "ready":
      return { label: "Ready", tone: "success" };
    case "failed":
      return { label: "Failed", tone: "danger" };
  }
}

/** Where a library card leads. The editor route replaces the video page in step 2. */
export function videoHref(video: Pick<Video, "id">): string {
  return `/videos/${video.id}`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
