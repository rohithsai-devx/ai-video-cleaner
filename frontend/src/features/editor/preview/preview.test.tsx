import { useEffect } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { EditDocView, MediaView, PlaybackPlan } from "@/api/types";
import { EditorProvider, useEditor } from "../state/editor-store";
import { testDoc, testPlan } from "../timeline/fixtures";
import { Preview } from "./preview";
import { Transport } from "./transport";

let doc: EditDocView = testDoc;
let plan: PlaybackPlan = testPlan;

vi.mock("../state/use-draft", () => ({
  useEditorDoc: () => ({
    data: {
      doc,
      plan,
      media: { source: { duration: 130, w: 1920, h: 1080, poster_url: null } } as MediaView,
      readOnly: false,
      draft: null,
      version: null,
    },
    isPending: false,
    isError: false,
  }),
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

function renderPreview() {
  return render(
    <EditorProvider videoId="v1">
      <Probe />
      <Preview />
      <Transport />
    </EditorProvider>,
  );
}

beforeEach(() => {
  doc = testDoc;
  plan = {
    ...testPlan,
    effects: { ...testPlan.effects, clicks: [{ out_t: 6, x: 0.5, y: 0.5, source: "vision" }] },
  };
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
});

describe("Preview", () => {
  it("shows the title card at the start", () => {
    renderPreview();
    expect(screen.getByTestId("title-card")).toHaveTextContent("Setup");
  });

  it("shows the caption for the playhead when captions are on", () => {
    renderPreview();
    act(() => editor().playhead.seek(3));
    expect(screen.queryByTestId("title-card")).toBeNull();
    expect(screen.getByTestId("caption")).toHaveTextContent("Open the app");
  });

  it("hides captions when they are off", () => {
    doc = { ...testDoc, captions: { ...testDoc.captions, enabled: false } };
    renderPreview();
    act(() => editor().playhead.seek(3));
    expect(screen.queryByTestId("caption")).toBeNull();
  });

  it("zooms the video layer during a zoom and draws click rings", () => {
    renderPreview();
    expect(screen.getByTestId("zoom-layer").style.transform).toBe("none");
    act(() => editor().playhead.seek(6.5));
    expect(screen.getByTestId("zoom-layer").style.transform).toContain("scale(2, 2)");
    act(() => editor().playhead.seek(6.2));
    expect(screen.getByTestId("click-ring")).toBeInTheDocument();
  });

  it("shows a helpful empty state when there are no clips", () => {
    plan = { ...testPlan, units: [], effects: { ...testPlan.effects, title_cards: [] } };
    renderPreview();
    expect(screen.getByRole("status")).toHaveTextContent(/No clips in this draft/);
  });
});

describe("Transport", () => {
  it("shows time, original → cleaned length and toggles play", () => {
    renderPreview();
    expect(screen.getByText(/Original 2:10/)).toHaveTextContent("Original 2:10 → 0:17");
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(editor().playhead.get().playing).toBe(true);
    expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(editor().playhead.get().playing).toBe(false);
  });
});
