import type { components } from "@/api/generated/schema";

export type Mode = "review" | "auto";
export type Voice = "original" | "ai";
export type FixOptions = components["schemas"]["FixOptions"];

export const DEFAULT_FIX_OPTIONS: FixOptions = {
  pauses: true,
  filler: true,
  retakes: true,
  slow_parts: true,
};

// The selected voice travels as voice_id only for AI voiceover.
export function runRequestBody({
  mode,
  voice,
  voiceId,
  fixOptions,
  intent,
}: {
  mode: Mode;
  voice: Voice;
  voiceId: string;
  fixOptions: FixOptions;
  intent?: string;
}): {
  mode: Mode;
  voice: Voice;
  voice_id?: string;
  fix_options: FixOptions;
  intent?: string;
} {
  const trimmed = intent?.trim();
  return {
    mode,
    voice,
    ...(voice === "ai" ? { voice_id: voiceId } : {}),
    fix_options: { ...fixOptions },
    ...(trimmed ? { intent: trimmed } : {}),
  };
}

export type RunSettings = { mode: Mode; voice: Voice; voiceId: string; fixOptions: FixOptions };

/** "Clean again" starts from the settings of the run that made the video, or the defaults. */
export function seededSettings(
  run?: Pick<components["schemas"]["Run"], "mode" | "voice" | "voice_id" | "fix_options">,
): RunSettings {
  return {
    mode: run?.mode ?? "review",
    voice: run?.voice ?? "original",
    voiceId: run?.voice_id ?? "",
    fixOptions: { ...DEFAULT_FIX_OPTIONS, ...run?.fix_options },
  };
}
