import type { Preferences, PreferencesInput } from "@/api/types";

/** The longest intent the API accepts (POST /videos). */
export const INTENT_MAX = 2000;

/** What a recording starts with: the agent's brief and the settings snapshot sent in POST /videos. */
export type RecordingSetup = { intent: string | null; settings: PreferencesInput };

type Section = keyof Preferences;

/** Returns a copy of `prefs` with one section patched. */
export function patchSection<K extends Section>(
  prefs: Preferences,
  section: K,
  patch: Partial<Preferences[K]>,
): Preferences {
  return { ...prefs, [section]: { ...prefs[section], ...patch } };
}

/** The request body for PUT /preferences and POST /videos `settings`: every field explicit. */
export function toInput(prefs: Preferences): PreferencesInput {
  return {
    voice: { mode: prefs.voice.mode, voice_id: prefs.voice.voice_id },
    cleanup: {
      pauses: prefs.cleanup.pauses,
      filler: prefs.cleanup.filler,
      retakes: prefs.cleanup.retakes,
      slow_parts: prefs.cleanup.slow_parts,
    },
    captions: { enabled: prefs.captions.enabled, style: prefs.captions.style },
    style: {
      zoom: prefs.style.zoom,
      cursor_highlight: prefs.style.cursor_highlight,
      background: prefs.style.background,
    },
  };
}

export function samePreferences(a: Preferences, b: Preferences): boolean {
  return JSON.stringify(toInput(a)) === JSON.stringify(toInput(b));
}

/** Trims the intent; an empty one is sent as null. Longer text is cut to the API limit. */
export function cleanIntent(intent: string): string | null {
  const t = intent.trim().slice(0, INTENT_MAX);
  return t ? t : null;
}

export function toSetup(intent: string, prefs: Preferences): RecordingSetup {
  return { intent: cleanIntent(intent), settings: toInput(prefs) };
}

/** Whether starting a recording should PUT the preferences: remembered and changed since loading. */
export function shouldSave(remember: boolean, saved: Preferences, current: Preferences): boolean {
  return remember && !samePreferences(saved, current);
}
