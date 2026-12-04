import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeDoc, makeEditor, makeMedia, makePlan } from "./test-fixture";

const h = vi.hoisted(() => ({
  apply: vi.fn(),
  data: null as unknown,
  editor: null as unknown,
}));
vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({ data: h.data, isPending: false, isError: false }),
  useApplyOps: () => ({ apply: h.apply, pending: false }),
}));
vi.mock("@/api/client", () => ({
  $api: { useQuery: () => ({ data: { voices: [{ id: "coral", wps: 3.07 }] } }) },
}));
vi.mock("../state/editor-store", () => ({ useEditor: () => h.editor }));

import { ScriptPanel } from "./script-panel";

function setup(opts: { readOnly?: boolean; editor?: Parameters<typeof makeEditor>[0] } = {}) {
  const doc = makeDoc();
  h.data = { doc, plan: makePlan(), media: makeMedia(), readOnly: opts.readOnly ?? false };
  const editor = makeEditor(opts.editor);
  h.editor = editor;
  render(<ScriptPanel />);
  return { doc, editor };
}

const line1 = () => screen.getByRole("textbox", { name: /Open the settings/ });

describe("ScriptPanel", () => {
  beforeEach(() => h.apply.mockReset().mockResolvedValue({ ok: true, changed: [] }));

  it("groups lines under clips in output order with their out time", () => {
    setup();
    expect(screen.getByRole("region", { name: "Clip 1: Open settings" })).toHaveTextContent(
      "1 · Open settings0:02.0",
    );
    expect(screen.getByRole("region", { name: "Clip 2: Invite team" })).toHaveTextContent(
      "Invite your team",
    );
  });

  it("commits an edited line on blur as one line.set", () => {
    setup();
    fireEvent.change(line1(), { target: { value: "Open Settings now." } });
    fireEvent.blur(line1());
    expect(h.apply).toHaveBeenCalledWith([
      { op: "line.set", line_id: "l1", text: "Open Settings now." },
    ]);
  });

  it("commits on ⌘Enter and reverts on Escape", () => {
    setup();
    fireEvent.change(line1(), { target: { value: "Changed" } });
    fireEvent.keyDown(line1(), { key: "Escape" });
    fireEvent.blur(line1());
    expect(h.apply).not.toHaveBeenCalled();
    expect(line1()).toHaveValue("Open the settings page.");

    line1().focus();
    fireEvent.change(line1(), { target: { value: "Via keyboard" } });
    fireEvent.keyDown(line1(), { key: "Enter", metaKey: true });
    expect(h.apply).toHaveBeenCalledWith([{ op: "line.set", line_id: "l1", text: "Via keyboard" }]);
  });

  it("does not send unchanged or empty text", () => {
    setup();
    fireEvent.blur(line1());
    fireEvent.change(line1(), { target: { value: "   " } });
    fireEvent.blur(line1());
    expect(h.apply).not.toHaveBeenCalled();
  });

  it("shows a counter near the 500-char limit", () => {
    setup();
    fireEvent.change(line1(), { target: { value: "x".repeat(450) } });
    expect(screen.getByText("450/500")).toBeInTheDocument();
    expect(line1()).toHaveAttribute("maxLength", "500");
  });

  it("adds a line after the last line's estimated end", () => {
    setup();
    fireEvent.click(screen.getAllByRole("button", { name: "Add line" })[0]!);
    const box = screen.getByRole("textbox", { name: "New line for clip 1" });
    fireEvent.change(box, { target: { value: "Then pick a plan." } });
    fireEvent.blur(box);
    expect(h.apply).toHaveBeenCalledWith([
      { op: "line.add", clip_id: "c1", offset: 2.9, text: "Then pick a plan." },
    ]);
  });

  it("deletes a line and asks about it", () => {
    const { editor } = setup();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete line" })[1]!);
    expect(h.apply).toHaveBeenCalledWith([{ op: "line.delete", line_id: "l2" }]);
    fireEvent.click(screen.getAllByRole("button", { name: "Ask about this line" })[0]!);
    expect(editor.askAbout).toHaveBeenCalledWith({ kind: "line", id: "l1" });
  });

  it("selects the line and seeks to its output start on focus", () => {
    const { editor } = setup();
    fireEvent.focus(line1());
    expect(editor.select).toHaveBeenCalledWith({ kind: "line", id: "l1" });
    expect(editor.playhead.seek).toHaveBeenCalledWith(2.5);
  });

  it("highlights lines of the selected clip and flashed lines", () => {
    setup({ editor: { selection: { kind: "clip", id: "c2" }, flashed: ["l1"] } });
    const card = (id: string) => document.querySelector(`[data-line-id="${id}"]`)!;
    expect(card("l2")).toHaveAttribute("data-selected", "true");
    expect(card("l1")).not.toHaveAttribute("data-selected");
    expect(card("l1").className).toContain("bg-ed-accent/20");
  });

  it("shows audio status and the hold advisory in AI voice mode", () => {
    setup();
    expect(screen.getByText("2.4s")).toBeInTheDocument();
    expect(screen.getByText(/Voicing/)).toBeInTheDocument();
    expect(screen.getByText("Held 1.2s — the line runs past its clip")).toBeInTheDocument();
  });

  it("explains the lines when the voice is not AI", () => {
    const doc = makeDoc();
    doc.voice.mode = "none";
    h.data = { doc, plan: makePlan(), media: makeMedia(), readOnly: false };
    h.editor = makeEditor();
    render(<ScriptPanel />);
    expect(screen.getByText(/shown as captions only/)).toBeInTheDocument();
    expect(screen.queryByText("2.4s")).not.toBeInTheDocument();
  });

  it("is read-only for a saved version", () => {
    setup({ readOnly: true });
    expect(line1()).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Add line" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete line" })).not.toBeInTheDocument();
  });
});
