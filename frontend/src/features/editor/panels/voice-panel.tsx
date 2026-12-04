"use client";

import { CircleNotch, Play, Stop } from "@phosphor-icons/react";
import { useEffect, useRef, useState } from "react";
import { $api } from "@/api/client";
import type { EditDocView, PlaybackPlan, VoiceOption, VoiceSettings } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdSwitch, IconButton, SectionLabel } from "../chrome";
import { useApplyOps, useEditorDoc } from "../state/use-draft";
import { GAIN_DB } from "./panel-logic";
import { CommitSlider, PanelNote } from "./panel-ui";

type Mode = EditDocView["voice"]["mode"];
type VoiceId = VoiceSettings["voice_id"];

const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "ai", label: "AI voice", hint: "The script is spoken over the picture." },
  { value: "original", label: "Original audio", hint: "Keeps the recording's own sound." },
  { value: "none", label: "No voiceover", hint: "Silent; the script shows as captions." },
];

/** Voice panel (design §7): voiceover mode and the AI voice. */
export function VoicePanel() {
  const { data } = useEditorDoc();
  const { apply, pending } = useApplyOps();
  const voices = $api.useQuery("get", "/voices");
  const sample = useSample();
  if (!data) return null;
  const { doc, plan, media, readOnly } = data;
  const mode = doc.voice.mode;
  const disabled = readOnly || pending;

  return (
    <div>
      <SectionLabel>Voiceover</SectionLabel>
      <div role="radiogroup" aria-label="Voiceover" className="flex flex-col gap-1.5">
        {MODES.map((m) => (
          <button
            key={m.value}
            type="button"
            role="radio"
            aria-checked={mode === m.value}
            disabled={disabled}
            onClick={() =>
              mode !== m.value &&
              apply([
                m.value === "ai"
                  ? { op: "voice.set", mode: "ai", voice_id: doc.voice.voice_id }
                  : { op: "voice.set", mode: m.value },
              ])
            }
            className={cx(
              "rounded-[10px] border px-2.5 py-2 text-left transition-colors disabled:cursor-not-allowed",
              mode === m.value
                ? "border-ed-accent bg-ed-accent/10"
                : "border-ed-line hover:bg-ed-hover",
              disabled && mode !== m.value && "opacity-50",
            )}
          >
            <div>{m.label}</div>
            <div className="text-[11.5px] text-ed-muted">{m.hint}</div>
          </button>
        ))}
      </div>

      <SectionLabel>Voices</SectionLabel>
      {voices.isPending ? (
        <PanelNote>Loading voices…</PanelNote>
      ) : voices.isError || !voices.data ? (
        <PanelNote>Voices could not be loaded.</PanelNote>
      ) : (
        <div role="radiogroup" aria-label="AI voice" className="flex flex-col gap-1.5">
          {voices.data.voices.map((v) => (
            <VoiceRow
              key={v.id}
              voice={v}
              selected={mode === "ai" && doc.voice.voice_id === v.id}
              disabled={disabled}
              playing={sample.playing === v.id}
              // The catalog lists exactly the contract's voice ids (backend tests/voice/test_api.py).
              onSelect={() => apply([{ op: "voice.set", mode: "ai", voice_id: v.id as VoiceId }])}
              onSample={() => sample.toggle(v)}
            />
          ))}
        </div>
      )}
      {mode !== "ai" ? (
        <PanelNote className="mt-2">Picking a voice switches the voiceover to AI voice.</PanelNote>
      ) : null}

      {mode === "ai" && media ? (
        <>
          <SectionLabel>Line audio</SectionLabel>
          <LineProgress {...media.voice} />
        </>
      ) : null}

      <AudioSection doc={doc} plan={plan} disabled={disabled} />
    </div>
  );
}

/** "+3 dB", "0 dB", "−5 dB". */
function formatDb(v: number): string {
  const r = Math.round(v * 10) / 10;
  if (r === 0) return "0 dB";
  return `${r > 0 ? "+" : "−"}${Math.abs(r)} dB`;
}

/** Levels of the recording's sound and the narration, and loudness normalization (audio.set). */
function AudioSection({
  doc,
  plan,
  disabled,
}: {
  doc: EditDocView;
  plan: PlaybackPlan;
  disabled: boolean;
}) {
  const { apply } = useApplyOps();
  const { audio } = doc;
  const target = plan.effects.model.loudness.target_lufs;
  return (
    <>
      <SectionLabel>Audio</SectionLabel>
      <CommitSlider
        label="Recording volume"
        hint="The recording's own sound."
        value={audio.source_gain_db}
        min={GAIN_DB.min}
        max={GAIN_DB.max}
        step={1}
        format={formatDb}
        disabled={disabled}
        onCommit={(source_gain_db) => apply([{ op: "audio.set", source_gain_db }])}
      />
      <CommitSlider
        label="Narration volume"
        hint={
          doc.voice.mode === "ai"
            ? "The AI voiceover."
            : "Only used with AI voice; this edit has no AI narration right now."
        }
        value={audio.narration_gain_db}
        min={GAIN_DB.min}
        max={GAIN_DB.max}
        step={1}
        format={formatDb}
        disabled={disabled}
        onCommit={(narration_gain_db) => apply([{ op: "audio.set", narration_gain_db }])}
      />
      <EdSwitch
        label="Normalize loudness"
        hint={`Brings the mix to ${formatLufs(target)} `}
        checked={audio.normalize}
        disabled={disabled}
        onChange={(normalize) => apply([{ op: "audio.set", normalize }])}
      />
    </>
  );
}

function formatLufs(v: number): string {
  return `${v < 0 ? "−" : ""}${Math.abs(v)} LUFS`;
}

function VoiceRow({
  voice,
  selected,
  disabled,
  playing,
  onSelect,
  onSample,
}: {
  voice: VoiceOption;
  selected: boolean;
  disabled: boolean;
  playing: boolean;
  onSelect: () => void;
  onSample: () => void;
}) {
  return (
    <div
      className={cx(
        "flex items-center gap-2 rounded-[10px] border pr-1.5 transition-colors",
        selected ? "border-ed-accent bg-ed-accent/10" : "border-ed-line hover:bg-ed-hover",
      )}
    >
      <button
        type="button"
        role="radio"
        aria-checked={selected}
        disabled={disabled}
        onClick={() => !selected && onSelect()}
        className="flex min-w-0 flex-1 items-center gap-2.5 py-2 pl-2.5 text-left disabled:cursor-not-allowed"
      >
        <span
          aria-hidden="true"
          className="flex size-[30px] shrink-0 items-center justify-center rounded-full bg-ed-voice font-semibold text-ed-voice-hi"
        >
          {voice.label.slice(0, 1)}
        </span>
        <span className="min-w-0">
          <span className="block truncate">{voice.label}</span>
          <span className="block truncate text-[11.5px] text-ed-muted">{voice.hint}</span>
        </span>
      </button>
      <IconButton
        label={playing ? `Stop ${voice.label} sample` : `Play ${voice.label} sample`}
        onClick={onSample}
      >
        {playing ? <Stop size={15} weight="fill" /> : <Play size={15} weight="fill" />}
      </IconButton>
    </div>
  );
}

function LineProgress({
  lines_ready,
  lines_pending,
  lines_failed,
}: {
  lines_ready: number;
  lines_pending: number;
  lines_failed: number;
}) {
  const total = lines_ready + lines_pending + lines_failed;
  if (total === 0) return <PanelNote>No lines to voice yet.</PanelNote>;
  return (
    <div>
      <div
        role="progressbar"
        aria-label="Line audio ready"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={lines_ready}
        className="flex h-1.5 overflow-hidden rounded-full bg-ed-page"
      >
        <div className="bg-ed-ok" style={{ width: `${(lines_ready / total) * 100}%` }} />
        <div className="bg-ed-danger" style={{ width: `${(lines_failed / total) * 100}%` }} />
      </div>
      <p className="m-0 mt-1.5 flex items-center gap-1.5 text-[11.5px] text-ed-muted">
        {lines_pending ? (
          <CircleNotch size={11} className="animate-spin" aria-hidden="true" />
        ) : null}
        {lines_ready} of {total} lines ready
        {lines_pending ? ` · ${lines_pending} generating` : ""}
        {lines_failed ? ` · ${lines_failed} failed` : ""}
      </p>
    </div>
  );
}

/** One sample plays at a time; stops on unmount. */
function useSample() {
  const audio = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);

  useEffect(
    () => () => {
      audio.current?.pause();
      audio.current = null;
    },
    [],
  );

  const stop = () => {
    audio.current?.pause();
    audio.current = null;
    setPlaying(null);
  };

  const toggle = (v: VoiceOption) => {
    const was = playing;
    stop();
    if (was === v.id) return;
    const el = new Audio(v.sample_url);
    audio.current = el;
    el.onended = () => {
      if (audio.current === el) stop();
    };
    setPlaying(v.id);
    el.play().catch(() => {
      if (audio.current === el) stop();
    });
  };

  return { playing, toggle };
}
