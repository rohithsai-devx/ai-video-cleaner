"use client";

import { useEffect, useState, type ReactNode } from "react";

/**
 * Development only: with NEXT_PUBLIC_STEPWISE_MOCKS=1 (`npm run dev:mock`) the typed mock layer in
 * frontend/mocks answers every API call in the browser. The condition is a build-time constant, so
 * production builds drop the import and never contain the mock layer (`npm run check:no-mocks`).
 * This is the only file that may import frontend/mocks (scripts/check-layout.mjs).
 */
const loadMocks =
  process.env.NODE_ENV !== "production" && process.env.NEXT_PUBLIC_STEPWISE_MOCKS === "1"
    ? () => import("../../mocks/start")
    : null;

export function MockGate({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(loadMocks === null);
  useEffect(() => {
    if (!loadMocks) return;
    let live = true;
    void loadMocks()
      .then((m) => m.startMocks())
      .then(() => {
        if (live) setReady(true);
      });
    return () => {
      live = false;
    };
  }, []);
  return ready ? children : null;
}
