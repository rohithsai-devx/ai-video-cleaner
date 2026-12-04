import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DraftView, Render } from "@/api/types";
import { type Call, draftView, fakeApi, renderEditor, version } from "../versions/test-harness";
import { ExportButton } from "./export-button";
import { ShareButton } from "./share-button";

afterEach(() => vi.unstubAllGlobals());

const list = [version(1, null, { name: "AI draft" }), version(2, 1, { name: "Tighter intro" })];

type State = { draft: DraftView; render: Render; renders: number; shares: unknown[] };

function server(
  initial: Partial<DraftView> = {},
  renderStatus: Render["job"]["status"] = "running",
) {
  const s: State = {
    draft: draftView(initial),
    render: {
      id: "r1",
      job: {
        id: "job1",
        kind: "render",
        subject_id: "r1",
        status: renderStatus,
        pct: 0,
        error: null,
        cancellable: true,
      },
      preset: "mp4_1080",
      url: null,
      version_id: "ver-2",
    },
    renders: 0,
    shares: [],
  };
  const calls = fakeApi((call: Call) => {
    const { method, path } = call;
    if (method === "GET" && path === "/videos/vid/draft") return { body: s.draft };
    if (method === "GET" && path === "/videos/vid/versions") return { body: list };
    if (method === "POST" && path === "/videos/vid/versions") {
      s.draft = { ...s.draft, dirty: false, base_version_id: "ver-3" };
      return { status: 201, body: { id: "ver-3", n: 3 } };
    }
    if (method === "POST" && path === "/videos/vid/renders") {
      s.renders += 1;
      return { status: 202, body: { render_id: `r${s.renders}`, job: s.render.job } };
    }
    if (method === "GET" && path.startsWith("/renders/")) {
      return { body: { ...s.render, id: path.split("/").pop() } };
    }
    if (method === "GET" && path === "/videos/vid/shares") return { body: s.shares };
    if (method === "POST" && path === "/videos/vid/shares") {
      const body = call.body as { kind: "cleaned" | "raw"; version_id: string | null };
      const share = {
        ...body,
        slug: `s${s.shares.length + 1}`,
        url: `http://localhost:3000/s/s${s.shares.length + 1}`,
        created_at: "2026-12-04T10:00:00Z",
      };
      s.shares.push(share);
      return { status: 201, body: { kind: body.kind, slug: share.slug, url: share.url } };
    }
    return undefined;
  });
  return { s, calls };
}

const posts = (calls: Call[], path: string) =>
  calls.filter((c) => c.method === "POST" && c.path === path).map((c) => c.body);

async function openDialog(name: string) {
  const button = await screen.findByRole("button", { name });
  button.focus(); // a real click focuses the button; fireEvent.click does not
  fireEvent.click(button);
  return screen.getByRole("dialog", { name });
}

describe("ExportButton", () => {
  it("renders the base version, follows progress, and offers the download", async () => {
    const { s, calls } = server();
    renderEditor(<ExportButton />);
    const dialog = await openDialog("Export");
    const picker = within(dialog).getByLabelText("Version");
    await waitFor(() => expect(picker).toHaveValue("ver-2"));
    fireEvent.click(within(dialog).getByLabelText(/Video, smaller file/));
    fireEvent.click(within(dialog).getByRole("button", { name: "Export" }));

    const bar = await within(dialog).findByRole("progressbar");
    expect(posts(calls, "/videos/vid/renders")).toEqual([
      { version_id: "ver-2", preset: "mp4_720" },
    ]);
    s.render = { ...s.render, job: { ...s.render.job, status: "running", pct: 40 } };
    await waitFor(() => expect(bar).toHaveAttribute("aria-valuenow", "40"), { timeout: 3000 });
    s.render = {
      ...s.render,
      job: { ...s.render.job, status: "done", pct: 100 },
      url: "https://cdn.test/out.mp4",
    };
    const link = await within(dialog).findByRole("link", { name: "Download" }, { timeout: 3000 });
    expect(link).toHaveAttribute("href", "https://cdn.test/out.mp4");

    fireEvent.click(within(dialog).getByRole("button", { name: "Export another" }));
    expect(within(dialog).getByLabelText("Version")).toBeInTheDocument();
  });

  it("saves the current edit as 'Before export' first when the draft is dirty", async () => {
    const { calls } = server({ dirty: true });
    renderEditor(<ExportButton />);
    const dialog = await openDialog("Export");
    const picker = within(dialog).getByLabelText("Version");
    await waitFor(() => expect(picker).toHaveValue("current-edit"));
    expect(within(picker).getAllByRole("option")[0]).toHaveTextContent(
      "Current edit (saves as 'Before export')",
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Export" }));
    await within(dialog).findByRole("progressbar");
    expect(posts(calls, "/videos/vid/versions")).toEqual([{ base_rev: 7, name: "Before export" }]);
    expect(posts(calls, "/videos/vid/renders")).toEqual([
      { version_id: "ver-3", preset: "mp4_1080" },
    ]);
  });

  it("keeps rendering when closed and shows it again on reopen", async () => {
    server();
    renderEditor(<ExportButton />);
    let dialog = await openDialog("Export");
    await waitFor(() => expect(within(dialog).getByLabelText("Version")).toHaveValue("ver-2"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Export" }));
    await within(dialog).findByRole("progressbar");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toHaveFocus();
    dialog = await openDialog("Export");
    expect(within(dialog).getByRole("progressbar")).toBeInTheDocument();
  });

  it("shows a failure and retries the same request", async () => {
    const { s, calls } = server({}, "failed");
    s.render = {
      ...s.render,
      job: { ...s.render.job, error: { code: "encoder_failed", message: "ffmpeg exited" } },
    };
    renderEditor(<ExportButton />);
    const dialog = await openDialog("Export");
    await waitFor(() => expect(within(dialog).getByLabelText("Version")).toHaveValue("ver-2"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Export" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("ffmpeg exited");
    s.render = { ...s.render, job: { ...s.render.job, status: "running", error: null, pct: 5 } };
    fireEvent.click(within(dialog).getByRole("button", { name: "Retry" }));
    await within(dialog).findByRole("progressbar");
    expect(posts(calls, "/videos/vid/renders")).toEqual([
      { version_id: "ver-2", preset: "mp4_1080" },
      { version_id: "ver-2", preset: "mp4_1080" },
    ]);
  });

  it("traps focus inside the dialog", async () => {
    server();
    renderEditor(<ExportButton />);
    const dialog = await openDialog("Export");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    const buttons = within(dialog).getAllByRole("button");
    const last = buttons[buttons.length - 1];
    last.focus();
    fireEvent.keyDown(last, { key: "Tab" });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).not.toBe(last);
  });
});

describe("ShareButton", () => {
  it("creates an edited-video link for the picked version and lists it", async () => {
    const { calls } = server();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    renderEditor(<ShareButton />);
    const dialog = await openDialog("Share");
    expect(await within(dialog).findByText("No links yet.")).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByLabelText("Version")).toHaveValue("ver-2"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Create link" }));

    const url = await within(dialog).findByLabelText("New share link");
    expect(url).toHaveValue("http://localhost:3000/s/s1");
    expect(posts(calls, "/videos/vid/shares")).toEqual([
      { kind: "cleaned", version_id: "ver-2", visibility: "link", expires_at: null },
    ]);
    const links = await within(dialog).findByRole("list", { name: "Share links" });
    expect(links).toHaveTextContent("Edited video · v2");

    fireEvent.click(within(dialog).getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("http://localhost:3000/s/s1"));
    expect(within(dialog).getByRole("link", { name: "Open link in a new tab" })).toHaveAttribute(
      "target",
      "_blank",
    );
  });

  it("shares the original recording without a version", async () => {
    const { calls } = server({ dirty: true });
    renderEditor(<ShareButton />);
    const dialog = await openDialog("Share");
    fireEvent.click(within(dialog).getByLabelText(/Original recording/));
    expect(within(dialog).queryByLabelText("Version")).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Create link" }));
    await within(dialog).findByLabelText("New share link");
    expect(posts(calls, "/videos/vid/shares")).toEqual([
      { kind: "raw", version_id: null, visibility: "link", expires_at: null },
    ]);
    expect(posts(calls, "/videos/vid/versions")).toEqual([]);
  });

  it("saves 'Before export' first for an edited link from a dirty draft", async () => {
    const { calls } = server({ dirty: true });
    renderEditor(<ShareButton />);
    const dialog = await openDialog("Share");
    await waitFor(() =>
      expect(within(dialog).getByLabelText("Version")).toHaveValue("current-edit"),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Create link" }));
    await within(dialog).findByLabelText("New share link");
    expect(posts(calls, "/videos/vid/versions")).toEqual([{ base_rev: 7, name: "Before export" }]);
    expect(posts(calls, "/videos/vid/shares")).toEqual([
      { kind: "cleaned", version_id: "ver-3", visibility: "link", expires_at: null },
    ]);
  });
});
