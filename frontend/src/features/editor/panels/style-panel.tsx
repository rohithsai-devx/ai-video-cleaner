"use client";

import { ChatCircleDots, Crosshair, Eye, Plus, Trash } from "@phosphor-icons/react";
import { useEffect, useRef, useState } from "react";
import type { Blur, EditDocView, PlaybackPlan, TitleCard, Zoom } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdButton, EdSwitch, IconButton, SectionLabel } from "../chrome";
import { useEditor } from "../state/editor-store";
import { formatTime } from "../state/plan-math";
import { useApplyOps, useEditorDoc } from "../state/use-draft";
import {
  BLUR_STRENGTH,
  blurAtPlayhead,
  blurOutRange,
  blurOutStart,
  cropInsets,
  EASE_RANGE,
  hasDetectedClick,
  MIN_CROP_SIDE,
  PADDING_RANGE,
  RADIUS_RANGE,
  setCropInset,
  setRectField,
  TITLE_DUR,
  ZOOM_SCALE,
  zoomAtPlayhead,
  type RectField,
  type Side,
} from "./panel-logic";
import { Card, CommitNumber, CommitSlider, PanelNote } from "./panel-ui";

const SWATCHES = ["#1b1e24", "#0b0c0f", "#f4f5f7", "#2b3550", "#4a2f6b", "#2f5a55"];

/**
 * Style panel (D3): auto-zoom, blur/redact boxes, crop, cursor, background and padding, intro/outro
 * title cards.
 */
export function StylePanel() {
  const { data } = useEditorDoc();
  if (!data) return null;
  const { doc, plan, media, readOnly } = data;
  const duration = media?.source.duration ?? Math.max(0, ...doc.clips.map((c) => c.src[1]));
  return (
    <div>
      <ZoomSection doc={doc} plan={plan} duration={duration} readOnly={readOnly} />
      <BlurSection doc={doc} plan={plan} readOnly={readOnly} />
      <CropSection doc={doc} readOnly={readOnly} />
      <CursorSection doc={doc} plan={plan} readOnly={readOnly} />
      <BackgroundSection doc={doc} readOnly={readOnly} />
      <SectionLabel>Title cards</SectionLabel>
      <TitleRow at="start" doc={doc} readOnly={readOnly} />
      <TitleRow at="end" doc={doc} readOnly={readOnly} />
    </div>
  );
}

function ZoomSection({
  doc,
  plan,
  duration,
  readOnly,
}: {
  doc: EditDocView;
  plan: PlaybackPlan;
  duration: number;
  readOnly: boolean;
}) {
  const { apply, pending } = useApplyOps();
  const { playhead, notify, select, selection, flashed } = useEditor();
  const zooms = [...doc.effects.zooms].sort((a, b) => a.src[0] - b.src[0]);

  const addAtPlayhead = () => {
    const r = zoomAtPlayhead(
      plan,
      doc.effects.zooms,
      duration,
      playhead.get().t,
      plan.effects.model.zoom.ease_s,
    );
    if (r.ok) void apply([r.op]);
    else notify(r.reason, "info");
  };

  return (
    <>
      <SectionLabel>Auto-zoom</SectionLabel>
      {zooms.length === 0 ? <PanelNote className="mb-2">No zooms in this edit.</PanelNote> : null}
      {zooms.map((z) => {
        const out = plan.effects.zooms.find((p) => p.id === z.id) ?? null;
        const selected = selection?.kind === "zoom" && selection.id === z.id;
        return (
          <Card
            key={z.id}
            className={cx(
              "transition-colors duration-700",
              selected && "border-ed-accent",
              flashed.has(z.id) && "bg-ed-accent/20",
            )}
          >
            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                aria-label={`Select zoom ${zoomLabel(out)}`}
                onClick={() => {
                  select({ kind: "zoom", id: z.id });
                  if (out) playhead.seek(out.out_start);
                }}
                className="flex min-w-0 items-center gap-1.5 rounded font-mono text-[11.5px] text-ed-muted hover:text-ed-text"
              >
                {zoomLabel(out)}
                {out && hasDetectedClick(plan, out.out_start, out.out_end) ? (
                  <span className="rounded bg-ed-hover px-1.5 py-px font-sans text-[10.5px] text-ed-dim">
                    detected
                  </span>
                ) : null}
              </button>
              {readOnly ? null : (
                <IconButton
                  label="Delete zoom"
                  className="size-6 hover:text-ed-danger"
                  disabled={pending}
                  onClick={() => apply([{ op: "zoom.delete", id: z.id }])}
                >
                  <Trash size={13} aria-hidden="true" />
                </IconButton>
              )}
            </div>
            <CommitSlider
              label="Scale"
              value={z.scale}
              min={ZOOM_SCALE.min}
              max={ZOOM_SCALE.max}
              step={0.1}
              format={(v) => `${v.toFixed(1)}×`}
              disabled={readOnly || pending}
              onCommit={(scale) => apply([upsertZoom(z, { scale })])}
            />
            <CommitSlider
              label="Ease"
              hint="Ramp in and out"
              value={z.ease_s}
              min={EASE_RANGE.min}
              max={EASE_RANGE.max}
              step={0.05}
              format={(v) => `${v.toFixed(2)} s`}
              disabled={readOnly || pending}
              onCommit={(ease_s) => apply([upsertZoom(z, { ease_s })])}
            />
          </Card>
        );
      })}
      {readOnly ? null : (
        <EdButton disabled={pending} onClick={addAtPlayhead}>
          <Plus size={12} aria-hidden="true" /> Add zoom at playhead
        </EdButton>
      )}
    </>
  );
}

function zoomLabel(out: PlaybackPlan["effects"]["zooms"][number] | null): string {
  return out
    ? `${formatTime(out.out_start, true)}–${formatTime(out.out_end, true)}`
    : "Not in the edit";
}

/** A zoom.upsert carrying the zoom's current fields with `patch` applied. */
function upsertZoom(z: Zoom, patch: { scale?: number; ease_s?: number }) {
  return {
    op: "zoom.upsert" as const,
    id: z.id,
    src: z.src,
    x: z.x,
    y: z.y,
    scale: patch.scale ?? z.scale,
    ease_s: patch.ease_s ?? z.ease_s,
  };
}

const RECT_FIELDS: { field: RectField; label: string }[] = [
  { field: "x", label: "X" },
  { field: "y", label: "Y" },
  { field: "w", label: "W" },
  { field: "h", label: "H" },
];

const pct = (v: number) => Math.round(v * 1000) / 10;

function BlurSection({
  doc,
  plan,
  readOnly,
}: {
  doc: EditDocView;
  plan: PlaybackPlan;
  readOnly: boolean;
}) {
  const { apply, pending } = useApplyOps();
  const { playhead, notify, select } = useEditor();
  const blurs = [...doc.effects.blurs].sort((a, b) => a.src[0] - b.src[0]);

  const addAtPlayhead = async () => {
    const r = blurAtPlayhead(plan, playhead.get().t, "tmp_blur");
    if (!r.ok) {
      notify(r.reason, "info");
      return;
    }
    const res = await apply([r.op]);
    const id = res.ok ? res.created.find((c) => c.temp_id === r.op.temp_id)?.id : undefined;
    if (id) select({ kind: "blur", id });
  };

  return (
    <>
      <SectionLabel>Blur & redact</SectionLabel>
      {blurs.length === 0 ? (
        <PanelNote className="mb-2">
          No blurs. Add one to hide an email, a key or a name on screen.
        </PanelNote>
      ) : null}
      {blurs.map((b, i) => (
        <BlurCard
          key={b.id}
          blur={b}
          n={i + 1}
          plan={plan}
          readOnly={readOnly}
          pending={pending}
          onUpsert={(patch) =>
            apply([
              {
                op: "blur.upsert",
                id: b.id,
                src: b.src,
                rect: patch.rect ?? b.rect,
                strength: patch.strength ?? b.strength,
              },
            ])
          }
          onDelete={() => apply([{ op: "blur.delete", id: b.id }])}
        />
      ))}
      {readOnly ? null : (
        <EdButton disabled={pending} onClick={() => void addAtPlayhead()}>
          <Plus size={12} aria-hidden="true" /> Add blur at playhead
        </EdButton>
      )}
    </>
  );
}

function BlurCard({
  blur,
  n,
  plan,
  readOnly,
  pending,
  onUpsert,
  onDelete,
}: {
  blur: Blur;
  n: number;
  plan: PlaybackPlan;
  readOnly: boolean;
  pending: boolean;
  onUpsert: (patch: { rect?: Blur["rect"]; strength?: number }) => void;
  onDelete: () => void;
}) {
  const { playhead, notify, select, selection, flashed, askAbout } = useEditor();
  const range = blurOutRange(plan, blur.id);
  const name = `Blur ${n}`;
  const selected = selection?.kind === "blur" && selection.id === blur.id;
  const disabled = readOnly || pending;

  const show = () => {
    select({ kind: "blur", id: blur.id });
    const at = blurOutStart(plan, blur);
    if (at != null) playhead.seek(at);
    else notify("This blur is not in any clip, so it never shows.", "info");
  };

  return (
    <Card
      className={cx(
        "transition-colors duration-700",
        selected && "border-ed-accent",
        flashed.has(blur.id) && "bg-ed-accent/20",
      )}
    >
      <div data-blur-id={blur.id} className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate font-mono text-[11.5px] text-ed-muted">
          {name} · {range ? `${formatTime(range[0])}–${formatTime(range[1])}` : "Not in the edit"}
        </span>
        <span className="flex shrink-0 items-center">
          <IconButton label={`Show ${name.toLowerCase()}`} className="size-6" onClick={show}>
            <Eye size={13} aria-hidden="true" />
          </IconButton>
          <IconButton
            label={`Ask about ${name.toLowerCase()}`}
            className="size-6"
            onClick={() => askAbout({ kind: "blur", id: blur.id })}
          >
            <ChatCircleDots size={13} aria-hidden="true" />
          </IconButton>
          {readOnly ? null : (
            <IconButton
              label={`Delete ${name.toLowerCase()}`}
              className="size-6 hover:text-ed-danger"
              disabled={pending}
              onClick={onDelete}
            >
              <Trash size={13} aria-hidden="true" />
            </IconButton>
          )}
        </span>
      </div>
      <CommitSlider
        label="Strength"
        ariaLabel={`${name} strength`}
        value={blur.strength}
        min={BLUR_STRENGTH.min}
        max={BLUR_STRENGTH.max}
        step={0.05}
        format={(v) => `${Math.round(v * 100)}%`}
        disabled={disabled}
        onCommit={(strength) => onUpsert({ strength })}
      />
      <div className="grid grid-cols-2 gap-1.5 pt-1">
        {RECT_FIELDS.map(({ field, label }) => (
          <CommitNumber
            key={field}
            label={label}
            ariaLabel={`${name} ${label}`}
            value={pct(blur.rect[field])}
            min={0}
            max={100}
            step={1}
            suffix="%"
            disabled={disabled}
            onCommit={(v) => {
              const rect = setRectField(blur.rect, field, v / 100);
              if (RECT_FIELDS.some((f) => rect[f.field] !== blur.rect[f.field])) onUpsert({ rect });
            }}
          />
        ))}
      </div>
    </Card>
  );
}

const SIDES: { side: Side; label: string }[] = [
  { side: "top", label: "Top" },
  { side: "right", label: "Right" },
  { side: "bottom", label: "Bottom" },
  { side: "left", label: "Left" },
];

/** Crop: one crop.set per committed inset; the visible part keeps at least a fifth of each side. */
function CropSection({ doc, readOnly }: { doc: EditDocView; readOnly: boolean }) {
  const { apply, pending } = useApplyOps();
  const crop = doc.effects.crop;
  const insets = cropInsets(crop);
  const disabled = readOnly || pending;
  const maxInset = Math.round((1 - MIN_CROP_SIDE) * 100);
  return (
    <>
      <SectionLabel>Crop</SectionLabel>
      <EdSwitch
        label="Crop"
        hint="Trims the frame's edges; the video takes the cropped shape"
        checked={crop !== null}
        disabled={disabled}
        onChange={(on) => apply([{ op: "crop.set", rect: on ? { x: 0, y: 0, w: 1, h: 1 } : null }])}
      />
      {SIDES.map(({ side, label }) => (
        <CommitSlider
          key={side}
          label={label}
          ariaLabel={`Crop ${side}`}
          value={pct(insets[side])}
          min={0}
          max={maxInset}
          step={1}
          format={(v) => `${v}%`}
          disabled={disabled || crop === null}
          onCommit={(v) => {
            const rect = setCropInset(crop, side, v / 100);
            if (pct(cropInsets(rect)[side]) !== pct(insets[side]))
              void apply([{ op: "crop.set", rect }]);
          }}
        />
      ))}
    </>
  );
}

function CursorSection({
  doc,
  plan,
  readOnly,
}: {
  doc: EditDocView;
  plan: PlaybackPlan;
  readOnly: boolean;
}) {
  const { apply, pending } = useApplyOps();
  const detected = plan.effects.clicks.filter((c) => c.source === "vision").length;
  return (
    <>
      <SectionLabel>Cursor</SectionLabel>
      <EdSwitch
        label="Highlight clicks"
        hint={
          detected ? (
            <span className="flex items-center gap-1">
              <Crosshair size={11} aria-hidden="true" />
              {detected} {detected === 1 ? "click" : "clicks"} detected from the video
            </span>
          ) : undefined
        }
        checked={doc.effects.cursor.highlight}
        disabled={readOnly || pending}
        onChange={(highlight) => apply([{ op: "style.set", cursor: { highlight } }])}
      />
      <EdSwitch
        label="Smooth cursor"
        hint="Needs click capture"
        checked={false}
        disabled
        onChange={() => {}}
      />
    </>
  );
}

function BackgroundSection({ doc, readOnly }: { doc: EditDocView; readOnly: boolean }) {
  const { apply, pending } = useApplyOps();
  const bg = doc.effects.background;
  const disabled = readOnly || pending;
  const off = disabled || !bg.enabled;
  const set = (patch: { enabled?: boolean; fill?: string; padding?: number; radius?: number }) =>
    apply([{ op: "style.set", background: patch }]);

  return (
    <>
      <SectionLabel>Background & padding</SectionLabel>
      <EdSwitch
        label="Background"
        hint="Frames the recording on a fill"
        checked={bg.enabled}
        disabled={disabled}
        onChange={(enabled) => set({ enabled })}
      />
      <div
        role="radiogroup"
        aria-label="Background fill"
        className={cx("flex items-center gap-1.5 py-1.5", off && "opacity-50")}
      >
        {SWATCHES.map((c) => (
          <button
            key={c}
            type="button"
            role="radio"
            aria-checked={bg.fill.toLowerCase() === c}
            aria-label={`Fill ${c}`}
            disabled={off}
            onClick={() => bg.fill.toLowerCase() !== c && set({ fill: c })}
            className={cx(
              "size-6 rounded-md border disabled:cursor-not-allowed",
              bg.fill.toLowerCase() === c
                ? "border-ed-accent ring-1 ring-ed-accent"
                : "border-ed-line2",
            )}
            style={{ background: c }}
          />
        ))}
        <ColorInput value={bg.fill} disabled={off} onCommit={(fill) => set({ fill })} />
      </div>
      <CommitSlider
        label="Padding"
        value={bg.padding}
        min={PADDING_RANGE.min}
        max={PADDING_RANGE.max}
        step={0.01}
        format={(v) => `${Math.round(v * 100)}%`}
        disabled={off}
        onCommit={(padding) => set({ padding })}
      />
      <CommitSlider
        label="Corner radius"
        value={bg.radius}
        min={RADIUS_RANGE.min}
        max={RADIUS_RANGE.max}
        step={1}
        format={(v) => `${v}px`}
        disabled={off}
        onCommit={(radius) => set({ radius })}
      />
    </>
  );
}

/** Custom fill: React's onChange fires while picking, so commit on the native change event. */
function ColorInput({
  value,
  disabled,
  onCommit,
}: {
  value: string;
  disabled: boolean;
  onCommit: (v: string) => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const [live, setLive] = useState<string | null>(null);
  const latest = useRef({ value, onCommit });
  useEffect(() => {
    latest.current = { value, onCommit };
  });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onChange = () => {
      setLive(null);
      if (el.value.toLowerCase() !== latest.current.value.toLowerCase())
        latest.current.onCommit(el.value);
    };
    el.addEventListener("change", onChange);
    return () => el.removeEventListener("change", onChange);
  }, []);
  return (
    <input
      ref={ref}
      type="color"
      aria-label="Custom fill color"
      value={live ?? value}
      disabled={disabled}
      onInput={(e) => setLive(e.currentTarget.value)}
      onChange={() => {}}
      className="h-6 w-8 cursor-pointer rounded-md border border-ed-line2 bg-transparent p-0 disabled:cursor-not-allowed"
    />
  );
}

function TitleRow({
  at,
  doc,
  readOnly,
}: {
  at: "start" | "end";
  doc: EditDocView;
  readOnly: boolean;
}) {
  const { apply, pending } = useApplyOps();
  const { askAbout } = useEditor();
  const card: TitleCard | null = doc.effects.title_cards.find((t) => t.at === at) ?? null;
  const name = at === "start" ? "Intro" : "Outro";
  const initial = card?.text ?? "";
  const [text, setText] = useState(initial);
  const [base, setBase] = useState(initial);
  if (base !== initial) {
    setBase(initial);
    setText(initial);
  }
  const disabled = readOnly || pending;

  const commitText = () => {
    const next = text.trim();
    if (!next) {
      setText(initial);
      return;
    }
    if (next === card?.text) return;
    void apply([{ op: "title.upsert", id: card?.id ?? null, at, text: next, dur: card?.dur ?? 2 }]);
  };

  return (
    <Card>
      <div className="mb-1.5 flex items-center justify-between">
        <span>{name}</span>
        {card ? (
          <span className="flex items-center">
            <IconButton
              label={`Ask about ${name.toLowerCase()} card`}
              className="size-6"
              onClick={() => askAbout({ kind: "title", id: card.id })}
            >
              <ChatCircleDots size={13} aria-hidden="true" />
            </IconButton>
            {readOnly ? null : (
              <IconButton
                label={`Remove ${name.toLowerCase()} card`}
                className="size-6 hover:text-ed-danger"
                disabled={pending}
                onClick={() => apply([{ op: "title.delete", id: card.id }])}
              >
                <Trash size={13} aria-hidden="true" />
              </IconButton>
            )}
          </span>
        ) : null}
      </div>
      <input
        type="text"
        aria-label={`${name} title`}
        placeholder={card ? "" : `Add an ${name.toLowerCase()} title…`}
        value={text}
        readOnly={readOnly}
        disabled={pending && !readOnly}
        maxLength={500}
        onChange={(e) => setText(e.target.value)}
        onBlur={commitText}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") setText(initial);
        }}
        className="mb-1.5 h-8 w-full rounded-md border border-ed-line2 bg-ed-panel px-2 text-[12.5px] text-ed-text outline-none placeholder:text-ed-dim focus-visible:border-ed-accent"
      />
      {card ? (
        <CommitNumber
          label="Duration"
          ariaLabel={`${name} duration`}
          value={card.dur}
          min={TITLE_DUR.min}
          max={TITLE_DUR.max}
          step={0.5}
          suffix="s"
          disabled={disabled}
          onCommit={(dur) => apply([{ op: "title.upsert", id: card.id, at, text: card.text, dur }])}
        />
      ) : null}
    </Card>
  );
}
