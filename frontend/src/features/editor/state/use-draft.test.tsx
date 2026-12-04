import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DraftView, Issue } from "@/api/types";
import { useUiState } from "../issues/ui-state";
import { EditorProvider, useEditor } from "./editor-store";
import { draftKey, useApplyOps, useEditorDoc, useHistory } from "./use-draft";

function draft(rev: number, over: Partial<DraftView> = {}): DraftView {
  return {
    rev,
    base_version_id: "v1",
    dirty: false,
    can_undo: false,
    can_redo: false,
    doc: {
      schema: 1,
      clips: [
        { id: "c1", src: [0, 5], speed: 1, freeze_s: 0, label: "" },
        { id: "c2", src: [5, 9], speed: 1, freeze_s: 0, label: "" },
      ],
      lines: [{ id: "l1", clip_id: "c1", offset: 0, text: "Open the settings page", audio: null }],
      voice: { mode: "ai", voice_id: "coral" },
      captions: { enabled: true, style: "box", position: "bottom" },
      audio: { narration_gain_db: 0, normalize: true, source_gain_db: 0 },
      effects: {
        zooms: [],
        blurs: [],
        crop: null,
        title_cards: [],
        cursor: { highlight: false, smooth: false },
        background: { enabled: false, fill: "#1b1e24", padding: 0.06, radius: 12 },
      },
    },
    playback: {} as DraftView["playback"],
    media: {} as DraftView["media"],
    issues: [],
    ...over,
  };
}

const overrun: Issue = {
  rule: "line_overrun",
  severity: "warning",
  message: "Line 1 runs past clip 1: shorten the line or slow clip 1",
  ids: ["l1", "c1"],
  src: null,
  out: [0, 5],
  fix: null,
};

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function patched(rev: number, over: Record<string, unknown> = {}) {
  return {
    rev,
    dry_run: false,
    doc: draft(rev).doc,
    playback: { duration: rev },
    changed: ["c1"],
    created: [],
    issues: { introduced: [], existing: [] },
    ...over,
  };
}

type Patch = { base_rev: number; dry_run: boolean; ops: unknown[] };

/** A stubbed API. `onPatch` answers each PATCH; GET returns `state.draft`. */
function stubApi(state: { draft: DraftView }, onPatch: (body: Patch) => Response) {
  const patches: Patch[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      if (input.method === "GET") return json(state.draft);
      const body = (await input.json()) as Patch;
      if (new URL(input.url).pathname.endsWith("/undo")) {
        return json(
          { code: "stale_rev", message: "stale", rev: 9, conflicts: [], draft: draft(9) },
          409,
        );
      }
      patches.push(body);
      return onPatch(body);
    }),
  );
  return patches;
}

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <EditorProvider videoId="vid">{children}</EditorProvider>
    </QueryClientProvider>
  );
  const hook = renderHook(
    () => ({
      ops: useApplyOps(),
      doc: useEditorDoc(),
      editor: useEditor(),
      ui: useUiState()[0],
      history: useHistory(),
    }),
    { wrapper },
  );
  return { ...hook, client };
}

const del = [{ op: "clip.delete" as const, clip_id: "c1" }];

afterEach(() => vi.unstubAllGlobals());

describe("useApplyOps", () => {
  it("silently re-sends on the new rev when the newer write touched other items", async () => {
    const state = { draft: draft(1) };
    const patches = stubApi(state, (body) =>
      body.base_rev === 3
        ? json(patched(4))
        : json(
            { code: "stale_rev", message: "stale", rev: 3, conflicts: [], draft: draft(3) },
            409,
          ),
    );
    const { result } = setup();
    await waitFor(() => expect(result.current.doc.data?.draft?.rev).toBe(1));

    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.ops.apply(del);
    });
    expect(outcome).toMatchObject({ ok: true, dryRun: false, changed: ["c1"] });
    expect(patches.map((p) => p.base_rev)).toEqual([1, 3]);
    expect(result.current.ui.conflict).toBeNull();
    expect(result.current.editor.flashed.has("c1")).toBe(true);
  });

  it("raises a conflict notice when the same item changed, and 'apply mine' re-sends on the latest rev", async () => {
    const state = { draft: draft(1) };
    const patches = stubApi(state, (body) =>
      body.base_rev === 5
        ? json(patched(6))
        : json(
            {
              code: "stale_rev",
              message: "stale",
              rev: 5,
              conflicts: [{ id: "c1", fields: ["speed"] }, { id: "l1" }, { id: "clip_order" }],
              draft: draft(5),
            },
            409,
          ),
    );
    const { result, client } = setup();
    await waitFor(() => expect(result.current.doc.data?.draft?.rev).toBe(1));

    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.ops.apply(del);
    });
    expect(outcome).toMatchObject({ ok: false, conflicts: [{ id: "c1" }, { id: "l1" }, {}] });
    expect(patches.map((p) => p.base_rev)).toEqual([1]); // not re-sent
    expect(client.getQueryData<DraftView>(draftKey("vid"))?.rev).toBe(5);
    const notice = result.current.ui.conflict;
    expect(notice?.text).toBe(
      'Clip 1, Line "Open the settings page" and clip order changed while you were editing; your change was not applied.',
    );
    expect(result.current.editor.flashed.has("l1")).toBe(true);
    expect(result.current.editor.toasts).toEqual([]);

    // "Apply mine on top": the same ops on the rev the 409 carried.
    await act(async () => {
      outcome = await result.current.ops.apply(notice!.ops);
    });
    expect(outcome).toMatchObject({ ok: true });
    expect(patches.map((p) => p.base_rev)).toEqual([1, 5]);
    expect(patches[1].ops).toEqual(del);
  });

  it("writes rev, doc, plan and issues from the result and announces introduced issues", async () => {
    const state = { draft: draft(1) };
    stubApi(state, () => {
      state.draft = draft(2, { issues: [overrun], dirty: true });
      return json(patched(2, { issues: { introduced: [overrun], existing: [] } }));
    });
    const { result, client } = setup();
    await waitFor(() => expect(result.current.doc.data?.draft?.rev).toBe(1));
    await act(async () => {
      await result.current.ops.apply(del);
    });
    const cached = client.getQueryData<DraftView>(draftKey("vid"));
    expect(cached?.rev).toBe(2);
    expect(cached?.issues).toEqual([overrun]);
    expect(cached?.dirty).toBe(true);
    expect(result.current.ui.introduced?.count).toBe(1);
  });

  it("a dry run sends dry_run and leaves the cache, flashes and notices alone", async () => {
    const state = { draft: draft(1) };
    const patches = stubApi(state, () =>
      json(
        patched(1, {
          dry_run: true,
          changed: ["c2"],
          issues: { introduced: [overrun], existing: [] },
        }),
      ),
    );
    const { result, client } = setup();
    await waitFor(() => expect(result.current.doc.data?.draft?.rev).toBe(1));
    const before = client.getQueryData<DraftView>(draftKey("vid"));

    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.ops.apply(del, { dryRun: true });
    });
    expect(outcome).toMatchObject({ ok: true, dryRun: true, changed: ["c2"] });
    expect(patches[0]).toMatchObject({ base_rev: 1, dry_run: true });
    expect(client.getQueryData<DraftView>(draftKey("vid"))).toBe(before);
    expect(result.current.editor.flashed.size).toBe(0);
    expect(result.current.ui.introduced).toBeNull();
  });

  it("refuses to edit an opened version and surfaces invalid ops", async () => {
    stubApi({ draft: draft(1) }, () =>
      json({ code: "invalid_op", index: 0, message: "speed must be 0.5-4" }, 422),
    );
    const { result } = setup();
    await waitFor(() => expect(result.current.doc.data).not.toBeNull());

    let outcome: unknown;
    await act(async () => {
      outcome = await result.current.ops.apply(del);
    });
    expect(outcome).toEqual({ ok: false, message: "speed must be 0.5-4" });
    expect(result.current.editor.toasts.at(-1)?.text).toBe("speed must be 0.5-4");

    act(() => result.current.editor.openVersion("v1"));
    await act(async () => {
      outcome = await result.current.ops.apply(del);
    });
    expect(outcome).toEqual({ ok: false, message: "This version is read-only." });
  });
});

describe("useHistory", () => {
  it("takes the draft from a 409 on undo", async () => {
    stubApi({ draft: draft(1, { can_undo: true }) }, () => json({}));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.doc.data?.draft?.rev).toBe(1));
    act(() => result.current.history.undo());
    await waitFor(() => expect(client.getQueryData<DraftView>(draftKey("vid"))?.rev).toBe(9));
  });
});
