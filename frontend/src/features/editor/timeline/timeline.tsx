"use client";

import {
  ChatCircleDots,
  ClosedCaptioning,
  MagnifyingGlassMinus,
  MagnifyingGlassPlus,
  Scissors,
  Sparkle,
  Trash,
  VideoCamera,
  Waveform,
  X,
} from "@phosphor-icons/react";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import type { Clip, Op } from "@/api/types";
import { cx } from "@/ui/cx";
import { IconButton } from "../chrome";
import { useEditor, usePlayhead, type Selection } from "../state/editor-store";
import { useApplyOps, useEditorDoc, type EditorDoc } from "../state/use-draft";
import {
  SCALE_STEPS,
  deleteOp,
  effectBlocks,
  fitPps,
  moveOp,
  pxToTime,
  rangeMention,
  splitTarget,
  ticks,
  trimBounds,
  trimOp,
  trimmedSpan,
  videoBlocks,
  voiceBlocks,
  type Edge,
} from "./layout";

/** Horizontal padding inside the scrolling tracks, so blocks at 0 and at the end stay grabbable. */
const PAD = 10;
const RULER_H = 22;
const TRACK_H = 38;
/** Pointer travel before a press on a clip becomes a drag (px). */
const DRAG_START = 4;

type Drag =
  | { kind: "trim"; clipId: string; edge: Edge; dx: number }
  | { kind: "move"; clipId: string; dx: number }
  | null;

const TRACKS = [
  { id: "video", label: "Video", icon: VideoCamera },
  { id: "voice", label: "Voice", icon: Waveform },
  { id: "captions", label: "Captions", icon: ClosedCaptioning },
  { id: "effects", label: "Effects", icon: Sparkle },
] as const;

/** The timeline band under the preview: toolbar, ruler and the video, voice, caption and effect tracks. */
export function Timeline() {
  const { data } = useEditorDoc();
  return (
    <section
      aria-label="Timeline"
      className="flex h-[220px] shrink-0 select-none flex-col border-t border-ed-line bg-ed-panel"
    >
      {data ? (
        <TimelineBody editorDoc={data} />
      ) : (
        <div className="flex flex-1 items-center justify-center text-xs text-ed-dim" role="status">
          Loading timeline…
        </div>
      )}
    </section>
  );
}

function TimelineBody({ editorDoc }: { editorDoc: EditorDoc }) {
  const { doc, plan, media, readOnly } = editorDoc;
  const { selection, select, playhead, flashed, askAbout } = useEditor();
  const { apply, pending } = useApplyOps();
  const viewport = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [scaleIdx, setScaleIdx] = useState(0);
  const [drag, setDrag] = useState<Drag>(null);
  const [rangeDraft, setRangeDraft] = useState<[number, number] | null>(null);

  useLayoutEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    ro?.observe(el);
    return () => ro?.disconnect();
  }, []);

  // Keep the playhead in view while playing.
  const ppsNow = useRef(0);
  useEffect(() => {
    return playhead.subscribe(() => {
      const vp = viewport.current;
      const { t, playing } = playhead.get();
      if (!playing || !vp || !vp.clientWidth) return;
      const left = PAD + t * ppsNow.current;
      if (left < vp.scrollLeft || left > vp.scrollLeft + vp.clientWidth - 40) {
        vp.scrollLeft = Math.max(0, left - vp.clientWidth * 0.2);
      }
    });
  }, [playhead]);

  const duration = plan.duration;
  const pps = fitPps(Math.max(width - 2 * PAD, 200), duration) * SCALE_STEPS[scaleIdx]!;
  const contentW = duration * pps + 2 * PAD;
  useEffect(() => {
    ppsNow.current = pps;
  }, [pps]);
  const clips = new Map(doc.clips.map((c) => [c.id, c]));
  const vBlocks = videoBlocks(plan, doc);
  const lBlocks = voiceBlocks(plan, doc);
  const eBlocks = effectBlocks(plan);
  const sourceDuration = media?.source.duration ?? null;

  async function run(ops: Op[]) {
    if (readOnly || !ops.length) return;
    await apply(ops);
  }

  const timeAt = (clientX: number) => {
    const left = content.current?.getBoundingClientRect().left ?? 0;
    return pxToTime(clientX - left - PAD, pps, duration);
  };

  /** Follow the pointer until release. `move` gets the travel in px; `up` too. */
  function track(
    e: ReactPointerEvent,
    move: (dx: number, ev: PointerEvent) => void,
    up: (dx: number, ev: PointerEvent) => void,
  ) {
    const x0 = e.clientX;
    const onMove = (ev: PointerEvent) => move(ev.clientX - x0, ev);
    const onUp = (ev: PointerEvent) => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      up(ev.clientX - x0, ev);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }

  function startRange(e: ReactPointerEvent) {
    const a = timeAt(e.clientX);
    setRangeDraft([a, a]);
    track(
      e,
      (_dx, ev) => setRangeDraft([a, timeAt(ev.clientX)]),
      (_dx, ev) => {
        const b = timeAt(ev.clientX);
        setRangeDraft(null);
        if (Math.abs(b - a) * pps >= DRAG_START) {
          select({ kind: "range", out: [Math.min(a, b), Math.max(a, b)] });
        }
      },
    );
  }

  /** Press on the ruler or empty track space: seek there and scrub while held; shift+drag = range. */
  function onBackgroundDown(e: ReactPointerEvent, zone: "ruler" | "video" | "other") {
    if (e.button !== 0) return;
    e.preventDefault();
    if (e.shiftKey && zone !== "other") {
      startRange(e);
      return;
    }
    playhead.seek(timeAt(e.clientX));
    if (zone !== "ruler") select(null);
    track(
      e,
      (_dx, ev) => playhead.seek(timeAt(ev.clientX)),
      () => {},
    );
  }

  function pick(sel: Exclude<Selection, null | { kind: "range" }>, start: number) {
    select(sel);
    playhead.seek(start);
  }

  function onClipDown(e: ReactPointerEvent, index: number, clipId: string, start: number) {
    if (e.button !== 0) return;
    if (e.shiftKey) return; // bubbles to the track: range selection
    e.stopPropagation();
    e.preventDefault();
    pick({ kind: "clip", id: clipId }, start);
    if (readOnly) return;
    let moved = false;
    track(
      e,
      (dx) => {
        if (!moved && Math.abs(dx) < DRAG_START) return;
        moved = true;
        setDrag({ kind: "move", clipId, dx });
      },
      (dx) => {
        setDrag(null);
        if (!moved) return;
        const op = moveOp(plan.units, index, dx, pps);
        if (op) void run([op]);
      },
    );
  }

  function onTrimDown(e: ReactPointerEvent, clip: Clip, edge: Edge) {
    if (e.button !== 0 || readOnly) return;
    e.stopPropagation();
    e.preventDefault();
    const bounds = trimBounds(doc.clips, clip.id, sourceDuration);
    setDrag({ kind: "trim", clipId: clip.id, edge, dx: 0 });
    track(
      e,
      (dx) => setDrag({ kind: "trim", clipId: clip.id, edge, dx }),
      (dx) => {
        setDrag(null);
        const op = trimOp(clip, edge, trimmedSpan(clip, edge, dx, pps, bounds));
        if (op) void run([op]);
      },
    );
  }

  function onKeyDown(e: ReactKeyboardEvent) {
    if (readOnly) return;
    if (e.key !== "Delete" && e.key !== "Backspace") return;
    const op = deleteOp(selection);
    if (!op) return;
    e.preventDefault();
    void run([op]);
    select(null);
  }

  const range: [number, number] | null =
    rangeDraft ?? (selection?.kind === "range" ? selection.out : null);
  const isSel = (kind: string, id: string) =>
    selection !== null && selection.kind === kind && "id" in selection && selection.id === id;
  const x = (t: number) => PAD + t * pps;

  return (
    <>
      <Toolbar
        editorDoc={editorDoc}
        pending={pending}
        canZoomOut={scaleIdx > 0}
        canZoomIn={scaleIdx < SCALE_STEPS.length - 1}
        onZoom={(d) => setScaleIdx((i) => Math.min(Math.max(i + d, 0), SCALE_STEPS.length - 1))}
        run={run}
      />
      <div className="flex min-h-0 flex-1" onKeyDown={onKeyDown}>
        <div
          className="w-[92px] shrink-0 border-r border-ed-line"
          style={{ paddingTop: RULER_H }}
          aria-hidden="true"
        >
          {TRACKS.map(({ id, label, icon: TrackIcon }) => (
            <div
              key={id}
              className="flex items-center gap-1.5 pl-3 text-[11.5px] text-ed-muted"
              style={{ height: TRACK_H }}
            >
              <TrackIcon size={14} />
              {label}
            </div>
          ))}
        </div>
        <div ref={viewport} className="relative min-w-0 flex-1 overflow-x-auto overflow-y-hidden">
          <div ref={content} className="relative" style={{ width: contentW, minHeight: "100%" }}>
            {/* Ruler */}
            <div
              className="relative cursor-pointer font-mono text-[10px] text-ed-dim"
              style={{ height: RULER_H }}
              data-testid="ruler"
              onPointerDown={(e) => onBackgroundDown(e, "ruler")}
            >
              {ticks(duration, pps).map((tk) => (
                <span key={tk.t}>
                  <i
                    className="absolute bottom-0 w-px bg-ed-line2"
                    style={{ left: x(tk.t), height: tk.major ? 7 : 4 }}
                  />
                  {tk.major ? (
                    <span
                      className="absolute top-[4px] -translate-x-1/2"
                      style={{ left: Math.max(x(tk.t), 14) }}
                    >
                      {formatTick(tk.t)}
                    </span>
                  ) : null}
                </span>
              ))}
            </div>

            {/* Video */}
            <TrackRow testId="track-video" onDown={(e) => onBackgroundDown(e, "video")}>
              {vBlocks.map((b) => {
                const clip = clips.get(b.id);
                const selected = isSel("clip", b.id);
                let left = x(b.start);
                let w = (b.end - b.start) * pps;
                let shift = 0;
                let trimNote: string | null = null;
                if (drag?.clipId === b.id && clip) {
                  if (drag.kind === "move") shift = drag.dx;
                  else {
                    const span = trimmedSpan(
                      clip,
                      drag.edge,
                      drag.dx,
                      pps,
                      trimBounds(doc.clips, clip.id, sourceDuration),
                    );
                    const dStart = ((span[0] - clip.src[0]) / clip.speed) * pps;
                    const dEnd = ((span[1] - clip.src[1]) / clip.speed) * pps;
                    left += dStart;
                    w += dEnd - dStart;
                    trimNote = `${(drag.edge === "start" ? span[0] : span[1]).toFixed(1)}s`;
                  }
                }
                const movingW = (b.movingEnd - b.start) * pps;
                return (
                  <div
                    key={b.id}
                    className="absolute bottom-[5px] top-[5px]"
                    style={{
                      left,
                      width: Math.max(w - 2, 3),
                      transform: shift ? `translateX(${shift}px)` : undefined,
                      zIndex: selected || shift ? 3 : 1,
                    }}
                  >
                    <button
                      type="button"
                      data-testid={`clip-${b.id}`}
                      aria-pressed={selected}
                      aria-label={`Clip ${b.label}${b.heldS > 0 ? `, held ${b.heldS.toFixed(1)}s` : ""}`}
                      onPointerDown={(e) => onClipDown(e, b.index, b.id, b.start)}
                      onClick={(e) => {
                        if (e.detail === 0) pick({ kind: "clip", id: b.id }, b.start);
                      }}
                      className={cx(
                        "absolute inset-0 flex overflow-hidden rounded-md border text-left text-[11px] text-ed-text outline-none focus-visible:ring-2 focus-visible:ring-ed-accent",
                        selected
                          ? "border-ed-accent2 bg-ed-video-hi ring-2 ring-ed-accent2"
                          : "border-white/5 bg-ed-video hover:brightness-110",
                        flashed.has(b.id) && "ring-2 ring-ed-ok",
                        shift ? "cursor-grabbing opacity-85" : !readOnly && "cursor-grab",
                      )}
                    >
                      <span
                        className="truncate px-[7px] py-1"
                        style={{ width: Math.max(movingW - 2, 0), flexShrink: 0 }}
                      >
                        {b.label}
                      </span>
                      {b.heldS > 0 ? (
                        <span
                          className="flex min-w-0 flex-1 items-center truncate border-l border-white/10 px-1 text-[10px] text-ed-muted"
                          style={{
                            backgroundImage:
                              "repeating-linear-gradient(135deg, #ffffff14 0 4px, transparent 4px 8px)",
                          }}
                        >
                          held {b.heldS.toFixed(1)}s
                        </span>
                      ) : null}
                    </button>
                    {selected && !readOnly && clip ? (
                      <>
                        <TrimHandle edge="start" onDown={(e) => onTrimDown(e, clip, "start")} />
                        <TrimHandle edge="end" onDown={(e) => onTrimDown(e, clip, "end")} />
                      </>
                    ) : null}
                    {trimNote ? (
                      <span
                        className={cx(
                          "pointer-events-none absolute -top-5 rounded bg-ed-raised px-1 font-mono text-[10px] text-ed-text",
                          drag?.kind === "trim" && drag.edge === "end" ? "right-0" : "left-0",
                        )}
                      >
                        {trimNote}
                      </span>
                    ) : null}
                  </div>
                );
              })}
            </TrackRow>

            {/* Voice */}
            <TrackRow testId="track-voice" onDown={(e) => onBackgroundDown(e, "other")}>
              {lBlocks.map((b) => (
                <Block
                  key={b.id}
                  testId={`line-${b.id}`}
                  left={x(b.start)}
                  width={(b.end - b.start) * pps}
                  label={`Voice line: ${b.text}${b.status === "pending" ? " (voicing)" : b.status === "failed" ? " (voice failed)" : ""}`}
                  selected={isSel("line", b.id)}
                  flashed={flashed.has(b.id)}
                  onPick={() => pick({ kind: "line", id: b.id }, b.start)}
                  className={cx(
                    b.status === "pending" && "border-dashed border-ed-voice-hi bg-ed-voice/40",
                    b.status === "failed" && "border-ed-danger/70 bg-ed-danger/10",
                    (b.status === "ready" || b.status === "none") && "border-white/5 bg-ed-voice",
                    isSel("line", b.id) && "bg-ed-voice-hi",
                  )}
                >
                  {b.status === "failed" ? (
                    <span className="text-ed-danger">Voice failed · </span>
                  ) : b.status === "pending" ? (
                    <span className="text-ed-muted">Voicing… </span>
                  ) : null}
                  {b.text}
                </Block>
              ))}
            </TrackRow>

            {/* Captions */}
            <TrackRow testId="track-captions" onDown={(e) => onBackgroundDown(e, "other")}>
              {plan.captions.map((c, i) => (
                <Block
                  key={`${c.out_start}-${i}`}
                  left={x(c.out_start)}
                  width={(c.out_end - c.out_start) * pps}
                  label={`Caption: ${c.text}`}
                  selected={false}
                  flashed={false}
                  onPick={() => {
                    select(null);
                    playhead.seek(c.out_start);
                  }}
                  className={cx("border-white/5 bg-ed-cap", !doc.captions.enabled && "opacity-50")}
                >
                  {c.text}
                </Block>
              ))}
            </TrackRow>

            {/* Effects */}
            <TrackRow testId="track-effects" onDown={(e) => onBackgroundDown(e, "other")}>
              {eBlocks.map((b) => (
                <Block
                  key={`${b.kind}-${b.id}-${b.start}`}
                  testId={`${b.kind}-${b.id}`}
                  left={x(b.start)}
                  width={(b.end - b.start) * pps}
                  label={b.label}
                  selected={isSel(b.kind, b.id)}
                  flashed={flashed.has(b.id)}
                  onPick={() => pick({ kind: b.kind, id: b.id }, b.start)}
                  className={cx(
                    "border-white/5",
                    b.kind === "zoom" ? "bg-ed-accent/30" : "bg-ed-raised",
                  )}
                >
                  {b.label}
                </Block>
              ))}
            </TrackRow>

            {range ? (
              <div
                className="pointer-events-none absolute bottom-0 border-x border-ed-accent bg-ed-accent/15"
                style={{
                  top: 0,
                  left: x(Math.min(...range)),
                  width: Math.abs(range[1] - range[0]) * pps,
                }}
                data-testid="range"
              />
            ) : null}

            <PlayheadLine
              pps={pps}
              onScrubStart={(e) => {
                e.stopPropagation();
                e.preventDefault();
                track(
                  e,
                  (_dx, ev) => playhead.seek(timeAt(ev.clientX)),
                  () => {},
                );
              }}
            />

            <SelectionChip
              editorDoc={editorDoc}
              anchorX={chipAnchor(selection, rangeDraft, editorDoc, x)}
              contentW={contentW}
              onAsk={(m) => askAbout(m)}
              onRemove={(op) => {
                void run([op]);
                select(null);
              }}
              onClear={() => select(null)}
            />
          </div>
        </div>
      </div>
    </>
  );
}

function formatTick(t: number): string {
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  const whole = Number.isInteger(s);
  return `${m}:${String(whole ? s : s.toFixed(1)).padStart(whole ? 2 : 4, "0")}`;
}

function chipAnchor(
  selection: Selection,
  rangeDraft: [number, number] | null,
  { plan }: EditorDoc,
  x: (t: number) => number,
): number | null {
  if (rangeDraft || !selection) return null;
  switch (selection.kind) {
    case "range":
      return x(Math.min(...selection.out));
    case "clip":
      return x(plan.units.find((u) => u.clip_id === selection.id)?.out_start ?? NaN);
    case "line":
      return x(plan.lines.find((l) => l.line_id === selection.id)?.out_start ?? NaN);
    case "zoom":
      return x(plan.effects.zooms.find((z) => z.id === selection.id)?.out_start ?? NaN);
    case "blur":
      return x(plan.effects.blurs.find((b) => b.id === selection.id)?.out_start ?? NaN);
    case "title":
      return x(plan.effects.title_cards.find((c) => c.id === selection.id)?.out_start ?? NaN);
  }
}

function Toolbar({
  editorDoc,
  pending,
  canZoomIn,
  canZoomOut,
  onZoom,
  run,
}: {
  editorDoc: EditorDoc;
  pending: boolean;
  canZoomIn: boolean;
  canZoomOut: boolean;
  onZoom: (dir: 1 | -1) => void;
  run: (ops: Op[]) => Promise<void>;
}) {
  const { plan, readOnly } = editorDoc;
  const { selection, select } = useEditor();
  const { t } = usePlayhead();
  const split = splitTarget(plan, t);
  const del = deleteOp(selection);
  return (
    <div className="flex h-[34px] shrink-0 items-center gap-1 border-b border-ed-line px-2.5">
      {!readOnly ? (
        <>
          <IconButton
            label="Split at playhead"
            disabled={!split || pending}
            onClick={() => {
              if (split) void run([{ op: "clip.split", clip_id: split.clipId, at: split.at }]);
            }}
          >
            <Scissors size={16} aria-hidden="true" />
          </IconButton>
          <IconButton
            label="Delete selection"
            disabled={!del || pending}
            onClick={() => {
              if (!del) return;
              void run([del]);
              select(null);
            }}
          >
            <Trash size={16} aria-hidden="true" />
          </IconButton>
          <span className="mx-1 h-4 w-px bg-ed-line" aria-hidden="true" />
        </>
      ) : null}
      <IconButton label="Zoom out timeline" disabled={!canZoomOut} onClick={() => onZoom(-1)}>
        <MagnifyingGlassMinus size={16} aria-hidden="true" />
      </IconButton>
      <IconButton label="Zoom in timeline" disabled={!canZoomIn} onClick={() => onZoom(1)}>
        <MagnifyingGlassPlus size={16} aria-hidden="true" />
      </IconButton>
      <span className="ml-auto truncate pl-3 text-[11.5px] text-ed-dim">
        {readOnly
          ? "Viewing a saved version · select a clip to ask about it"
          : "Select a clip to ask about it · shift-drag to pick a range"}
      </span>
    </div>
  );
}

function TrackRow({
  testId,
  onDown,
  children,
}: {
  testId: string;
  onDown: (e: ReactPointerEvent) => void;
  children: ReactNode;
}) {
  return (
    <div
      className="relative border-t border-ed-line/40"
      style={{ height: TRACK_H }}
      data-testid={testId}
      onPointerDown={onDown}
    >
      {children}
    </div>
  );
}

function Block({
  testId,
  left,
  width,
  label,
  selected,
  flashed,
  onPick,
  className,
  children,
}: {
  testId?: string;
  left: number;
  width: number;
  label: string;
  selected: boolean;
  flashed: boolean;
  onPick: () => void;
  className?: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      data-testid={testId}
      aria-pressed={selected}
      aria-label={label}
      onPointerDown={(e) => {
        if (e.button !== 0 || e.shiftKey) return;
        e.stopPropagation();
        e.preventDefault();
        onPick();
      }}
      onClick={(e) => {
        if (e.detail === 0) onPick();
      }}
      className={cx(
        "absolute bottom-[5px] top-[5px] truncate rounded-md border px-[7px] py-1 text-left text-[11px] text-ed-text outline-none hover:brightness-110 focus-visible:ring-2 focus-visible:ring-ed-accent",
        className,
        selected && "z-[2] ring-2 ring-ed-accent2",
        flashed && "ring-2 ring-ed-ok",
      )}
      style={{ left, width: Math.max(width - 2, 3) }}
    >
      {children}
    </button>
  );
}

function TrimHandle({ edge, onDown }: { edge: Edge; onDown: (e: ReactPointerEvent) => void }) {
  return (
    <span
      role="presentation"
      data-testid={`trim-${edge}`}
      title={edge === "start" ? "Drag to trim the start" : "Drag to trim the end"}
      onPointerDown={onDown}
      className={cx(
        "absolute inset-y-0 z-[4] w-2 cursor-ew-resize rounded bg-ed-accent2",
        edge === "start" ? "-left-1" : "-right-1",
      )}
    />
  );
}

function PlayheadLine({
  pps,
  onScrubStart,
}: {
  pps: number;
  onScrubStart: (e: ReactPointerEvent) => void;
}) {
  const { t } = usePlayhead();
  const left = PAD + t * pps;

  return (
    <div
      className="absolute bottom-0 top-0 z-[5] w-[9px] -translate-x-1/2 cursor-ew-resize"
      style={{ left }}
      onPointerDown={onScrubStart}
      data-testid="playhead"
      aria-hidden="true"
    >
      <div className="pointer-events-none absolute bottom-0 left-1/2 top-0 w-0.5 -translate-x-1/2 bg-white" />
      <div className="pointer-events-none absolute left-1/2 top-0 -translate-x-1/2 border-x-[6px] border-t-8 border-x-transparent border-t-white" />
    </div>
  );
}

function SelectionChip({
  editorDoc,
  anchorX,
  contentW,
  onAsk,
  onRemove,
  onClear,
}: {
  editorDoc: EditorDoc;
  anchorX: number | null;
  contentW: number;
  onAsk: (m: Parameters<ReturnType<typeof useEditor>["askAbout"]>[0]) => void;
  onRemove: (op: Op) => void;
  onClear: () => void;
}) {
  const { selection } = useEditor();
  if (!selection || anchorX === null || Number.isNaN(anchorX)) return null;
  const { plan, readOnly } = editorDoc;
  const mention =
    selection.kind === "range"
      ? rangeMention(plan, selection.out)
      : selection.kind === "title"
        ? null // titles cannot be mentioned (ItemMention kinds: clip, line, zoom)
        : { kind: selection.kind, id: selection.id };
  const remove = readOnly ? null : deleteOp(selection);
  const btn =
    "flex items-center gap-1.5 rounded-md px-2 py-1 text-[11.5px] text-ed-text hover:bg-ed-hover focus-visible:outline-2 focus-visible:outline-ed-accent";
  return (
    <div
      role="toolbar"
      aria-label="Selection actions"
      className="absolute top-0 z-[6] flex gap-1 rounded-lg border border-ed-line2 bg-ed-raised p-[3px] shadow-[0_8px_24px_#0008]"
      style={{ left: Math.max(4, Math.min(anchorX + 10, contentW - 230)) }}
      onPointerDown={(e) => e.stopPropagation()}
    >
      {mention ? (
        <button type="button" className={btn} onClick={() => onAsk(mention)}>
          <ChatCircleDots size={14} aria-hidden="true" />
          Ask about this
        </button>
      ) : null}
      {remove ? (
        <button type="button" className={btn} onClick={() => onRemove(remove)}>
          <Trash size={14} aria-hidden="true" />
          Remove
        </button>
      ) : null}
      {selection.kind === "range" ? (
        <button type="button" className={btn} onClick={onClear}>
          <X size={14} aria-hidden="true" />
          Clear
        </button>
      ) : null}
    </div>
  );
}
