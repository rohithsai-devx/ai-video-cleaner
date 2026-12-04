"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { $api, asSchema } from "@/api/client";
import type { ChatView, EditDocView, ItemKind, Mention, UiFocusData } from "@/api/types";
import { ChatColumn } from "@/features/chat/chat-column";
import { EditorScreen } from "@/features/editor/editor-screen";
import { useEditor } from "@/features/editor/state/editor-store";
import { formatTime, outTimeOf } from "@/features/editor/state/plan-math";
import { draftKey, useDraft, useEditorDoc } from "@/features/editor/state/use-draft";
import { ProcessingScreen } from "@/features/videos/processing-screen";

/** A video opens in the editor once its first draft exists; until then it shows its progress. */
export function VideoRoute({ id }: { id: string }) {
  const video = $api.useQuery("get", "/videos/{video_id}", { params: { path: { video_id: id } } });
  if (video.isPending) return <div className="h-dvh bg-ed-page" aria-busy="true" />;
  if (video.isError || !video.data) {
    return (
      <p role="alert" className="p-8 text-sm text-danger">
        Could not load this video.
      </p>
    );
  }
  const v = asSchema("Video", video.data);
  if (v.status !== "ready") return <ProcessingScreen video={v} />;
  return <EditorScreen videoId={id} chat={() => <EditorChat videoId={id} />} />;
}

/** A doc item in user terms ("Clip 3 · Intro", "Title “Setup”", "Blur 1"), or null when it is gone. */
export function describeItem(doc: EditDocView, kind: ItemKind, id: string): string | null {
  switch (kind) {
    case "clip": {
      const i = doc.clips.findIndex((c) => c.id === id);
      const clip = doc.clips[i];
      return clip ? `Clip ${i + 1}${clip.label ? ` · ${clip.label}` : ""}` : null;
    }
    case "line": {
      const line = doc.lines.find((l) => l.id === id);
      return line ? `Line “${line.text.slice(0, 32)}${line.text.length > 32 ? "…" : ""}”` : null;
    }
    case "zoom": {
      const i = doc.effects.zooms.findIndex((z) => z.id === id);
      return i >= 0 ? `Zoom ${i + 1}` : null;
    }
    case "blur": {
      const i = [...doc.effects.blurs]
        .sort((a, b) => a.src[0] - b.src[0])
        .findIndex((b) => b.id === id);
      return i >= 0 ? `Blur ${i + 1}` : null;
    }
    case "title": {
      const t = doc.effects.title_cards.find((c) => c.id === id);
      return t ? `${t.at === "start" ? "Intro" : "Outro"} title “${t.text}”` : null;
    }
  }
}

const KINDS: ItemKind[] = ["clip", "line", "zoom", "blur", "title"];

/** Changed ids in user terms for the "switched to the draft" notice; unknown ids are counted. */
export function describeChanged(doc: EditDocView | undefined, ids: string[]): string {
  const named: string[] = [];
  let other = 0;
  for (const id of ids) {
    const label = doc
      ? KINDS.map((k) => describeItem(doc, k, id)).find((l): l is string => l !== null)
      : undefined;
    if (label) named.push(label);
    else other += 1;
  }
  const parts = [...named.slice(0, 3)];
  const rest = named.length - parts.length + other;
  if (rest > 0) parts.push(`${rest} more ${rest === 1 ? "change" : "changes"}`);
  return parts.length ? parts.join(", ") : "the draft";
}

/** Wires the chat feature to editor state: mentions and view in; draft changes, focus and clicks out. */
function EditorChat({ videoId }: { videoId: string }) {
  const {
    pendingMentions,
    clearMentions,
    select,
    selection,
    panel,
    view,
    backToDraft,
    notify,
    focus,
    flash,
    playhead,
  } = useEditor();
  const doc = useEditorDoc().data;
  const draft = useDraft().data;
  const qc = useQueryClient();

  const describeMention = useCallback(
    (m: Mention): string => {
      if (m.kind === "range") return `${formatTime(m.src[0])}–${formatTime(m.src[1])} (source)`;
      if (!doc) return m.kind;
      return describeItem(doc.doc, m.kind, m.id) ?? `Removed ${m.kind}`;
    },
    [doc],
  );

  // Chat always edits the draft, so the view it sends describes the draft; none while a version is open.
  const getView = useCallback((): ChatView | null => {
    if (view.kind !== "draft") return null;
    const sel: ChatView["selection"] =
      selection === null
        ? null
        : selection.kind === "range"
          ? { range: selection.out }
          : { kind: selection.kind, ids: [selection.id] };
    return { playhead_out_t: playhead.get().t, selection: sel, panel };
  }, [view.kind, selection, panel, playhead]);

  const describeView = useCallback(
    (v: ChatView): string => {
      const at = `at ${formatTime(v.playhead_out_t)}`;
      const sel = v.selection;
      if (!sel) return at;
      if ("range" in sel)
        return `${at} · ${formatTime(sel.range[0])}–${formatTime(sel.range[1])} selected`;
      const first = sel.ids[0];
      const label = first && draft ? describeItem(draft.doc, sel.kind, first) : null;
      return `${at} · ${label ?? sel.kind} selected`;
    },
    [draft],
  );

  const onUiFocus = useCallback(
    (data: UiFocusData): boolean => focus({ out_t: data.out_t, selection: data.selection }),
    [focus],
  );

  const onMentionClick = useCallback(
    (m: Mention) => {
      if (m.kind === "range") {
        const clip = doc?.plan.units.find((u) => m.src[0] >= u.src[0] && m.src[0] < u.src[1]);
        const t = clip && doc ? outTimeOf(doc.plan, clip.clip_id, m.src[0]) : null;
        if (t !== null) playhead.seek(t);
        return;
      }
      select({ kind: m.kind, id: m.id });
    },
    [doc, playhead, select],
  );

  const mentionOptions = useCallback((): { mention: Mention; label: string }[] => {
    if (!doc) return [];
    const items: Mention[] = [
      ...doc.doc.clips.map((c) => ({ kind: "clip" as const, id: c.id })),
      ...doc.doc.lines.map((l) => ({ kind: "line" as const, id: l.id })),
      ...doc.doc.effects.zooms.map((z) => ({ kind: "zoom" as const, id: z.id })),
      ...doc.doc.effects.blurs.map((b) => ({ kind: "blur" as const, id: b.id })),
      ...doc.doc.effects.title_cards.map((t) => ({ kind: "title" as const, id: t.id })),
    ];
    return items.map((mention) => ({ mention, label: describeMention(mention) }));
  }, [doc, describeMention]);

  const onDraftChange = useCallback(
    (changed: string[]) => {
      void (async () => {
        await qc.invalidateQueries({ queryKey: draftKey(videoId) });
        if (view.kind === "version") {
          // Chat edits the draft: leave the read-only version so the user sees the agent's change.
          const fresh = qc.getQueryData<{ doc: EditDocView }>(draftKey(videoId));
          backToDraft();
          notify(
            `Switched to the draft: the agent changed ${describeChanged(fresh?.doc, changed)}.`,
          );
        }
        flash(changed);
      })();
    },
    [qc, videoId, flash, view.kind, backToDraft, notify],
  );

  return (
    <ChatColumn
      videoId={videoId}
      pendingMentions={pendingMentions}
      onMentionsTaken={clearMentions}
      describeMention={describeMention}
      mentionOptions={mentionOptions}
      onMentionClick={onMentionClick}
      onDraftChange={onDraftChange}
      getView={getView}
      describeView={describeView}
      onUiFocus={onUiFocus}
    />
  );
}
