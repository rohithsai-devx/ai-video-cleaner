import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { EditDocView } from "@/api/types";
import { makeDoc, makeEditor, makeMedia, makePlan } from "./test-fixture";

const h = vi.hoisted(() => ({ apply: vi.fn(), data: null as unknown, editor: null as unknown }));
vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({ data: h.data, isPending: false, isError: false }),
  useApplyOps: () => ({ apply: h.apply, pending: false }),
}));
vi.mock("../state/editor-store", () => ({ useEditor: () => h.editor }));

import { StylePanel } from "./style-panel";

function setup(opts: { readOnly?: boolean; t?: number; edit?: (doc: EditDocView) => void } = {}) {
  const doc = makeDoc();
  opts.edit?.(doc);
  h.data = { doc, plan: makePlan(), media: makeMedia(), readOnly: opts.readOnly ?? false };
  const editor = makeEditor({ t: opts.t });
  h.editor = editor;
  render(<StylePanel />);
  return editor;
}

describe("StylePanel", () => {
  beforeEach(() => h.apply.mockReset().mockResolvedValue({ ok: true, changed: [] }));

  describe("auto-zoom", () => {
    it("lists zooms by output range, labelled detected for vision clicks", () => {
      setup();
      expect(screen.getByRole("button", { name: "Select zoom 0:04.0–0:06.0" })).toHaveTextContent(
        "detected",
      );
    });

    it("commits the scale slider on release only", () => {
      setup();
      const slider = screen.getByRole("slider", { name: "Scale" });
      fireEvent.change(slider, { target: { value: "3" } });
      expect(h.apply).not.toHaveBeenCalled();
      expect(screen.getByText("3.0×")).toBeInTheDocument();
      fireEvent.pointerUp(slider);
      expect(h.apply).toHaveBeenCalledTimes(1);
      expect(h.apply).toHaveBeenCalledWith([
        { op: "zoom.upsert", ease_s: 0.4, id: "z1", src: [4, 6], x: 0.8, y: 0.2, scale: 3 },
      ]);
    });

    it("deletes a zoom", () => {
      setup();
      fireEvent.click(screen.getByRole("button", { name: "Delete zoom" }));
      expect(h.apply).toHaveBeenCalledWith([{ op: "zoom.delete", id: "z1" }]);
    });

    it("adds a zoom at the playhead", () => {
      setup({ t: 11 }); // source 22 in c2
      fireEvent.click(screen.getByRole("button", { name: "Add zoom at playhead" }));
      expect(h.apply).toHaveBeenCalledWith([
        { op: "zoom.upsert", ease_s: 0.4, id: null, src: [20.75, 23.25], x: 0.5, y: 0.5, scale: 2 },
      ]);
    });

    it("explains instead of sending an overlapping zoom", () => {
      const editor = setup({ t: 5 });
      fireEvent.click(screen.getByRole("button", { name: "Add zoom at playhead" }));
      expect(h.apply).not.toHaveBeenCalled();
      expect(editor.notify).toHaveBeenCalledWith("A zoom already covers this moment.", "info");
    });

    it("selects a zoom and seeks to it", () => {
      const editor = setup();
      fireEvent.click(screen.getByRole("button", { name: /Select zoom/ }));
      expect(editor.select).toHaveBeenCalledWith({ kind: "zoom", id: "z1" });
      expect(editor.playhead.seek).toHaveBeenCalledWith(4);
    });
  });

  describe("cursor", () => {
    it("toggles click highlight; smooth cursor is disabled", () => {
      setup();
      expect(screen.getByText("1 click detected from the video")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("switch", { name: "Highlight clicks" }));
      expect(h.apply).toHaveBeenCalledWith([{ op: "style.set", cursor: { highlight: false } }]);
      expect(screen.getByRole("switch", { name: "Smooth cursor" })).toBeDisabled();
      expect(screen.getByText("Needs click capture")).toBeInTheDocument();
    });
  });

  describe("background", () => {
    it("enables the background", () => {
      setup();
      expect(screen.getByRole("slider", { name: "Padding" })).toBeDisabled();
      fireEvent.click(screen.getByRole("switch", { name: "Background" }));
      expect(h.apply).toHaveBeenCalledWith([{ op: "style.set", background: { enabled: true } }]);
    });

    it("sets fill, padding and radius when enabled", () => {
      setup({ edit: (d) => (d.effects.background.enabled = true) });
      fireEvent.click(screen.getByRole("radio", { name: "Fill #f4f5f7" }));
      expect(h.apply).toHaveBeenLastCalledWith([
        { op: "style.set", background: { fill: "#f4f5f7" } },
      ]);
      const color = screen.getByLabelText("Custom fill color");
      fireEvent.input(color, { target: { value: "#ff0000" } });
      fireEvent.change(color, { target: { value: "#ff0000" } });
      expect(h.apply).toHaveBeenLastCalledWith([
        { op: "style.set", background: { fill: "#ff0000" } },
      ]);
      const padding = screen.getByRole("slider", { name: "Padding" });
      fireEvent.change(padding, { target: { value: "0.1" } });
      fireEvent.keyUp(padding, { key: "ArrowRight" });
      expect(h.apply).toHaveBeenLastCalledWith([{ op: "style.set", background: { padding: 0.1 } }]);
      const radius = screen.getByRole("slider", { name: "Corner radius" });
      fireEvent.change(radius, { target: { value: "24" } });
      fireEvent.blur(radius);
      expect(h.apply).toHaveBeenLastCalledWith([{ op: "style.set", background: { radius: 24 } }]);
    });
  });

  describe("title cards", () => {
    it("edits the intro text and duration, and removes it", () => {
      setup();
      const intro = screen.getByRole("textbox", { name: "Intro title" });
      fireEvent.change(intro, { target: { value: "Team setup" } });
      fireEvent.blur(intro);
      expect(h.apply).toHaveBeenLastCalledWith([
        { op: "title.upsert", id: "t1", at: "start", text: "Team setup", dur: 2 },
      ]);
      const dur = screen.getByRole("spinbutton", { name: "Intro duration" });
      fireEvent.change(dur, { target: { value: "0.1" } });
      fireEvent.keyDown(dur, { key: "Enter" });
      expect(h.apply).toHaveBeenLastCalledWith([
        { op: "title.upsert", id: "t1", at: "start", text: "Workspace setup", dur: 0.5 },
      ]);
      fireEvent.click(screen.getByRole("button", { name: "Remove intro card" }));
      expect(h.apply).toHaveBeenLastCalledWith([{ op: "title.delete", id: "t1" }]);
    });

    it("adds an outro from its text", () => {
      setup();
      const outro = screen.getByRole("textbox", { name: "Outro title" });
      fireEvent.blur(outro);
      expect(h.apply).not.toHaveBeenCalled();
      fireEvent.change(outro, { target: { value: "Thanks for watching" } });
      fireEvent.blur(outro);
      expect(h.apply).toHaveBeenCalledWith([
        { op: "title.upsert", id: null, at: "end", text: "Thanks for watching", dur: 2 },
      ]);
    });
  });

  it("disables edits for a saved version", () => {
    setup({ readOnly: true });
    expect(screen.queryByRole("button", { name: "Add zoom at playhead" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete zoom" })).not.toBeInTheDocument();
    expect(screen.getByRole("slider", { name: "Scale" })).toBeDisabled();
    expect(screen.getByRole("switch", { name: "Highlight clicks" })).toBeDisabled();
    expect(screen.getByRole("switch", { name: "Background" })).toBeDisabled();
    expect(screen.getByRole("textbox", { name: "Intro title" })).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: "Remove intro card" })).not.toBeInTheDocument();
  });
});
