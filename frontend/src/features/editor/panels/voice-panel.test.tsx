import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeDoc, makeEditor, makeMedia, makePlan } from "./test-fixture";

const h = vi.hoisted(() => ({
  apply: vi.fn(),
  data: null as unknown,
  editor: null as unknown,
  voices: {
    default_voice_id: "coral",
    voices: [
      { id: "coral", label: "Coral", hint: "Calm", sample_url: "/s/coral.mp3", wps: 3.07 },
      { id: "sage", label: "Sage", hint: "Warm", sample_url: "/s/sage.mp3", wps: 3.29 },
    ],
  },
  played: [] as string[],
  paused: 0,
}));
vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({ data: h.data, isPending: false, isError: false }),
  useApplyOps: () => ({ apply: h.apply, pending: false }),
}));
vi.mock("../state/editor-store", () => ({ useEditor: () => h.editor }));
vi.mock("@/api/client", () => ({
  $api: {
    useQuery: (method: string, path: string) => {
      if (method !== "get" || path !== "/voices") throw new Error(`unexpected ${path}`);
      return { isPending: false, isError: false, data: h.voices };
    },
  },
}));

class FakeAudio {
  onended: (() => void) | null = null;
  constructor(public src: string) {}
  play() {
    h.played.push(this.src);
    return Promise.resolve();
  }
  pause() {
    h.paused += 1;
  }
}
vi.stubGlobal("Audio", FakeAudio);

import { VoicePanel } from "./voice-panel";

function setup(mode: "ai" | "original" | "none" = "ai", readOnly = false) {
  const doc = makeDoc();
  doc.voice.mode = mode;
  h.data = { doc, plan: makePlan(), media: makeMedia(), readOnly };
  h.editor = makeEditor();
  render(<VoicePanel />);
}

describe("VoicePanel", () => {
  beforeEach(() => {
    h.apply.mockReset().mockResolvedValue({ ok: true, changed: [] });
    h.played = [];
    h.paused = 0;
  });

  it("switches the voiceover mode with voice.set", () => {
    setup("ai");
    fireEvent.click(screen.getByRole("radio", { name: /Original audio/ }));
    expect(h.apply).toHaveBeenLastCalledWith([{ op: "voice.set", mode: "original" }]);
    fireEvent.click(screen.getByRole("radio", { name: /No voiceover/ }));
    expect(h.apply).toHaveBeenLastCalledWith([{ op: "voice.set", mode: "none" }]);
  });

  it("returns to AI voice with the current voice", () => {
    setup("original");
    fireEvent.click(screen.getByRole("radio", { name: /AI voice/ }));
    expect(h.apply).toHaveBeenCalledWith([{ op: "voice.set", mode: "ai", voice_id: "coral" }]);
  });

  it("lists voices from /voices and picks one", () => {
    setup("ai");
    expect(screen.getByRole("radio", { name: /Coral/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("radio", { name: /Sage/ }));
    expect(h.apply).toHaveBeenCalledWith([{ op: "voice.set", mode: "ai", voice_id: "sage" }]);
  });

  it("plays and stops a voice sample", () => {
    setup("ai");
    fireEvent.click(screen.getByRole("button", { name: "Play Sage sample" }));
    expect(h.played).toEqual(["/s/sage.mp3"]);
    fireEvent.click(screen.getByRole("button", { name: "Stop Sage sample" }));
    expect(h.paused).toBe(1);
    expect(screen.getByRole("button", { name: "Play Sage sample" })).toBeInTheDocument();
    expect(h.apply).not.toHaveBeenCalled();
  });

  it("shows line audio progress in AI mode", () => {
    setup("ai");
    expect(screen.getByRole("progressbar", { name: "Line audio ready" })).toHaveAttribute(
      "aria-valuenow",
      "1",
    );
    expect(screen.getByText(/1 of 2 lines ready · 1 generating/)).toBeInTheDocument();
  });

  it("disables edits for a saved version", () => {
    setup("ai", true);
    expect(screen.getByRole("radio", { name: /No voiceover/ })).toBeDisabled();
    expect(screen.getByRole("radio", { name: /Sage/ })).toBeDisabled();
  });
});
