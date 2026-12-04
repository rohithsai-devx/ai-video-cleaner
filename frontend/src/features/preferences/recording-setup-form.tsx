"use client";

import { Pause, Play } from "@phosphor-icons/react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { Preferences, VoiceOption } from "@/api/types";
import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import { RadioGroup } from "@/ui/radio-group";
import { SegmentedControl } from "@/ui/segmented-control";
import { Skeleton } from "@/ui/skeleton";
import { Switch } from "@/ui/switch";
import { INTENT_MAX, patchSection } from "./recording-setup";
import type { RecordingSetupState } from "./use-recording-setup";

type VoiceMode = Preferences["voice"]["mode"];
type CaptionStyle = Preferences["captions"]["style"];

const VOICE_MODES: { value: VoiceMode; label: string; hint: string }[] = [
  {
    value: "ai",
    label: "AI voice",
    hint: "Your narration, re-read from the cleaned script.",
  },
  { value: "original", label: "Original audio", hint: "Keeps your own voice, cut to match." },
  { value: "none", label: "No voiceover", hint: "A silent video; captions carry the words." },
];

const CLEANUPS: { key: keyof Preferences["cleanup"]; label: string; hint: string }[] = [
  { key: "pauses", label: "Pauses", hint: "Trim long silences between sentences." },
  { key: "filler", label: "Filler words", hint: "Drop “um”, “uh” and similar." },
  { key: "retakes", label: "Retakes", hint: "Keep only the best take when you repeat yourself." },
  { key: "slow_parts", label: "Slow parts", hint: "Speed up loading screens and long typing." },
];

const CAPTION_STYLES: { value: CaptionStyle; label: string }[] = [
  { value: "box", label: "Box" },
  { value: "bold", label: "Bold" },
  { value: "minimal", label: "Minimal" },
];

const STYLES: { key: keyof Preferences["style"]; label: string; hint: string }[] = [
  { key: "zoom", label: "Auto-zoom on clicks", hint: "Zoom in where you click, then ease out." },
  { key: "cursor_highlight", label: "Highlight clicks", hint: "A soft ring wherever you click." },
  {
    key: "background",
    label: "Background & padding",
    hint: "Frame the recording on a backdrop with padding.",
  },
];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3 border-t border-line pt-6 first:border-t-0 first:pt-0">
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

/** The pre-record choices (§13). Controlled by useRecordingSetup; the recorder reads them on start. */
export function RecordingSetupForm({ setup }: { setup: RecordingSetupState }) {
  const intentId = useId();
  const { prefs } = setup;

  if (setup.status === "error") {
    return (
      <div role="alert" className="flex flex-col items-start gap-3">
        <p className="text-sm text-danger">
          Could not load your recording settings. You can still record with the defaults.
        </p>
        <Button variant="secondary" onClick={setup.retry}>
          Try again
        </Button>
      </div>
    );
  }
  if (!prefs) {
    return (
      <div aria-label="Loading your settings" aria-busy="true" className="flex flex-col gap-4">
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  const set = <K extends keyof Preferences>(section: K, patch: Partial<Preferences[K]>) =>
    setup.setPrefs(patchSection(prefs, section, patch));

  return (
    <div className="flex flex-col gap-6">
      <section className="flex flex-col gap-2">
        <label htmlFor={intentId} className="text-lg font-semibold">
          What is this video for?
        </label>
        <p id={`${intentId}-hint`} className="text-[13px] text-muted">
          Optional. Tell the agent who will watch it and what they should take away.
        </p>
        <textarea
          id={intentId}
          aria-describedby={`${intentId}-hint`}
          value={setup.intent}
          maxLength={INTENT_MAX}
          rows={3}
          onChange={(e) => setup.setIntent(e.target.value)}
          placeholder="A two-minute walkthrough of the new billing page for our support team"
          className="min-h-24 resize-y rounded-xl border border-line-strong bg-surface px-3.5 py-2.5 text-sm text-ink placeholder:text-faint focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
        />
      </section>

      <Section title="Voice">
        <RadioGroup
          name="voice-mode"
          legend="Voiceover"
          value={prefs.voice.mode}
          onChange={(mode) => set("voice", { mode: mode as VoiceMode })}
          options={VOICE_MODES}
        />
        {prefs.voice.mode === "ai" ? (
          <VoicePicker
            voices={setup.voices}
            value={prefs.voice.voice_id}
            onChange={(voice_id) => set("voice", { voice_id })}
          />
        ) : null}
      </Section>

      <Section title="Cleanup">
        <p className="-mt-1 text-[13px] text-muted">
          What the agent may cut. Anything off is left as you recorded it.
        </p>
        <div className="grid gap-2 sm:grid-cols-2">
          {CLEANUPS.map((c) => (
            <Switch
              key={c.key}
              label={c.label}
              hint={c.hint}
              checked={prefs.cleanup[c.key]}
              onChange={(e) => set("cleanup", { [c.key]: e.target.checked })}
            />
          ))}
        </div>
      </Section>

      <Section title="Captions">
        <Switch
          label="Captions"
          hint="Shown on the video, from the final script."
          checked={prefs.captions.enabled}
          onChange={(e) => set("captions", { enabled: e.target.checked })}
        />
        {prefs.captions.enabled ? (
          <SegmentedControl
            name="caption-style"
            legend="Caption style"
            value={prefs.captions.style}
            onChange={(style) => set("captions", { style: style as CaptionStyle })}
            options={CAPTION_STYLES}
          />
        ) : null}
      </Section>

      <Section title="Style">
        <div className="grid gap-2">
          {STYLES.map((s) => (
            <Switch
              key={s.key}
              label={s.label}
              hint={s.hint}
              checked={prefs.style[s.key]}
              onChange={(e) => set("style", { [s.key]: e.target.checked })}
            />
          ))}
        </div>
      </Section>

      <div className="flex flex-col gap-1 border-t border-line pt-4">
        <Checkbox
          label="Remember for next time"
          hint="Saved as your defaults when you start recording."
          checked={setup.remember}
          onChange={(e) => setup.setRemember(e.target.checked)}
        />
        {setup.saveError ? (
          <p role="alert" className="text-[13px] text-danger">
            {setup.saveError}
          </p>
        ) : null}
      </div>
    </div>
  );
}

function VoicePicker({
  voices,
  value,
  onChange,
}: {
  voices: RecordingSetupState["voices"];
  value: string;
  onChange: (voiceId: string) => void;
}) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);

  useEffect(() => () => audioRef.current?.pause(), []);

  if (voices.isError) {
    return (
      <div role="alert" className="flex items-center gap-3 text-sm">
        <span className="text-danger">Could not load the voice list.</span>
        <Button variant="secondary" onClick={voices.retry}>
          Try again
        </Button>
      </div>
    );
  }
  if (!voices.data) return <Skeleton className="h-32 w-full" />;

  function toggleSample(voice: VoiceOption) {
    const audio = audioRef.current;
    if (!audio) return;
    if (playing === voice.id) {
      audio.pause();
      setPlaying(null);
      return;
    }
    audio.src = voice.sample_url;
    setPlaying(voice.id);
    audio.play().catch(() => setPlaying(null));
  }

  return (
    <>
      <RadioGroup
        name="voice-id"
        legend="AI voice"
        value={value}
        onChange={onChange}
        options={voices.data.voices.map((v) => ({
          value: v.id,
          label: v.label,
          hint: v.hint,
          action: (
            <Button
              variant="ghost"
              size="icon"
              aria-label={playing === v.id ? `Stop ${v.label} sample` : `Play ${v.label} sample`}
              aria-pressed={playing === v.id}
              onClick={() => toggleSample(v)}
            >
              {playing === v.id ? (
                <Pause size={16} weight="fill" aria-hidden />
              ) : (
                <Play size={16} weight="fill" aria-hidden />
              )}
            </Button>
          ),
        }))}
      />
      <audio ref={audioRef} onEnded={() => setPlaying(null)} preload="none" className="hidden" />
    </>
  );
}
