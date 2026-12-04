"use client";

import { useState, type ReactNode } from "react";
import { cx } from "@/ui/cx";
import { clamp } from "./panel-logic";

/** Small controls shared by the left panels (dark editor look; see ../chrome.tsx for the rest). */

export function PanelNote({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p className={cx("m-0 text-[11.5px] leading-[1.5] text-ed-muted", className)}>{children}</p>
  );
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cx("mb-2 rounded-[10px] border border-ed-line bg-ed-raised p-2.5", className)}>
      {children}
    </div>
  );
}

/**
 * A range slider that shows its value while dragging and commits once on release (pointer up,
 * key up, or blur), so one drag is one undo step.
 */
export function CommitSlider({
  label,
  ariaLabel,
  hint,
  value,
  min,
  max,
  step,
  format,
  disabled,
  onCommit,
}: {
  label: string;
  /** Accessible name when the visible label is not unique (e.g. per row). */
  ariaLabel?: string;
  hint?: ReactNode;
  value: number;
  min: number;
  max: number;
  step: number;
  format: (v: number) => string;
  disabled?: boolean;
  onCommit: (v: number) => void;
}) {
  const [live, setLive] = useState<number | null>(null);
  const shown = live ?? value;
  const commit = () => {
    if (live === null) return;
    setLive(null);
    if (live !== value) onCommit(live);
  };
  return (
    <label className={cx("flex flex-col gap-1 py-1.5", disabled && "opacity-50")}>
      <span className="flex justify-between text-[12px]">
        <span>{label}</span>
        <span className="font-mono text-[11px] text-ed-muted">{format(shown)}</span>
      </span>
      {hint ? <span className="text-[11.5px] text-ed-dim">{hint}</span> : null}
      <input
        type="range"
        aria-label={ariaLabel ?? label}
        min={min}
        max={max}
        step={step}
        value={shown}
        disabled={disabled}
        onChange={(e) => setLive(clamp(Number(e.target.value), min, max))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
        className="w-full accent-ed-accent disabled:cursor-not-allowed"
      />
    </label>
  );
}

/** A number input that clamps to [min, max] and commits on blur or Enter. */
export function CommitNumber({
  label,
  ariaLabel,
  value,
  min,
  max,
  step,
  suffix,
  disabled,
  onCommit,
}: {
  label: string;
  /** Accessible name when the visible label is not unique (e.g. per row). */
  ariaLabel?: string;
  value: number;
  min: number;
  max: number;
  step: number;
  suffix?: string;
  disabled?: boolean;
  onCommit: (v: number) => void;
}) {
  const [text, setText] = useState<string | null>(null);
  const commit = () => {
    if (text === null) return;
    setText(null);
    const n = Number(text);
    if (text.trim() === "" || !Number.isFinite(n)) return;
    const v = clamp(n, min, max);
    if (v !== value) onCommit(v);
  };
  return (
    <label className={cx("flex items-center gap-1.5 text-[12px]", disabled && "opacity-50")}>
      <span className="text-ed-muted">{label}</span>
      <input
        type="number"
        aria-label={ariaLabel ?? label}
        min={min}
        max={max}
        step={step}
        value={text ?? String(value)}
        disabled={disabled}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
          if (e.key === "Escape") setText(null);
        }}
        className="h-7 w-16 rounded-md border border-ed-line2 bg-ed-panel px-1.5 font-mono text-[11.5px] text-ed-text outline-none focus-visible:border-ed-accent disabled:cursor-not-allowed"
      />
      {suffix ? <span className="text-ed-dim">{suffix}</span> : null}
    </label>
  );
}

/** A row of mutually exclusive options (radiogroup). */
export function Segmented<T extends string>({
  label,
  options,
  value,
  disabled,
  onChange,
}: {
  label: string;
  options: { value: T; label: string }[];
  value: T;
  disabled?: boolean;
  onChange: (v: T) => void;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="flex gap-1 rounded-lg bg-ed-page p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          disabled={disabled}
          onClick={() => o.value !== value && onChange(o.value)}
          className={cx(
            "h-7 flex-1 rounded-md text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-50",
            o.value === value ? "bg-ed-raised text-ed-text" : "text-ed-muted hover:text-ed-text",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
