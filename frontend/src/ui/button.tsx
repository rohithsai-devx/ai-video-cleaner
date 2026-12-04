import type { ButtonHTMLAttributes } from "react";
import { cx } from "./cx";

type Variant = "primary" | "secondary" | "ghost" | "accent" | "danger";

const variants: Record<Variant, string> = {
  primary: "bg-action text-on-action hover:bg-action-hover",
  secondary: "bg-surface text-ink border border-line-strong hover:bg-canvas",
  ghost: "bg-transparent text-muted hover:text-ink hover:bg-sunken",
  accent: "bg-action text-on-action hover:bg-action-hover",
  danger: "bg-danger-soft text-danger border border-danger/35 hover:border-danger",
};

type Size = "md" | "icon";

// Size owns the padding, so a className never has to override it: cx joins classes without
// resolving Tailwind conflicts, and an overridden px-5 can still win and squeeze an icon to 2px.
const sizes: Record<Size, string> = {
  md: "min-h-11 px-5",
  icon: "size-11 shrink-0",
};

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  size?: Size;
};

export function Button({
  variant = "primary",
  size = "md",
  type = "button",
  className,
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-xl text-sm font-medium transition-colors",
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink",
        "disabled:cursor-not-allowed disabled:opacity-50",
        sizes[size],
        variants[variant],
        className,
      )}
      {...props}
    />
  );
}
