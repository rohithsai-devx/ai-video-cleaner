// Test-only helpers for the versions and publish components: a fake API behind a stubbed fetch,
// and a render wrapper with a fresh QueryClient and EditorProvider.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { useEffect, type ReactNode } from "react";
import { vi } from "vitest";
import type { DraftView, VersionListItem } from "@/api/types";
import { EditorProvider, useEditor, type ViewMode } from "../state/editor-store";

export type Call = { method: string; path: string; body: unknown };
export type Reply = { status?: number; body?: unknown };
export type Handler = (call: Call, calls: Call[]) => Reply | undefined;

const json = (body: unknown, status = 200) =>
  new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

/** Stubs fetch; `handler` answers each call (return undefined for a 404). Returns the call log. */
export function fakeApi(handler: Handler): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      const url = new URL(input.url);
      const text = input.method === "GET" ? "" : await input.text();
      const call: Call = {
        method: input.method,
        path: url.pathname.replace(/^\/api/, ""),
        body: text ? JSON.parse(text) : undefined,
      };
      calls.push(call);
      const reply = handler(call, calls);
      if (!reply) return json({ code: "not_found", message: "Not found" }, 404);
      return json(reply.body, reply.status ?? 200);
    }),
  );
  return calls;
}

export function summary(over: Partial<VersionListItem["summary"]> = {}) {
  return {
    captions_changed: false,
    clips_added: 0,
    clips_removed: 0,
    effects_changed: false,
    length_delta_s: 0,
    lines_edited: 0,
    voice_changed: false,
    ...over,
  };
}

export function version(
  n: number,
  parent: number | null,
  over: Partial<VersionListItem> = {},
): VersionListItem {
  return {
    id: `ver-${n}`,
    n,
    parent_id: parent === null ? null : `ver-${parent}`,
    name: `Name ${n}`,
    author: n === 1 ? "agent" : "user",
    created_at: new Date(Date.UTC(2026, 11, 1, 10, n)).toISOString(),
    summary: summary(),
    ...over,
  };
}

export function draftView(over: Partial<DraftView> = {}): DraftView {
  return {
    rev: 7,
    base_version_id: "ver-2",
    dirty: false,
    can_undo: false,
    can_redo: false,
    issues: [],
    doc: {
      schema: 1,
      clips: [],
      lines: [],
      voice: { mode: "ai", voice_id: "coral" },
      captions: { enabled: true, style: "box", position: "bottom" },
      audio: { source_gain_db: 0, narration_gain_db: 0, normalize: false },
      effects: {
        blurs: [],
        crop: null,
        zooms: [],
        title_cards: [],
        cursor: { highlight: false, smooth: false },
        background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
      },
    } as DraftView["doc"],
    playback: {} as DraftView["playback"],
    media: {} as DraftView["media"],
    ...over,
  };
}

function ViewSetter({ view }: { view: ViewMode }) {
  const { openVersion } = useEditor();
  useEffect(() => {
    if (view.kind === "version") openVersion(view.versionId);
  }, [view, openVersion]);
  return null;
}

/** Exposes the editor's view and toasts to tests through data attributes. */
function Probe() {
  const { view, toasts } = useEditor();
  return (
    <output
      data-testid="probe"
      data-view={view.kind === "version" ? view.versionId : "draft"}
      data-toasts={toasts.map((t) => t.text).join("|")}
    />
  );
}

export function renderEditor(ui: ReactNode, view: ViewMode = { kind: "draft" }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <EditorProvider videoId="vid">
        <ViewSetter view={view} />
        <Probe />
        {ui}
      </EditorProvider>
    </QueryClientProvider>,
  );
}
