import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ScriptPanel } from "./script-panel";

const blocks = [
  {
    block_id: "internal-block-id",
    text: "Welcome to the project.",
    est_dur: 3,
    seg_ids: ["internal-segment-id"],
    source_span: [0, 3] as [number, number],
    target_min: 2,
    target_max: 5,
    lines: [],
  },
];

describe("ScriptPanel", () => {
  it("shows editable script text without exposing internal ids", () => {
    const onTextChange = vi.fn();
    render(
      <ScriptPanel
        blocks={blocks}
        draftTexts={{}}
        flaggedIds={new Set(["internal-block-id"])}
        editable
        onTextChange={onTextChange}
      />,
    );

    const text = screen.getByRole("textbox", { name: /Script block 1/ });
    expect(text).toHaveValue("Welcome to the project.");
    expect(screen.getByText("Flagged")).toBeInTheDocument();
    expect(screen.queryByText(/internal-(block|segment)-id/)).not.toBeInTheDocument();
    fireEvent.change(text, { target: { value: "Welcome back." } });
    expect(onTextChange).toHaveBeenCalledWith("internal-block-id", "Welcome back.");
  });

  it("uses saved draft text and makes the script read-only when the run cannot be edited", () => {
    render(
      <ScriptPanel
        blocks={blocks}
        draftTexts={{ "internal-block-id": "Saved draft." }}
        flaggedIds={new Set()}
        editable={false}
        onTextChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("textbox", { name: /Script block 1/ })).toHaveValue("Saved draft.");
    expect(screen.getByRole("textbox", { name: /Script block 1/ })).toHaveAttribute("readonly");
  });

  it("selects the script row and seeks to its narration start", () => {
    const onSelect = vi.fn();
    const { container } = render(
      <ScriptPanel
        blocks={blocks}
        draftTexts={{}}
        flaggedIds={new Set()}
        editable
        onTextChange={vi.fn()}
        activeId="script-internal-block-id"
        startTimes={{ "internal-block-id": 18 }}
        onSelect={onSelect}
      />,
    );
    const row = container.querySelector('[data-follow-id="script-internal-block-id"]');

    expect(row).toHaveAttribute("aria-current", "true");
    fireEvent.click(row!);
    expect(onSelect).toHaveBeenCalledWith("internal-block-id", 18);
  });

  it("shows a moment chip per narration line, hidden for blocks without lines and once edited", () => {
    const lined = [
      {
        ...blocks[0]!,
        block_id: "lined",
        text: "Welcome. Open settings. Click save.",
        lines: [
          { text: "Welcome.", event_t: null },
          { text: "Open settings.", event_t: 14.2 },
          { text: "Click save.", event_t: 75 },
        ],
      },
      { ...blocks[0]!, block_id: "plain", lines: [] },
    ];
    const { rerender } = render(
      <ScriptPanel
        blocks={lined}
        draftTexts={{}}
        flaggedIds={new Set()}
        editable
        onTextChange={vi.fn()}
      />,
    );
    const lists = screen.getAllByRole("list", { name: "Narration lines" });
    expect(lists).toHaveLength(1);
    expect(screen.getByLabelText("Line 1 is the intro")).toHaveTextContent("Intro");
    expect(screen.getByLabelText("Line 2 starts at 0:14")).toHaveTextContent("0:14");
    expect(screen.getByLabelText("Line 3 starts at 1:15")).toHaveAttribute(
      "title",
      "Line 3 starts at 1:15: Click save.",
    );

    rerender(
      <ScriptPanel
        blocks={lined}
        draftTexts={{ lined: "Welcome. Open the settings page." }}
        flaggedIds={new Set()}
        editable
        onTextChange={vi.fn()}
      />,
    );
    expect(screen.queryByRole("list", { name: "Narration lines" })).not.toBeInTheDocument();
  });
});
