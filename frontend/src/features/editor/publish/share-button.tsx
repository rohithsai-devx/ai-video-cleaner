"use client";

import { ArrowSquareOut, Copy, Link as LinkIcon } from "@phosphor-icons/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { $api, fetchClient } from "@/api/client";
import type { ShareLink } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdButton, IconButton } from "../chrome";
import { useEditor } from "../state/editor-store";
import { errorMessage } from "../state/use-draft";
import { Modal, VersionPicker } from "./modal";
import { shareVersionLabel } from "./publish-options";
import { usePublishVersion } from "./use-publish-version";

type Kind = ShareLink["kind"];

const KINDS: { value: Kind; label: string; hint: string }[] = [
  { value: "cleaned", label: "Edited video", hint: "A version of your edit" },
  { value: "raw", label: "Original recording", hint: "Exactly as recorded" },
];

/** Share links (design §10): an edited version or the original recording, anyone with the link. */
export function ShareButton() {
  const { videoId, notify } = useEditor();
  const qc = useQueryClient();
  const picker = usePublishVersion();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<Kind>("cleaned");
  const [choice, setChoice] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);

  const sharesKey = { params: { path: { video_id: videoId } } };
  const shares = $api.useQuery("get", "/videos/{video_id}/shares", sharesKey, { enabled: open });
  const picked = choice ?? picker.selected;

  async function create() {
    setCreating(true);
    setError(null);
    try {
      const version_id = kind === "cleaned" ? await picker.resolve(picked) : null;
      const res = await fetchClient.POST("/videos/{video_id}/shares", {
        params: { path: { video_id: videoId } },
        body: { kind, version_id, visibility: "link", expires_at: null },
      });
      if (!res.data) throw new Error(errorMessage(res.error, "Could not create the link."));
      setCreated(res.data.url);
      setChoice(null);
      await qc.invalidateQueries({ queryKey: ["get", "/videos/{video_id}/shares", sharesKey] });
    } catch (e) {
      setError(errorMessage(e, "Could not create the link."));
    } finally {
      setCreating(false);
    }
  }

  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      notify("Link copied", "success");
    } catch {
      notify("Could not copy. Select the link and copy it.", "error");
    }
  }

  const busy = creating || picker.saving;
  const list = shares.data ?? [];

  return (
    <>
      <EdButton
        onClick={() => {
          setChoice(null);
          setCreated(null);
          setError(null);
          setOpen(true);
        }}
      >
        <LinkIcon size={14} aria-hidden="true" />
        Share
      </EdButton>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Share"
        description="Anyone with the link can watch. An edited video is rendered once, then the link plays it."
        width={480}
        footer={<EdButton onClick={() => setOpen(false)}>Done</EdButton>}
      >
        <fieldset className="mt-4 border-0 p-0">
          <legend className="mb-1.5 p-0 text-[11.5px] font-medium text-ed-muted">Share</legend>
          <div className="grid grid-cols-2 gap-2">
            {KINDS.map((k) => (
              <label
                key={k.value}
                className={cx(
                  "flex cursor-pointer flex-col rounded-lg border px-3 py-2 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ed-accent",
                  kind === k.value
                    ? "border-ed-accent bg-ed-accent/10"
                    : "border-ed-line2 bg-ed-panel hover:bg-ed-hover",
                )}
              >
                <input
                  type="radio"
                  name="share-kind"
                  value={k.value}
                  checked={kind === k.value}
                  disabled={busy}
                  onChange={() => setKind(k.value)}
                  className="sr-only"
                />
                <span className="font-medium">{k.label}</span>
                <span className="text-[11.5px] text-ed-dim">{k.hint}</span>
              </label>
            ))}
          </div>
        </fieldset>
        {kind === "cleaned" ? (
          <VersionPicker
            value={picked}
            options={picker.options}
            onChange={setChoice}
            disabled={busy || picker.loading}
          />
        ) : null}
        <div className="mt-4 flex justify-end">
          <EdButton
            tone="primary"
            disabled={busy || (kind === "cleaned" && (picker.loading || !picked))}
            onClick={() => void create()}
          >
            {busy ? "Creating…" : "Create link"}
          </EdButton>
        </div>
        {error ? (
          <p role="alert" className="m-0 mt-3 text-[12.5px] text-ed-danger">
            {error}
          </p>
        ) : null}
        {created ? (
          <div className="mt-4 flex items-center gap-1.5">
            <input
              aria-label="New share link"
              readOnly
              value={created}
              onFocus={(e) => e.currentTarget.select()}
              className="h-9 min-w-0 flex-1 rounded-lg border border-ed-line2 bg-ed-panel px-2.5 text-ed-text outline-none focus:border-ed-accent"
            />
            <EdButton tone="primary" onClick={() => void copy(created)}>
              <Copy size={14} aria-hidden="true" />
              Copy
            </EdButton>
            <a
              href={created}
              target="_blank"
              rel="noreferrer"
              aria-label="Open link in a new tab"
              title="Open link in a new tab"
              className="inline-flex size-[30px] items-center justify-center rounded-lg text-ed-muted hover:bg-ed-hover hover:text-ed-text"
            >
              <ArrowSquareOut size={16} aria-hidden="true" />
            </a>
          </div>
        ) : null}

        <h3 className="m-0 mt-5 font-sans text-[11.5px] font-semibold uppercase tracking-[0.08em] text-ed-dim">
          Links
        </h3>
        {shares.isPending ? (
          <p className="m-0 mt-2 text-ed-dim">Loading…</p>
        ) : shares.isError ? (
          <p className="m-0 mt-2 text-ed-danger">Could not load links.</p>
        ) : list.length === 0 ? (
          <p className="m-0 mt-2 text-ed-dim">No links yet.</p>
        ) : (
          <ul aria-label="Share links" className="m-0 mt-2 flex list-none flex-col gap-1 p-0">
            {list.map((s) => (
              <li
                key={s.slug}
                className="flex items-center gap-2 rounded-lg border border-ed-line px-2.5 py-1.5"
              >
                <div className="min-w-0 flex-1">
                  <div className="truncate">{shareVersionLabel(s, picker.versions)}</div>
                  <div className="text-[11.5px] text-ed-dim">
                    {new Date(s.created_at).toLocaleDateString(undefined, {
                      month: "short",
                      day: "numeric",
                      year: "numeric",
                    })}
                  </div>
                </div>
                <IconButton label="Copy link" onClick={() => void copy(s.url)}>
                  <Copy size={15} aria-hidden="true" />
                </IconButton>
                <a
                  href={s.url}
                  target="_blank"
                  rel="noreferrer"
                  aria-label="Open in a new tab"
                  title="Open in a new tab"
                  className="inline-flex size-[30px] items-center justify-center rounded-lg text-ed-muted hover:bg-ed-hover hover:text-ed-text"
                >
                  <ArrowSquareOut size={15} aria-hidden="true" />
                </a>
              </li>
            ))}
          </ul>
        )}
      </Modal>
    </>
  );
}
