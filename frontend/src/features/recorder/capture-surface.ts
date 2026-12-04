import type { Video } from "@/api/types";

export type CaptureSurface = NonNullable<Video["capture_surface"]>;

const SURFACES: readonly string[] = ["browser", "window", "monitor"] satisfies CaptureSurface[];

/**
 * The shared surface from getDisplayMedia's video track settings (§12): a tab is "browser",
 * a window "window", a whole screen "monitor". Null when the browser does not report it.
 */
export function readCaptureSurface(
  displaySurface: string | null | undefined,
): CaptureSurface | null {
  return displaySurface && SURFACES.includes(displaySurface)
    ? (displaySurface as CaptureSurface)
    : null;
}
