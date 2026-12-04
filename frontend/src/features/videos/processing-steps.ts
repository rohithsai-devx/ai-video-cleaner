import type { Video } from "@/api/types";

type StepState = "done" | "current" | "next";
export type ProcessingStep = { label: string; detail?: string; state: StepState };

const ORDER = ["upload", "prepare", "draft"] as const;

function currentIndex(status: Video["status"]): number {
  switch (status) {
    case "uploading":
      return 0;
    case "uploaded":
    case "processing":
      return 1;
    case "drafting":
      return 2;
    default:
      return ORDER.length;
  }
}

const DETAIL: Record<(typeof ORDER)[number], string> = {
  upload: "Waiting for the recording to finish uploading",
  prepare: "Transcribing your narration and reading the screen",
  draft: "The agent is cutting the video and writing the script",
};

const LABEL: Record<(typeof ORDER)[number], string> = {
  upload: "Upload",
  prepare: "Prepare",
  draft: "First draft",
};

/** The progress steps for a video that is not ready yet. Only the current step has a detail line. */
export function processingSteps(status: Video["status"]): ProcessingStep[] {
  const at = currentIndex(status);
  return ORDER.map((key, i) => ({
    label: LABEL[key],
    state: i < at ? "done" : i === at ? "current" : "next",
    ...(i === at ? { detail: DETAIL[key] } : {}),
  }));
}

/** The message shown for a failed video. */
export function failureText(video: Pick<Video, "error">): string {
  return video.error?.trim() || "Something went wrong while preparing this video.";
}
