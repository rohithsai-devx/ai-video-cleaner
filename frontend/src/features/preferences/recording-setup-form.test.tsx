import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Preferences } from "@/api/types";
import type { RecordingSetup } from "./recording-setup";
import { RecordingSetupForm } from "./recording-setup-form";
import { useRecordingSetup } from "./use-recording-setup";

const saved: Preferences = {
  voice: { mode: "ai", voice_id: "coral" },
  cleanup: { pauses: true, filler: true, retakes: true, slow_parts: true },
  captions: { enabled: true, style: "box" },
  style: { zoom: true, cursor_highlight: true, background: false },
};

type Seen = { method: string; path: string; body: unknown };
let seen: Seen[] = [];

function stubApi(opts: { prefsStatus?: number } = {}) {
  seen = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      const path = new URL(input.url).pathname.replace(/^\/api/, "");
      const text = input.method === "GET" ? "" : await input.text();
      seen.push({ method: input.method, path, body: text ? JSON.parse(text) : null });
      if (path === "/me")
        return Response.json({
          user: { id: "u1", email: "a@b.co", name: "A" },
          workspaces: [{ id: "w1", name: "Mine", role: "owner" }],
        });
      if (path === "/workspaces/w1/preferences") {
        if (input.method === "PUT") return Response.json(JSON.parse(text));
        if (opts.prefsStatus) return Response.json({ code: "x", message: "x" }, { status: 500 });
        return Response.json(saved);
      }
      if (path === "/voices")
        return Response.json({
          default_voice_id: "coral",
          voices: [
            { id: "coral", label: "Coral", hint: "Warm", sample_url: "/s/coral.mp3" },
            { id: "ash", label: "Ash", hint: "Calm", sample_url: "/s/ash.mp3" },
          ],
        });
      return new Response(null, { status: 404 });
    }),
  );
}

function Harness() {
  const setup = useRecordingSetup();
  const [started, setStarted] = useState<RecordingSetup | null | undefined>(undefined);
  return (
    <>
      <RecordingSetupForm setup={setup} />
      <button type="button" onClick={() => setStarted(setup.commit())}>
        Start
      </button>
      {started !== undefined ? <pre data-testid="started">{JSON.stringify(started)}</pre> : null}
    </>
  );
}

function renderForm() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <Harness />
    </QueryClientProvider>,
  );
}

const started = () => JSON.parse(screen.getByTestId("started").textContent ?? "null");
const puts = () => seen.filter((s) => s.method === "PUT");

describe("RecordingSetupForm", () => {
  beforeEach(() => stubApi());
  afterEach(() => vi.unstubAllGlobals());

  it("pre-fills from the saved preferences of the first workspace", async () => {
    renderForm();
    expect(await screen.findByRole("radio", { name: "AI voice" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "Filler words" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "Background & padding" })).not.toBeChecked();
    expect(await screen.findByRole("radio", { name: "Coral" })).toBeChecked();
    expect(screen.getByRole("button", { name: "Play Ash sample" })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Remember for next time" })).toBeChecked();
  });

  it("starts with the changed settings and intent, and saves them when remembered", async () => {
    renderForm();
    fireEvent.click(await screen.findByRole("switch", { name: "Filler words" }));
    fireEvent.click(screen.getByRole("radio", { name: "Original audio" }));
    fireEvent.click(screen.getByRole("radio", { name: "Bold" }));
    fireEvent.change(screen.getByLabelText("What is this video for?"), {
      target: { value: "  Billing walkthrough  " },
    });
    expect(screen.queryByRole("radio", { name: "Coral" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    const expected = {
      ...saved,
      voice: { mode: "original", voice_id: "coral" },
      cleanup: { ...saved.cleanup, filler: false },
      captions: { enabled: true, style: "bold" },
    };
    expect(started()).toEqual({ intent: "Billing walkthrough", settings: expected });
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0]).toMatchObject({ path: "/workspaces/w1/preferences", body: expected });
  });

  it("does not save when Remember is off", async () => {
    renderForm();
    fireEvent.click(await screen.findByRole("switch", { name: "Auto-zoom on clicks" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Remember for next time" }));
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(started().settings.style.zoom).toBe(false);
    await new Promise((r) => setTimeout(r, 20));
    expect(puts()).toHaveLength(0);
  });

  it("does not save unchanged preferences", async () => {
    renderForm();
    await screen.findByRole("radio", { name: "AI voice" });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(started()).toEqual({ intent: null, settings: saved });
    await new Promise((r) => setTimeout(r, 20));
    expect(puts()).toHaveLength(0);
  });

  it("hides caption styles when captions are off", async () => {
    renderForm();
    fireEvent.click(await screen.findByRole("switch", { name: "Captions" }));
    expect(screen.queryByRole("radio", { name: "Bold" })).not.toBeInTheDocument();
  });

  it("explains a load failure and lets recording go ahead with the defaults", async () => {
    stubApi({ prefsStatus: 500 });
    renderForm();
    expect(await screen.findByText(/still record with the defaults/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(started()).toBeNull();
  });
});
