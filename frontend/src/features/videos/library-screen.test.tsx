import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Video } from "@/api/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

import { LibraryScreen } from "./library-screen";

const base: Video = {
  id: "v1",
  workspace_id: "w1",
  title: "Billing demo",
  status: "ready",
  intent: null,
  settings: null,
  capture_surface: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  duration_s: 95,
  error: null,
  failed_runs: [],
  fps: null,
  head_version_n: 3,
  width: null,
  height: null,
  original_download_url: null,
  playback_url: null,
  poster_url: null,
};

type Seen = { method: string; path: string; body: unknown };
let seen: Seen[] = [];
let failWrites = false;

function stubApi() {
  seen = [];
  const videos = [
    base,
    { ...base, id: "v2", title: "Onboarding", status: "drafting" as const, head_version_n: null },
    { ...base, id: "v3", title: "Export demo", failed_runs: ["render" as const] },
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      const path = new URL(input.url).pathname.replace(/^\/api/, "");
      const text = input.method === "GET" ? "" : await input.text();
      seen.push({ method: input.method, path, body: text ? JSON.parse(text) : null });
      if (path === "/me")
        return Response.json({
          user: { id: "u1", email: "a@b.co", name: "Ada Lovelace" },
          workspaces: [],
        });
      if (path === "/videos") return Response.json({ items: videos, next_cursor: null });
      const m = /^\/videos\/(v\d)$/.exec(path);
      if (m && failWrites) return Response.json({ code: "x", message: "x" }, { status: 500 });
      if (m && input.method === "PATCH") {
        const v = videos.find((x) => x.id === m[1])!;
        return Response.json({ ...v, ...JSON.parse(text) });
      }
      if (m && input.method === "DELETE") return new Response(null, { status: 204 });
      const retry = /^\/videos\/(v\d)\/retry$/.exec(path);
      if (retry && input.method === "POST") {
        const v = videos.find((x) => x.id === retry[1])!;
        return Response.json({ ...v, failed_runs: [] }, { status: 202 });
      }
      return new Response(null, { status: 404 });
    }),
  );
}

function renderLibrary() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <LibraryScreen />
    </QueryClientProvider>,
  );
}

const writes = () => seen.filter((s) => s.method !== "GET");

describe("LibraryScreen", () => {
  beforeEach(() => {
    failWrites = false;
    stubApi();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("lists cards with status, saved version and a link to the video", async () => {
    renderLibrary();
    const link = await screen.findByRole("link", { name: "Billing demo" });
    expect(link).toHaveAttribute("href", "/videos/v1");
    const card = link.closest("article")!;
    expect(within(card).getByText("Ready")).toBeInTheDocument();
    expect(within(card).getByText(/^v3 · Updated/)).toBeInTheDocument();
    expect(within(card).getByText("1:35")).toBeInTheDocument();
    const other = screen.getByRole("link", { name: "Onboarding" }).closest("article")!;
    expect(within(other).getByText("Drafting")).toBeInTheDocument();
    expect(within(other).queryByText(/^v\d/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /New recording/ })).toHaveAttribute("href", "/record");
  });

  it("renames inline with PATCH /videos/{id}", async () => {
    renderLibrary();
    fireEvent.click(await screen.findByRole("button", { name: "Actions for Billing demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    const input = screen.getByRole("textbox", { name: "Video title" });
    fireEvent.change(input, { target: { value: "Billing walkthrough" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByRole("link", { name: "Billing walkthrough" })).toBeInTheDocument();
    expect(writes()).toEqual([
      { method: "PATCH", path: "/videos/v1", body: { title: "Billing walkthrough" } },
    ]);
  });

  it("Escape cancels a rename without a request", async () => {
    renderLibrary();
    fireEvent.click(await screen.findByRole("button", { name: "Actions for Billing demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    const input = screen.getByRole("textbox", { name: "Video title" });
    fireEvent.change(input, { target: { value: "Something else" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.getByRole("link", { name: "Billing demo" })).toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("deletes after confirming and removes the card", async () => {
    renderLibrary();
    fireEvent.click(await screen.findByRole("button", { name: "Actions for Billing demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete video" }));
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Billing demo" })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("link", { name: "Onboarding" })).toBeInTheDocument();
    expect(writes()).toEqual([{ method: "DELETE", path: "/videos/v1", body: null }]);
  });

  it("keeps the card and says so when the delete fails", async () => {
    failWrites = true;
    renderLibrary();
    fireEvent.click(await screen.findByRole("button", { name: "Actions for Billing demo" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete video" }));
    expect(await screen.findByText("Could not delete this video.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Billing demo" })).toBeInTheDocument();
  });

  it("offers Retry only on a card with a failed run and re-queues it", async () => {
    renderLibrary();
    const card = (await screen.findByRole("link", { name: "Export demo" })).closest("article")!;
    expect(within(card).getByText("An export failed")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Retry / })).toHaveLength(1);
    fireEvent.click(within(card).getByRole("button", { name: "Retry Export demo" }));
    await waitFor(() =>
      expect(within(card).queryByText("An export failed")).not.toBeInTheDocument(),
    );
    expect(writes()).toEqual([{ method: "POST", path: "/videos/v3/retry", body: null }]);
  });
});
