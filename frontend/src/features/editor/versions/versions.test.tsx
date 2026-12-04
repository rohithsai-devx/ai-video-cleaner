import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DraftView } from "@/api/types";
import { SaveVersionButton } from "./save-version-button";
import { type Call, draftView, fakeApi, renderEditor, summary, version } from "./test-harness";
import { VersionBanner } from "./version-banner";
import { VersionsMenu } from "./versions-menu";

afterEach(() => vi.unstubAllGlobals());

const list = [
  version(1, null, { name: "AI draft" }),
  version(2, 1, { name: "Tighter intro", summary: summary({ clips_removed: 2 }) }),
  version(3, 1, { name: "Other take" }),
];

/** A small server: draft + versions, save, and checkout (409 while dirty unless discard). */
function server(initial: Partial<DraftView> = {}) {
  let draft = draftView(initial);
  let n = 3;
  return fakeApi((call: Call) => {
    if (call.method === "GET" && call.path === "/videos/vid/draft") return { body: draft };
    if (call.method === "GET" && call.path === "/videos/vid/versions") return { body: list };
    if (call.method === "POST" && call.path === "/videos/vid/versions") {
      n += 1;
      draft = { ...draft, dirty: false, base_version_id: `ver-${n}` };
      return { status: 201, body: { id: `ver-${n}`, n } };
    }
    if (call.method === "POST" && call.path === "/videos/vid/draft/checkout") {
      const body = call.body as { version_id: string; discard: boolean };
      if (draft.dirty && !body.discard) {
        return { status: 409, body: { code: "unsaved_changes", message: "Unsaved" } };
      }
      draft = { ...draft, dirty: false, base_version_id: body.version_id };
      return { body: draft };
    }
    return undefined;
  });
}

const probe = () => screen.getByTestId("probe");

describe("VersionsMenu", () => {
  it("shows the draft's base version and an edited mark when dirty", async () => {
    server({ dirty: true });
    renderEditor(<VersionsMenu />);
    const button = await screen.findByRole("button", { name: /Tighter intro/ });
    expect(button).toHaveTextContent("v2");
    expect(button).toHaveTextContent("edited");
  });

  it("lists the tree with summaries and opens a version read-only", async () => {
    server();
    renderEditor(<VersionsMenu />);
    fireEvent.click(await screen.findByRole("button", { name: /Tighter intro/ }));
    const menu = screen.getByRole("menu", { name: "Versions" });
    expect(menu).toHaveTextContent("3 saved");
    const items = within(menu).getAllByRole("menuitem");
    // v2 holds the draft's base, so its line is the main one; v3 is a branch.
    expect(items.map((i) => i.textContent?.match(/v\d/)?.[0])).toEqual(["v2", "v3", "v1"]);
    expect(items[0]).toHaveTextContent("current");
    expect(items[0]).toHaveTextContent("−2 clips");
    expect(items[2]).toHaveTextContent("Agent");
    expect(items[2]).toHaveTextContent("First version");
    expect(menu).toHaveTextContent("Restoring never deletes anything.");

    fireEvent.click(items[1]);
    expect(probe()).toHaveAttribute("data-view", "ver-3");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Other take/ })).toBeInTheDocument();
  });

  it("returns to the draft when the base version is picked while viewing", async () => {
    server();
    renderEditor(<VersionsMenu />, { kind: "version", versionId: "ver-3" });
    fireEvent.click(await screen.findByRole("button", { name: /Other take/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Tighter intro/ }));
    expect(probe()).toHaveAttribute("data-view", "draft");
  });

  it("is keyboard navigable and closes on Escape", async () => {
    server();
    renderEditor(<VersionsMenu />);
    const button = await screen.findByRole("button", { name: /Tighter intro/ });
    fireEvent.click(button);
    const items = screen.getAllByRole("menuitem");
    await waitFor(() => expect(items[0]).toHaveFocus());
    fireEvent.keyDown(items[0], { key: "ArrowDown" });
    expect(items[1]).toHaveFocus();
    fireEvent.keyDown(items[1], { key: "ArrowUp" });
    fireEvent.keyDown(items[0], { key: "ArrowUp" });
    expect(items[2]).toHaveFocus();
    fireEvent.keyDown(items[2], { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it("closes on an outside click", async () => {
    server();
    renderEditor(<VersionsMenu />);
    fireEvent.click(await screen.findByRole("button", { name: /Tighter intro/ }));
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});

describe("VersionBanner", () => {
  it("is hidden on the draft", async () => {
    server();
    renderEditor(<VersionBanner />);
    await act(async () => {});
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it("says what is open and goes back to latest", async () => {
    server();
    renderEditor(<VersionBanner />, { kind: "version", versionId: "ver-3" });
    const banner = await screen.findByRole("region", { name: "Viewing a saved version" });
    await waitFor(() =>
      expect(banner).toHaveTextContent("Viewing v3 · Other take (read-only). Current is v2."),
    );
    fireEvent.click(screen.getByRole("button", { name: "Back to latest" }));
    expect(probe()).toHaveAttribute("data-view", "draft");
  });

  it("branches after confirming that unsaved changes are discarded", async () => {
    const calls = server({ dirty: true });
    renderEditor(<VersionBanner />, { kind: "version", versionId: "ver-3" });
    const branch = await screen.findByRole("button", { name: /Branch from here/ });
    await waitFor(() => expect(branch).toBeEnabled());
    fireEvent.click(branch);
    const dialog = await screen.findByRole("dialog", { name: "Discard unsaved changes?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(probe()).toHaveAttribute("data-view", "draft"));
    const checkouts = calls.filter((c) => c.path === "/videos/vid/draft/checkout");
    expect(checkouts.map((c) => c.body)).toEqual([
      { version_id: "ver-3", discard: false },
      { version_id: "ver-3", discard: true },
    ]);
    expect(probe().dataset.toasts).toContain("Your next save branches from it.");
    expect(calls.some((c) => c.method === "POST" && c.path === "/videos/vid/versions")).toBe(false);
  });

  it("cancelling the discard prompt changes nothing", async () => {
    const calls = server({ dirty: true });
    renderEditor(<VersionBanner />, { kind: "version", versionId: "ver-3" });
    const restore = await screen.findByRole("button", { name: "Restore this version" });
    await waitFor(() => expect(restore).toBeEnabled());
    fireEvent.click(restore);
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(probe()).toHaveAttribute("data-view", "ver-3");
    expect(calls.filter((c) => c.path === "/videos/vid/draft/checkout")).toHaveLength(1);
  });

  it("restores by checking out then saving 'Restore vN'", async () => {
    const calls = server();
    renderEditor(<VersionBanner />, { kind: "version", versionId: "ver-3" });
    const restore = await screen.findByRole("button", { name: "Restore this version" });
    await waitFor(() => expect(restore).toBeEnabled());
    fireEvent.click(restore);
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.path === "/videos/vid/versions")).toBe(
        true,
      ),
    );
    const save = calls.find((c) => c.method === "POST" && c.path === "/videos/vid/versions");
    expect(save?.body).toEqual({ base_rev: 7, name: "Restore v3" });
    const order = calls.filter((c) => c.method === "POST").map((c) => c.path);
    expect(order).toEqual(["/videos/vid/draft/checkout", "/videos/vid/versions"]);
    await waitFor(() => expect(probe().dataset.toasts).toContain("Saved v4"));
  });
});

describe("SaveVersionButton", () => {
  it("is disabled when the draft is clean", async () => {
    server();
    renderEditor(<SaveVersionButton />);
    await act(async () => {});
    expect(screen.getByRole("button", { name: /Save version/ })).toBeDisabled();
  });

  it("is disabled while viewing a version", async () => {
    server({ dirty: true });
    renderEditor(<SaveVersionButton />, { kind: "version", versionId: "ver-1" });
    await act(async () => {});
    expect(screen.getByRole("button", { name: /Save version/ })).toBeDisabled();
  });

  it("saves with the default name on Enter", async () => {
    const calls = server({ dirty: true });
    renderEditor(<SaveVersionButton />);
    const button = await screen.findByRole("button", { name: /Save version/ });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    const input = screen.getByRole("textbox");
    await waitFor(() => expect(input).toHaveValue("Version 4"));
    fireEvent.change(input, { target: { value: "  Shorter intro  " } });
    fireEvent.submit(input.closest("form") as HTMLFormElement);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const save = calls.find((c) => c.method === "POST" && c.path === "/videos/vid/versions");
    expect(save?.body).toEqual({ base_rev: 7, name: "Shorter intro" });
  });

  it("refuses an empty name and cancels on Escape", async () => {
    const calls = server({ dirty: true });
    renderEditor(<SaveVersionButton />);
    const button = await screen.findByRole("button", { name: /Save version/ });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "   " } });
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });
});
