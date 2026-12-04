"use client";

import { ChatCircleDots, CircleNotch, Plus, Trash, Warning } from "@phosphor-icons/react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { $api } from "@/api/client";
import type { EditDocView, LineView, PlaybackPlan } from "@/api/types";
import { cx } from "@/ui/cx";
import { EdButton, IconButton } from "../chrome";
import { useEditor } from "../state/editor-store";
import { formatTime } from "../state/plan-math";
import { useApplyOps, useEditorDoc } from "../state/use-draft";
import { ClipName } from "./clip-name";
import {
  clipName,
  groupLines,
  MAX_LINE_CHARS,
  nextLineOffset,
  voiceWps,
  type LineGroup,
} from "./panel-logic";
import { PanelNote } from "./panel-ui";

const MODE_NOTE: Record<EditDocView["voice"]["mode"], string> = {
  ai: "What the voiceover says. Edit a line, or ask the agent to rewrite it.",
  original:
    "Voice is set to original audio, so these lines are not spoken: the recording's own sound plays instead.",
  none: "There is no voiceover, so these lines are shown as captions only.",
};

/** Script panel (design §7, D3): the narration lines, grouped under their clip in output order. */
export function ScriptPanel() {
  const { data } = useEditorDoc();
  const voices = $api.useQuery("get", "/voices");
  if (!data) return null;
  const { doc, plan, readOnly } = data;
  const groups = groupLines(doc, plan);
  const wps = voiceWps(voices.data, doc.voice.voice_id);
  return (
    <div>
      <PanelNote className="mb-3">{MODE_NOTE[doc.voice.mode]}</PanelNote>
      {groups.map((g) => (
        <ClipGroup
          key={g.clip.id}
          group={g}
          plan={plan}
          wps={wps}
          aiVoice={doc.voice.mode === "ai"}
          readOnly={readOnly}
        />
      ))}
      {groups.length === 0 ? <PanelNote>This edit has no clips yet.</PanelNote> : null}
    </div>
  );
}

function ClipGroup({
  group,
  plan,
  wps,
  aiVoice,
  readOnly,
}: {
  group: LineGroup;
  plan: PlaybackPlan;
  wps: number | null;
  aiVoice: boolean;
  readOnly: boolean;
}) {
  const { apply, pending } = useApplyOps();
  const [adding, setAdding] = useState(false);
  const { clip, unit, lines, n } = group;
  const hold = unit?.hold_s ?? 0;

  return (
    <section aria-label={`Clip ${n}: ${clipName(clip, n)}`} className="mb-4">
      <div className="mb-1.5 flex items-center justify-between gap-2 font-mono text-[10.5px] text-ed-dim">
        <ClipName clip={clip} n={n} readOnly={readOnly} />
        <span className="shrink-0">{unit ? formatTime(unit.out_start, true) : ""}</span>
      </div>
      {lines.map((line) => (
        <LineCard key={line.id} line={line} plan={plan} aiVoice={aiVoice} readOnly={readOnly} />
      ))}
      {hold > 0 ? (
        <p className="m-0 mb-2 flex items-center gap-1.5 text-[11.5px] text-ed-warn">
          <Warning size={13} aria-hidden="true" />
          Held {hold.toFixed(1)}s — the line runs past its clip
        </p>
      ) : null}
      {adding ? (
        <LineEditor
          initial=""
          label={`New line for clip ${n}`}
          autoFocus
          readOnly={false}
          onCommit={async (text) => {
            setAdding(false);
            if (text)
              await apply([
                {
                  op: "line.add",
                  clip_id: clip.id,
                  offset: nextLineOffset(group, plan, wps),
                  text,
                },
              ]);
          }}
          onCancel={() => setAdding(false)}
        />
      ) : readOnly ? null : (
        <EdButton
          className="h-7 border-dashed text-ed-muted"
          disabled={pending}
          onClick={() => setAdding(true)}
        >
          <Plus size={12} aria-hidden="true" /> Add line
        </EdButton>
      )}
    </section>
  );
}

function LineCard({
  line,
  plan,
  aiVoice,
  readOnly,
}: {
  line: LineView;
  plan: PlaybackPlan;
  aiVoice: boolean;
  readOnly: boolean;
}) {
  const { selection, select, flashed, askAbout, playhead } = useEditor();
  const { apply, pending } = useApplyOps();
  const ref = useRef<HTMLDivElement>(null);
  const selected =
    (selection?.kind === "line" && selection.id === line.id) ||
    (selection?.kind === "clip" && selection.id === line.clip_id);

  useEffect(() => {
    if (selected) ref.current?.scrollIntoView?.({ block: "nearest" });
  }, [selected]);

  const focus = () => {
    if (selection?.kind === "line" && selection.id === line.id) return;
    select({ kind: "line", id: line.id });
    const at = plan.lines.find((l) => l.line_id === line.id)?.out_start;
    if (at != null) playhead.seek(at);
  };

  return (
    <div
      ref={ref}
      data-line-id={line.id}
      data-selected={selected || undefined}
      className={cx(
        "mb-2 rounded-[10px] border bg-ed-raised p-2.5 transition-colors duration-700",
        selected ? "border-ed-accent" : "border-ed-line hover:border-ed-line2",
        flashed.has(line.id) && "bg-ed-accent/20",
      )}
    >
      <div className="mb-1 flex items-center justify-between gap-2 font-mono text-[10.5px] text-ed-dim">
        <AudioStatus line={line} show={aiVoice} />
        <span className="flex items-center">
          <IconButton
            label="Ask about this line"
            className="size-6"
            onClick={() => askAbout({ kind: "line", id: line.id })}
          >
            <ChatCircleDots size={13} aria-hidden="true" />
          </IconButton>
          {readOnly ? null : (
            <IconButton
              label="Delete line"
              className="size-6 hover:text-ed-danger"
              disabled={pending}
              onClick={() => apply([{ op: "line.delete", line_id: line.id }])}
            >
              <Trash size={13} aria-hidden="true" />
            </IconButton>
          )}
        </span>
      </div>
      <LineEditor
        initial={line.text}
        label={`Line: ${line.text.slice(0, 40)}`}
        readOnly={readOnly}
        onFocus={focus}
        onCommit={async (text) => {
          if (text && text !== line.text) await apply([{ op: "line.set", line_id: line.id, text }]);
        }}
      />
    </div>
  );
}

function AudioStatus({ line, show }: { line: LineView; show: boolean }) {
  const audio = line.audio;
  if (!show || !audio) return <span />;
  if (audio.status === "pending")
    return (
      <span className="flex items-center gap-1">
        <CircleNotch size={11} className="animate-spin" aria-hidden="true" /> Voicing…
      </span>
    );
  if (audio.status === "failed") return <span className="text-ed-danger">Voice failed</span>;
  return (
    <span className="text-ed-ok">{audio.dur != null ? `${audio.dur.toFixed(1)}s` : "Ready"}</span>
  );
}

/**
 * Line text: commits on blur or ⌘/Ctrl+Enter, Escape reverts. Empty text is not committed (delete
 * the line instead). Re-syncs from the doc when the line changes elsewhere (agent, undo).
 */
function LineEditor({
  initial,
  label,
  readOnly,
  autoFocus,
  onFocus,
  onCommit,
  onCancel,
}: {
  initial: string;
  label: string;
  readOnly: boolean;
  autoFocus?: boolean;
  onFocus?: () => void;
  onCommit: (text: string) => void | Promise<void>;
  onCancel?: () => void;
}) {
  const [text, setText] = useState(initial);
  const [base, setBase] = useState(initial);
  if (base !== initial) {
    setBase(initial);
    setText(initial);
  }
  const area = useRef<HTMLTextAreaElement>(null);
  const reverting = useRef(false);

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      area.current?.blur();
    } else if (e.key === "Escape") {
      e.preventDefault();
      reverting.current = true;
      setText(initial);
      area.current?.blur();
    }
  };

  return (
    <div>
      <textarea
        ref={area}
        aria-label={label}
        value={text}
        readOnly={readOnly}
        autoFocus={autoFocus}
        maxLength={MAX_LINE_CHARS}
        rows={Math.max(2, Math.ceil(text.length / 38))}
        onFocus={onFocus}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        onBlur={() => {
          if (reverting.current) {
            reverting.current = false;
            setText(initial);
            onCancel?.();
            return;
          }
          const next = text.trim();
          if (!next) setText(initial);
          void onCommit(next);
        }}
        className="block w-full resize-none rounded-md bg-transparent text-[13px] leading-[1.45] text-ed-text outline-none placeholder:text-ed-dim focus-visible:ring-1 focus-visible:ring-ed-accent/60"
        placeholder="What the voiceover says here…"
      />
      {text.length > MAX_LINE_CHARS - 100 ? (
        <div
          className={cx(
            "text-right font-mono text-[10.5px]",
            text.length >= MAX_LINE_CHARS ? "text-ed-warn" : "text-ed-dim",
          )}
        >
          {text.length}/{MAX_LINE_CHARS}
        </div>
      ) : null}
    </div>
  );
}
