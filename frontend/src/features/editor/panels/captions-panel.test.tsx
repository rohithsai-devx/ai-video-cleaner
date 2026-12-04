import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeDoc, makeEditor, makeMedia, makePlan } from "./test-fixture";

const h = vi.hoisted(() => ({ apply: vi.fn(), data: null as unknown, editor: null as unknown }));
vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({ data: h.data, isPending: false, isError: false }),
  useApplyOps: () => ({ apply: h.apply, pending: false }),
}));
vi.mock("../state/editor-store", () => ({ useEditor: () => h.editor }));

import { CaptionsPanel } from "./captions-panel";

function setup(opts: { mode?: "ai" | "original" | "none"; readOnly?: boolean } = {}) {
  const doc = makeDoc();
  doc.voice.mode = opts.mode ?? "ai";
  h.data = { doc, plan: makePlan(), media: makeMedia(), readOnly: opts.readOnly ?? false };
  h.editor = makeEditor();
  render(<CaptionsPanel />);
}

describe("CaptionsPanel", () => {
  beforeEach(() => h.apply.mockReset().mockResolvedValue({ ok: true, changed: [] }));

  it("toggles captions", () => {
    setup();
    fireEvent.click(screen.getByRole("switch", { name: "Show captions" }));
    expect(h.apply).toHaveBeenCalledWith([{ op: "captions.set", enabled: false }]);
  });

  it("picks a style, previewed from the effect model", () => {
    setup();
    const bold = screen.getByRole("radio", { name: "Bold pop" });
    const preview = bold.querySelector("span")!;
    expect(preview.style.textTransform).toBe("uppercase");
    expect(preview.style.fontWeight).toBe("800");
    expect(
      screen.getByRole("radio", { name: "Boxed" }).querySelector("span")!.style.background,
    ).not.toBe("transparent");
    fireEvent.click(bold);
    expect(h.apply).toHaveBeenCalledWith([{ op: "captions.set", style: "bold" }]);
  });

  it("sets the position", () => {
    setup();
    fireEvent.click(screen.getByRole("radio", { name: "Top" }));
    expect(h.apply).toHaveBeenCalledWith([{ op: "captions.set", position: "top" }]);
  });

  it("explains what captions show for the voice mode", () => {
    setup({ mode: "original" });
    expect(screen.getByText(/words spoken in the recording/)).toBeInTheDocument();
  });

  it("disables edits for a saved version", () => {
    setup({ readOnly: true });
    expect(screen.getByRole("switch", { name: "Show captions" })).toBeDisabled();
    expect(screen.getByRole("radio", { name: "Minimal" })).toBeDisabled();
    expect(screen.getByRole("radio", { name: "Top" })).toBeDisabled();
  });
});
