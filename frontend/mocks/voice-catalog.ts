import type { VoiceCatalog, VoiceSettings } from "@/api/types";

/**
 * The voice catalog, mirroring backend/app/shared/voices.json (voice-catalog.test.ts checks they match).
 * `wps` is each voice's measured words per second: the plan estimates a pending line's length as
 * words / wps, and the mock's "real" line audio uses the same number.
 */
export type VoiceId = VoiceSettings["voice_id"];

export const VOICES: VoiceCatalog = {
  default_voice_id: "coral",
  voices: [
    {
      id: "coral",
      label: "Coral",
      hint: "Warm, calm",
      sample_url: "/voice-samples/coral.mp3",
      wps: 3.07,
    },
    {
      id: "ash",
      label: "Ash",
      hint: "Clear, steady",
      sample_url: "/voice-samples/ash.mp3",
      wps: 2.94,
    },
    {
      id: "sage",
      label: "Sage",
      hint: "Neutral, crisp",
      sample_url: "/voice-samples/sage.mp3",
      wps: 3.29,
    },
  ],
};

export const VOICE_IDS: readonly VoiceId[] = ["coral", "ash", "sage"];

export function isVoiceId(id: string): id is VoiceId {
  return (VOICE_IDS as readonly string[]).includes(id);
}

/** The measured words per second of a voice (the default voice's for an unknown id). */
export function wpsOf(voiceId: string): number {
  const v = VOICES.voices.find((x) => x.id === voiceId) ?? VOICES.voices[0]!;
  return v.wps;
}
