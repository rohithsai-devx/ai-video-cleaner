"use client";

import { Moon, Sun } from "@phosphor-icons/react";

export function ThemeToggle({ className = "" }: { className?: string }) {
  function toggle() {
    const root = document.documentElement;
    const theme = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = theme;
    try {
      localStorage.setItem("stepwise-theme", theme);
    } catch {
      // The current page still reflects the choice when storage is unavailable.
    }
  }

  return (
    <button
      type="button"
      aria-label="Toggle color theme"
      title="Toggle color theme"
      onClick={toggle}
      className={`theme-toggle inline-grid size-9 shrink-0 place-items-center rounded-lg border border-line text-muted transition-colors hover:bg-sunken hover:text-ink ${className}`}
    >
      <Sun size={17} aria-hidden="true" className="theme-sun" />
      <Moon size={17} aria-hidden="true" className="theme-moon" />
    </button>
  );
}
