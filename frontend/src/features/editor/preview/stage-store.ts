import { useSyncExternalStore } from "react";

/** The preview's stage element, shared with Transport for fullscreen. One editor per page. */
let stage: HTMLElement | null = null;
const listeners = new Set<() => void>();

export function setStageElement(el: HTMLElement | null) {
  if (stage === el) return;
  stage = el;
  listeners.forEach((l) => l());
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function useStageElement(): HTMLElement | null {
  return useSyncExternalStore(
    subscribe,
    () => stage,
    () => null,
  );
}

/** True while some element is fullscreen (the stage is the only one the editor makes fullscreen). */
export function useIsFullscreen(): boolean {
  return useSyncExternalStore(
    (fn) => {
      document.addEventListener("fullscreenchange", fn);
      return () => document.removeEventListener("fullscreenchange", fn);
    },
    () => document.fullscreenElement !== null && document.fullscreenElement !== undefined,
    () => false,
  );
}
