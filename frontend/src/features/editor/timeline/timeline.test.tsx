import { useEffect } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { MediaView } from "@/api/types";
import { EditorProvider, useEditor } from "../state/editor-store";
import { testDoc, testPlan } from "./fixtures";
import { Timeline } from "./timeline";

const apply = vi.fn(async () => ({ ok: true as const, changed: [] }));
let readOnly = false;

vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({
    data: {
      doc: testDoc,
      plan: testPlan,
      media: { source: { duration: 60, w: 1920, h: 1080, poster_url: null } } as MediaView,
      readOnly,
      draft: null,
      version: null,
    },
    isPending: false,
    isError: false,
  }),
  useApplyOps: () => ({ apply, pending: false }),
}));

const probe: { current: ReturnType<typeof useEditor> | null } = { current: null };
function Probe() {
  const value = useEditor();
  useEffect(() => {
    probe.current = value;
  });
  return null;
}
const editor = () => probe.current!;

function renderTimeline() {
  return render(
    <EditorProvider videoId="v1">
      <Probe />
      <Timeline />
    </EditorProvider>,
  );
}

// 720 px viewport → (720 - 2 × 10 px padding) / 17.5 s = 40 px per second.
const desc = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get: () => 720,
  });
});
afterAll(() => {
  if (desc) Object.defineProperty(HTMLElement.prototype, "clientWidth", desc);
});
beforeEach(() => {
  apply.mockClear();
  readOnly = false;
});

const down = (el: Element, clientX: number, init: object = {}) =>
  fireEvent.pointerDown(el, { button: 0, clientX, ...init });
const move = (clientX: number) => fireEvent.pointerMove(window, { clientX });
const up = (clientX: number) => fireEvent.pointerUp(window, { clientX });

describe("Timeline", () => {
  it("lays out the tracks", () => {
    renderTimeline();
    expect(screen.getByTestId("clip-c1")).toHaveTextContent("1 · Open app");
    expect(screen.getByTestId("clip-c1")).toHaveTextContent("held 0.5s");
    expect(screen.getByTestId("line-l2")).toHaveTextContent("Voicing…");
    expect(screen.getByTestId("zoom-z1")).toHaveTextContent("Zoom 2×");
    expect(screen.getByTestId("title-t1")).toHaveTextContent("Title · Setup");
  });

  it("selects a clip and seeks to its start", () => {
    renderTimeline();
    down(screen.getByTestId("clip-c2"), 300);
    up(300);
    expect(editor().selection).toEqual({ kind: "clip", id: "c2" });
    expect(editor().playhead.get().t).toBe(4.5);
    expect(apply).not.toHaveBeenCalled();
  });

  it("seeks when the ruler is clicked and scrubs while dragging", () => {
    renderTimeline();
    down(screen.getByTestId("ruler"), 10 + 120);
    expect(editor().playhead.get().t).toBe(3);
    move(10 + 200);
    expect(editor().playhead.get().t).toBe(5);
    up(10 + 200);
  });

  it("splits at the source second under the playhead", () => {
    renderTimeline();
    act(() => editor().playhead.seek(6)); // c2, 1.5 s in → source 21.5
    fireEvent.click(screen.getByRole("button", { name: "Split at playhead" }));
    expect(apply).toHaveBeenCalledWith([{ op: "clip.split", clip_id: "c2", at: 21.5 }]);
  });

  it("disables split outside a clip's moving part", () => {
    renderTimeline();
    act(() => editor().playhead.seek(1)); // title card
    expect(screen.getByRole("button", { name: "Split at playhead" })).toBeDisabled();
  });

  it("deletes the selection by kind", () => {
    renderTimeline();
    const del = screen.getByRole("button", { name: "Delete selection" });
    expect(del).toBeDisabled();
    down(screen.getByTestId("line-l1"), 100);
    fireEvent.click(del);
    expect(apply).toHaveBeenLastCalledWith([{ op: "line.delete", line_id: "l1" }]);
    down(screen.getByTestId("zoom-z1"), 230);
    fireEvent.click(screen.getByRole("button", { name: "Delete selection" }));
    expect(apply).toHaveBeenLastCalledWith([{ op: "zoom.delete", id: "z1" }]);
    down(screen.getByTestId("title-t1"), 20);
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(apply).toHaveBeenLastCalledWith([{ op: "title.delete", id: "t1" }]);
  });

  it("trims a selected clip's start, converting px through speed", () => {
    renderTimeline();
    down(screen.getByTestId("clip-c1"), 100);
    up(100);
    const handle = screen.getByTestId("trim-start");
    down(handle, 90);
    move(110);
    up(110); // +20 px = 0.5 s output = 1 s source at speed 2
    expect(apply).toHaveBeenCalledWith([{ op: "clip.trim", clip_id: "c1", start: 11 }]);
  });

  it("trims the end, clamped to the next clip's source", () => {
    renderTimeline();
    down(screen.getByTestId("clip-c2"), 300);
    up(300);
    down(screen.getByTestId("trim-end"), 500);
    up(900); // +10 s would pass c3 at source 30
    expect(apply).toHaveBeenCalledWith([{ op: "clip.trim", clip_id: "c2", end: 30 }]);
  });

  it("reorders a clip dragged past its neighbour", () => {
    renderTimeline();
    const clip = screen.getByTestId("clip-c1");
    down(clip, 100);
    move(200);
    up(340); // +240 px = +6 s
    expect(apply).toHaveBeenCalledWith([{ op: "clip.move", clip_id: "c1", index: 1 }]);
  });

  it("selects an output range with shift+drag and asks about its source span", () => {
    renderTimeline();
    const ruler = screen.getByTestId("ruler");
    down(ruler, 10 + 120, { shiftKey: true });
    move(10 + 240);
    up(10 + 240);
    expect(editor().selection).toEqual({ kind: "range", out: [3, 6] });
    fireEvent.click(screen.getByRole("button", { name: /Ask about this/ }));
    expect(editor().pendingMentions).toEqual([{ kind: "range", src: [12, 21.5] }]);
    fireEvent.click(screen.getByRole("button", { name: /Clear/ }));
    expect(editor().selection).toBeNull();
  });

  it("asks about and removes a selected clip from its chip", () => {
    renderTimeline();
    down(screen.getByTestId("clip-c3"), 600);
    up(600);
    fireEvent.click(screen.getByRole("button", { name: /Ask about this/ }));
    expect(editor().pendingMentions).toEqual([{ kind: "clip", id: "c3" }]);
    fireEvent.click(screen.getByRole("button", { name: /Remove/ }));
    expect(apply).toHaveBeenCalledWith([{ op: "clip.delete", clip_id: "c3" }]);
  });

  it("is read-only for a saved version: selection and seeking only", () => {
    readOnly = true;
    renderTimeline();
    expect(screen.queryByRole("button", { name: "Split at playhead" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete selection" })).toBeNull();
    const clip = screen.getByTestId("clip-c1");
    down(clip, 100);
    move(400);
    up(400);
    expect(editor().selection).toEqual({ kind: "clip", id: "c1" });
    expect(editor().playhead.get().t).toBe(2);
    expect(screen.queryByTestId("trim-start")).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(apply).not.toHaveBeenCalled();
  });
});
