"use client";

import { MonitorPlay, Plus, Waveform } from "@phosphor-icons/react";
import type { Clip, MediaView } from "@/api/types";
import { EdButton, SectionLabel } from "../chrome";
import { formatTime } from "../state/plan-math";
import { useApplyOps, useEditorDoc } from "../state/use-draft";
import { ClipName } from "./clip-name";
import { addBackIndex, FREEZE_RANGE, sourceGaps, SPEEDS } from "./panel-logic";
import { Card, CommitNumber, PanelNote } from "./panel-ui";

/** Media panel (D3): the source recording, the voiceover, what was cut, and the kept clips. */
export function MediaPanel() {
  const { data } = useEditorDoc();
  const { apply, pending } = useApplyOps();
  if (!data) return null;
  const { doc, media, readOnly } = data;
  const gaps = media ? sourceGaps(doc.clips, media.source.duration) : [];

  return (
    <div>
      <SectionLabel>Source</SectionLabel>
      {media ? <SourceCard media={media} /> : <PanelNote>Recording details are loading.</PanelNote>}
      {media ? <VoiceCard media={media} /> : null}

      <SectionLabel>Cut from the recording</SectionLabel>
      {gaps.length === 0 ? (
        <PanelNote>Nothing is cut: every part of the recording is in the edit.</PanelNote>
      ) : (
        <ul className="m-0 list-none p-0">
          {gaps.map((gap) => (
            <li
              key={`${gap[0]}-${gap[1]}`}
              className="mb-1.5 flex items-center justify-between rounded-lg border border-ed-line px-2.5 py-1.5"
            >
              <span className="font-mono text-[11.5px] text-ed-muted">
                {formatTime(gap[0], true)}–{formatTime(gap[1], true)}
                <span className="ml-1.5 text-ed-dim">{(gap[1] - gap[0]).toFixed(1)}s</span>
              </span>
              {readOnly ? null : (
                <EdButton
                  className="h-7 px-2"
                  aria-label={`Add back ${formatTime(gap[0], true)} to ${formatTime(gap[1], true)}`}
                  disabled={pending}
                  onClick={() =>
                    apply([{ op: "clip.add", src: gap, index: addBackIndex(doc.clips, gap) }])
                  }
                >
                  <Plus size={12} aria-hidden="true" /> Add back
                </EdButton>
              )}
            </li>
          ))}
        </ul>
      )}

      <SectionLabel>Kept clips</SectionLabel>
      {doc.clips.map((clip, i) => (
        <ClipRow
          key={clip.id}
          clip={clip}
          n={i + 1}
          readOnly={readOnly}
          disabled={readOnly || pending}
          onChange={(speed, freeze_s) =>
            apply([{ op: "clip.speed", clip_id: clip.id, speed, freeze_s }])
          }
        />
      ))}

      <PanelNote className="mt-4">
        Versions store only the edit (cuts, script, voice, captions, style). Export renders from the
        original recording.
      </PanelNote>
    </div>
  );
}

function SourceCard({ media }: { media: MediaView }) {
  const { duration, w, h, poster_url } = media.source;
  return (
    <Card className="flex items-center gap-2.5">
      {poster_url ? (
        // eslint-disable-next-line @next/next/no-img-element -- signed media URL, not a static asset
        <img src={poster_url} alt="" className="h-10 w-16 shrink-0 rounded-md object-cover" />
      ) : (
        <div className="flex h-10 w-16 shrink-0 items-center justify-center rounded-md bg-ed-video text-ed-muted">
          <MonitorPlay size={18} aria-hidden="true" />
        </div>
      )}
      <div>
        <div>Screen recording</div>
        <div className="text-[11.5px] text-ed-muted">
          {formatTime(duration)} · {w}×{h}
        </div>
      </div>
    </Card>
  );
}

function VoiceCard({ media }: { media: MediaView }) {
  const { lines_ready, lines_pending, lines_failed } = media.voice;
  const parts = [`${lines_ready} ready`];
  if (lines_pending) parts.push(`${lines_pending} generating`);
  if (lines_failed) parts.push(`${lines_failed} failed`);
  return (
    <Card className="flex items-center gap-2.5">
      <div className="flex h-10 w-16 shrink-0 items-center justify-center rounded-md bg-ed-voice text-ed-voice-hi">
        <Waveform size={18} aria-hidden="true" />
      </div>
      <div>
        <div>Voiceover</div>
        <div className="text-[11.5px] text-ed-muted">Lines: {parts.join(" · ")}</div>
      </div>
    </Card>
  );
}

function ClipRow({
  clip,
  n,
  readOnly,
  disabled,
  onChange,
}: {
  clip: Clip;
  n: number;
  readOnly: boolean;
  disabled: boolean;
  onChange: (speed: number, freeze_s: number) => void;
}) {
  const speeds: number[] = SPEEDS.includes(clip.speed as (typeof SPEEDS)[number])
    ? [...SPEEDS]
    : [...SPEEDS, clip.speed].sort((a, b) => a - b);
  return (
    <Card>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <ClipName clip={clip} n={n} readOnly={readOnly} />
        <span className="shrink-0 font-mono text-[11px] text-ed-muted">
          {formatTime(clip.src[0], true)}–{formatTime(clip.src[1], true)}
        </span>
      </div>
      <div className="flex items-center gap-3">
        <label className="flex items-center gap-1.5 text-[12px]">
          <span className="text-ed-muted">Speed</span>
          <select
            aria-label={`Speed for clip ${n}`}
            value={clip.speed}
            disabled={disabled}
            onChange={(e) => onChange(Number(e.target.value), clip.freeze_s)}
            className="h-7 rounded-md border border-ed-line2 bg-ed-panel px-1 text-[12px] text-ed-text outline-none focus-visible:border-ed-accent disabled:opacity-50"
          >
            {speeds.map((s) => (
              <option key={s} value={s}>
                {s}×
              </option>
            ))}
          </select>
        </label>
        <CommitNumber
          label="Freeze"
          ariaLabel={`Freeze for clip ${n}`}
          value={clip.freeze_s}
          min={FREEZE_RANGE.min}
          max={FREEZE_RANGE.max}
          step={0.5}
          suffix="s"
          disabled={disabled}
          onCommit={(freeze) => onChange(clip.speed, freeze)}
        />
      </div>
    </Card>
  );
}
