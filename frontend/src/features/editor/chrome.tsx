"use client";

import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cx } from "@/ui/cx";

/** Dark editor controls shared by the editor's modules (the light primitives live in src/ui). */

export function IconButton({
  label,
  children,
  className,
  ...props
}: { label: string; children: ReactNode } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      className={cx(
        "inline-flex size-[30px] items-center justify-center rounded-lg text-ed-muted transition-colors hover:bg-ed-hover hover:text-ed-text disabled:pointer-events-none disabled:opacity-35",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

type Tone = "default" | "primary" | "accent" | "danger";

const tones: Record<Tone, string> = {
  default: "border-ed-line2 bg-ed-panel text-ed-text hover:bg-ed-hover",
  primary: "border-ed-text bg-ed-text text-ed-page hover:opacity-85",
  accent: "border-action bg-action text-on-action hover:bg-action-hover",
  danger: "border-ed-danger/50 bg-transparent text-ed-danger hover:bg-ed-danger/10",
};

export function EdButton({
  tone = "default",
  className,
  type = "button",
  ...props
}: { tone?: Tone } & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type={type}
      className={cx(
        "inline-flex h-[30px] items-center gap-1.5 rounded-lg border px-3 text-[12.5px] font-medium transition-colors disabled:pointer-events-none disabled:opacity-40",
        tones[tone],
        className,
      )}
      {...props}
    />
  );
}

/** An on/off switch with a visible label (role=switch). */
export function EdSwitch({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  hint?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <label className={cx("flex items-center justify-between gap-3 py-2", disabled && "opacity-50")}>
      <span className="flex flex-col">
        <span>{label}</span>
        {hint ? <span className="text-[11.5px] text-ed-dim">{hint}</span> : null}
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={cx(
          "relative h-[18px] w-8 shrink-0 rounded-full transition-colors disabled:cursor-not-allowed",
          checked ? "bg-ed-accent" : "bg-ed-line2",
        )}
      >
        <span
          className={cx(
            "absolute top-0.5 size-3.5 rounded-full bg-white transition-[left]",
            checked ? "left-4" : "left-0.5",
          )}
        />
      </button>
    </label>
  );
}

/** Small uppercase section label used in panels and menus. */
export function SectionLabel({ children }: { children: ReactNode }) {
  return (
    <div className="mb-2 mt-4 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ed-dim first:mt-0">
      {children}
    </div>
  );
}
