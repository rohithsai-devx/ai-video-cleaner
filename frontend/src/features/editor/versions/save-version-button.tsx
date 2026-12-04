"use client";

import { FloppyDisk } from "@phosphor-icons/react";
import { useEffect, useId, useRef, useState } from "react";
import { EdButton } from "../chrome";
import { useEditor } from "../state/editor-store";
import { useDraft, useSaveVersion, useVersions } from "../state/use-draft";
import { nextVersionName, VERSION_NAME_MAX, validVersionName } from "./version-tree";

/** Save version (design §10): commits the draft's edit (no render). Enabled when the draft is dirty. */
export function SaveVersionButton() {
  const { view } = useEditor();
  const draft = useDraft();
  const versions = useVersions();
  const save = useSaveVersion();
  const [open, setOpen] = useState(false);
  const [typed, setName] = useState<string | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const name = typed ?? nextVersionName(versions.data);
  const enabled = view.kind === "draft" && Boolean(draft.data?.dirty);

  // Saving elsewhere (chat, restore) can clean the draft while the popover is open.
  const shown = open && (enabled || save.isPending);

  useEffect(() => {
    if (!shown) return;
    function onDown(e: MouseEvent) {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [shown]);

  function close() {
    setOpen(false);
    wrap.current?.querySelector("button")?.focus();
  }

  function submit() {
    const valid = validVersionName(name);
    if (!valid || save.isPending) return;
    save.mutate(valid, { onSuccess: close });
  }

  const valid = validVersionName(name) !== null;

  return (
    <div ref={wrap} className="relative">
      <EdButton
        disabled={!enabled}
        aria-expanded={shown}
        aria-haspopup="dialog"
        onClick={() => {
          setName(null);
          setOpen((o) => !o);
        }}
      >
        <FloppyDisk size={14} aria-hidden="true" />
        Save version
      </EdButton>
      {shown ? (
        <div
          role="dialog"
          aria-labelledby={titleId}
          className="absolute right-0 top-[38px] z-50 w-[280px] rounded-xl border border-ed-line2 bg-ed-raised p-3 shadow-2xl"
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              close();
            }
          }}
        >
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
          >
            <label id={titleId} htmlFor={`${titleId}-name`} className="font-semibold">
              Save version
            </label>
            <p className="m-0 mt-0.5 text-[11.5px] text-ed-dim">
              Saves the edit only. Nothing is rendered until you export or share.
            </p>
            <input
              id={`${titleId}-name`}
              autoFocus
              value={name}
              maxLength={VERSION_NAME_MAX}
              onChange={(e) => setName(e.target.value)}
              onFocus={(e) => e.currentTarget.select()}
              className="mt-2.5 h-9 w-full rounded-lg border border-ed-line2 bg-ed-panel px-2.5 text-ed-text outline-none focus:border-ed-accent"
            />
            <div className="mt-3 flex justify-end gap-2">
              <EdButton onClick={close}>Cancel</EdButton>
              <EdButton type="submit" tone="primary" disabled={!valid || save.isPending}>
                {save.isPending ? "Saving…" : "Save"}
              </EdButton>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}
