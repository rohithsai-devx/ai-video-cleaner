import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeDoc, makeEditor, makeMedia, makePlan } from "./test-fixture";

const h = vi.hoisted(() => ({ apply: vi.fn(), data: null as unknown, editor: null as unknown }));
vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({ data: h.data, isPending: false, isError: false }),
  useApplyOps: () => ({ apply: h.apply, pending: false }),
}));
vi.mock("../state/editor-store", () => ({ useEditor: () => h.editor }));

import { MediaPanel } from "./media-panel";

function setup(readOnly = false) {
  h.data = { doc: makeDoc(), plan: makePlan(), media: makeMedia(), readOnly };
  h.editor = makeEditor();
  render(<MediaPanel />);
}

describe("MediaPanel", () => {
  beforeEach(() => h.apply.mockReset().mockResolvedValue({ ok: true, changed: [] }));

  it("shows the source recording and voiceover progress", () => {
    setup();
    expect(screen.getByText("1:00 · 1920×1080")).toBeInTheDocument();
    expect(screen.getByText("Lines: 1 ready · 1 generating")).toBeInTheDocument();
  });

  it("lists cut source spans and adds one back in source order", () => {
    setup();
    expect(screen.getAllByRole("button", { name: /^Add back/ })).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Add back 0:10.0 to 0:20.0" }));
    expect(h.apply).toHaveBeenCalledWith([{ op: "clip.add", src: [10, 20], index: 1 }]);
  });

  it("changes a clip's speed and freeze through clip.speed", () => {
    setup();
    fireEvent.change(screen.getByRole("combobox", { name: "Speed for clip 2" }), {
      target: { value: "1.5" },
    });
    expect(h.apply).toHaveBeenLastCalledWith([
      { op: "clip.speed", clip_id: "c2", speed: 1.5, freeze_s: 0 },
    ]);
    const freeze = screen.getByRole("spinbutton", { name: "Freeze for clip 1" });
    fireEvent.change(freeze, { target: { value: "9" } });
    fireEvent.blur(freeze);
    expect(h.apply).toHaveBeenLastCalledWith([
      { op: "clip.speed", clip_id: "c1", speed: 1, freeze_s: 5 },
    ]);
  });

  it("disables edits for a saved version", () => {
    setup(true);
    expect(screen.queryByRole("button", { name: /^Add back/ })).not.toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Speed for clip 1" })).toBeDisabled();
    expect(screen.getByRole("spinbutton", { name: "Freeze for clip 1" })).toBeDisabled();
  });
});
