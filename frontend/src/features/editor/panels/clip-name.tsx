"use client";

import { PencilSimple } from "@phosphor-icons/react";
import { useRef, useState } from "react";
import type { Clip } from "@/api/types";
import { IconButton } from "../chrome";
import { useApplyOps } from "../state/use-draft";
import { clipName, MAX_CLIP_LABEL } from "./panel-logic";

/**
 * A clip's name with a Rename action. The inline input commits one clip.rename on Enter or blur,
 * Escape cancels, and an empty name clears the label (the clip then shows as "Clip N").
 */
export function ClipName({
  clip,
  n,
  readOnly,
  className,
}: {
  clip: Pick<Clip, "id" | "label">;
  n: number;
  readOnly: boolean;
  className?: string;
}) {
  const { apply, pending } = useApplyOps();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(clip.label);
  // Enter, Escape and blur can all fire for one edit; only the first one counts.
  const done = useRef(false);

  const start = () => {
    done.current = false;
    setText(clip.label);
    setEditing(true);
  };

  const finish = (commit: boolean) => {
    if (done.current) return;
    done.current = true;
    setEditing(false);
    const label = text.trim();
    if (commit && label !== clip.label)
      void apply([{ op: "clip.rename", clip_id: clip.id, label }]);
  };

  if (editing)
    return (
      <input
        type="text"
        aria-label={`Name for clip ${n}`}
        autoFocus
        value={text}
        maxLength={MAX_CLIP_LABEL}
        placeholder={`Clip ${n}`}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => finish(true)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            finish(true);
          } else if (e.key === "Escape") {
            e.preventDefault();
            finish(false);
          }
        }}
        className="h-6 min-w-0 flex-1 rounded-md border border-ed-line2 bg-ed-panel px-1.5 font-sans text-[12px] text-ed-text outline-none placeholder:text-ed-dim focus-visible:border-ed-accent"
      />
    );

  return (
    <span className={className ?? "flex min-w-0 items-center gap-1"}>
      <span className="truncate">
        {n} · {clipName(clip, n)}
      </span>
      {readOnly ? null : (
        <IconButton
          label={`Rename clip ${n}`}
          className="size-5 shrink-0"
          disabled={pending}
          onClick={start}
        >
          <PencilSimple size={11} aria-hidden="true" />
        </IconButton>
      )}
    </span>
  );
}
