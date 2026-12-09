"use client";

import {
  ArrowsClockwise,
  CaretRight,
  CheckCircle,
  CircleNotch,
  Crosshair,
  Eye,
  Lightbulb,
  MinusCircle,
  PencilSimple,
  Warning,
  XCircle,
} from "@phosphor-icons/react";
import { useState } from "react";
import type { Mention, UiFocusData } from "@/api/types";
import { cx } from "@/ui/cx";
import type { ChatItem, SentView, Step } from "./chat-log";
import { describeOp, formatSeconds, opMention } from "./describe-op";
import { RichText } from "./rich-text";

type Props = {
  items: ChatItem[];
  describeMention: (m: Mention) => string;
  onMentionClick: (m: Mention) => void;
  /** Re-send the last user message; null while a turn runs (or there is nothing to retry). */
  onRetry: (() => void) | null;
  /** Context chip text for a user message that carried the editor view. */
  describeView: (view: SentView) => string;
  /** "Show me" on a ui_focus line: point the editor there again. */
  onShowFocus: ((key: string, focus: UiFocusData) => void) | null;
  /** ui_focus lines whose last attempt did not move the editor (the video was playing). */
  focusBlocked: ReadonlySet<string>;
};

export function ChatMessages({ items, ...rest }: Props) {
  return (
    <>
      {items.map((item) => (
        // data-chat-item is how the scroller finds rows; it never re-renders them.
        <div key={item.key} data-chat-item={item.key} className="flex flex-col">
          <ChatItemView item={item} {...rest} />
        </div>
      ))}
    </>
  );
}

/** The live row at the end of a running turn: what the agent is doing, with a quiet animation. */
export function WorkingRow({ label }: { label: string }) {
  return (
    <div
      data-chat-item="working"
      className="flex h-5 items-center gap-2 text-[12px] text-ed-muted motion-safe:animate-[fade-in_160ms_ease-out]"
    >
      <span aria-hidden="true" className="flex gap-[3px]">
        {[0, 1, 2].map((i) => (
          <span
            key={i}
            style={{ animationDelay: `${i * 160}ms` }}
            className="size-[5px] rounded-full bg-ed-accent2 motion-safe:animate-pulse"
          />
        ))}
      </span>
      <span className="min-w-0 truncate">{label}</span>
    </div>
  );
}

function ChatItemView({
  item,
  describeMention,
  onMentionClick,
  onRetry,
  describeView,
  onShowFocus,
  focusBlocked,
}: Omit<Props, "items"> & { item: ChatItem }) {
  switch (item.kind) {
    case "user":
      return (
        <div className="max-w-[85%] self-end rounded-[12px_12px_4px_12px] border border-ed-line2 bg-ed-raised px-3 py-2">
          {item.steer || item.mentions.length ? (
            <div className="mb-1 flex flex-wrap gap-1">
              {item.steer ? (
                <span className="rounded bg-ed-warn/15 px-1.5 text-[11px] font-medium text-ed-warn">
                  Steer
                </span>
              ) : null}
              {item.mentions.map((m, i) => (
                <MentionChip key={i} label={describeMention(m)} onClick={() => onMentionClick(m)} />
              ))}
            </div>
          ) : null}
          <p className="whitespace-pre-wrap break-words">{item.text}</p>
          {item.view ? (
            <p className="mt-1 truncate text-[11px] text-ed-dim" title="What you were looking at">
              {describeView(item.view)}
            </p>
          ) : null}
        </div>
      );
    case "ui_focus":
      return (
        <div className="text-[12px] text-ed-muted">
          <div className="flex items-center gap-1.5">
            <Crosshair size={13} aria-hidden="true" className="shrink-0 text-ed-accent2" />
            <span className="min-w-0 flex-1 truncate">
              Showing {item.focus.label} · {formatSeconds(item.focus.out_t)}
            </span>
            {onShowFocus ? (
              <button
                type="button"
                onClick={() => onShowFocus(item.key, item.focus)}
                className="shrink-0 rounded-[6px] border border-ed-line2 px-2 py-0.5 text-[11.5px] text-ed-text hover:bg-ed-hover"
              >
                Show me
              </button>
            ) : null}
          </div>
          {focusBlocked.has(item.key) ? (
            <p className="mt-0.5 pl-[19px] text-[11px] text-ed-dim">
              Didn’t move the playhead because the video is playing.
            </p>
          ) : null}
        </div>
      );
    case "thinking":
      return <Thinking summary={item.summary} />;
    case "assistant":
      return (
        <div className="break-words text-[#d8dbe1]">
          <RichText text={item.text} />
          {item.pending ? (
            <span aria-hidden="true" className="animate-pulse text-ed-accent2">
              ▍
            </span>
          ) : null}
        </div>
      );
    case "steps":
      return (
        <ul className="overflow-hidden rounded-[10px] border border-ed-line bg-ed-panel">
          {item.steps.map((s) => (
            <StepRow key={s.key} step={s} />
          ))}
        </ul>
      );
    case "draft_change":
      return (
        <DraftChange
          ops={item.ops}
          changed={item.changed}
          describeMention={describeMention}
          onMentionClick={onMentionClick}
        />
      );
    case "result":
      return (
        <p className="text-[11px] text-ed-dim">
          {item.status === "stopped" ? (
            <span className="mr-1.5 font-medium text-ed-muted">Stopped</span>
          ) : item.status === "failed" ? (
            <span className="mr-1.5 font-medium text-ed-danger">Failed</span>
          ) : null}
          {resultLine(item)}
        </p>
      );
    case "error":
      return (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[10px] border border-ed-danger/40 bg-ed-danger/10 px-3 py-2 text-[12.5px] text-ed-text"
        >
          <Warning size={15} className="mt-0.5 shrink-0 text-ed-danger" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <p className="break-words">{item.message}</p>
            {item.retryable && onRetry ? (
              <button
                type="button"
                onClick={onRetry}
                className="mt-1.5 inline-flex h-[26px] items-center gap-1.5 rounded-[7px] border border-ed-line2 px-2.5 text-[12px] text-ed-muted hover:bg-ed-hover hover:text-ed-text"
              >
                <ArrowsClockwise size={13} aria-hidden="true" />
                Retry
              </button>
            ) : null}
          </div>
        </div>
      );
  }
}

/**
 * "4.2s · $0.0062 · 1.2k tokens". A turn that called the model but saved no usage (turns from before
 * usage was recorded) says so instead of showing a zero it did not cost.
 */
export function resultLine(item: Extract<ChatItem, { kind: "result" }>): string {
  const parts = [`${(item.durationMs / 1000).toFixed(1)}s`];
  if (item.tokens === 0 && item.modelCalled) parts.push("usage not recorded");
  else
    parts.push(
      `$${item.costUsd.toFixed(item.costUsd > 0 && item.costUsd < 0.01 ? 4 : 2)}`,
      `${item.tokens >= 1000 ? `${(item.tokens / 1000).toFixed(1)}k` : item.tokens} tokens`,
    );
  return parts.join(" · ");
}

export function MentionChip({ label, onClick }: { label: string; onClick?: () => void }) {
  const cls =
    "inline-flex max-w-full items-center gap-1 truncate rounded-[5px] bg-ed-accent/15 px-1.5 text-[12px] text-ed-accent2";
  if (!onClick) return <span className={cls}>{label}</span>;
  return (
    <button
      type="button"
      onClick={onClick}
      title={`Select ${label}`}
      className={cx(cls, "hover:bg-ed-accent/25")}
    >
      {label}
    </button>
  );
}

function Thinking({ summary }: { summary: string }) {
  const [open, setOpen] = useState(false);
  const first = summary.split("\n")[0];
  return (
    <div className="text-[12px] text-ed-muted">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-1.5 rounded text-left hover:text-ed-text"
      >
        <CaretRight
          size={11}
          aria-hidden="true"
          className={cx("shrink-0 transition-transform", open && "rotate-90")}
        />
        <Lightbulb size={13} aria-hidden="true" className="shrink-0" />
        <span className={cx("min-w-0", !open && "truncate")}>
          {open ? "Thinking" : `Thought: ${first}`}
        </span>
      </button>
      {open ? (
        <p className="mt-1 whitespace-pre-wrap border-l border-ed-line2 pl-3 text-ed-muted">
          {summary}
        </p>
      ) : null}
    </div>
  );
}

function StepIcon({ status }: { status: Step["status"] }) {
  if (status === "running")
    return (
      <CircleNotch
        size={14}
        className="shrink-0 animate-spin text-ed-accent2"
        aria-label="Running"
      />
    );
  if (status === "ok" || status === "done")
    return <CheckCircle size={14} className="shrink-0 text-ed-ok" aria-label="Done" />;
  if (status === "failed")
    return <XCircle size={14} className="shrink-0 text-ed-danger" aria-label="Failed" />;
  return <MinusCircle size={14} className="shrink-0 text-ed-dim" aria-label="Stopped" />;
}

function StepRow({ step }: { step: Step }) {
  return (
    <li className="border-t border-ed-line px-2.5 py-[7px] text-[12px] text-ed-muted first:border-t-0">
      <div className="flex items-center gap-2">
        <StepIcon status={step.status} />
        {step.kind === "subagent" ? (
          <span className="min-w-0 flex-1">
            <Eye size={12} aria-hidden="true" className="mr-1 inline align-[-1px]" />
            <span className="capitalize">{step.name}</span>: {step.question}
          </span>
        ) : (
          <span className="min-w-0 flex-1 break-words text-ed-text/85">{step.label}</span>
        )}
      </div>
      {step.kind === "tool" && step.summary ? (
        <p
          className={cx(
            "mt-0.5 pl-[22px] text-[11.5px]",
            step.status === "failed" ? "text-ed-danger" : "text-ed-dim",
          )}
        >
          {step.summary}
        </p>
      ) : null}
      {step.kind === "subagent" && step.answer ? (
        <p className="mt-0.5 pl-[22px] text-[11.5px] text-ed-dim">{step.answer}</p>
      ) : null}
      {step.kind === "tool" && step.frames.length ? (
        <div className="mt-1.5 flex flex-wrap gap-1 pl-[22px]">
          {step.frames.map((src) => (
            // Frame stills are signed media URLs; next/image would need their host configured.
            // eslint-disable-next-line @next/next/no-img-element
            <img
              key={src}
              src={src}
              alt=""
              loading="lazy"
              className="h-[30px] w-[52px] rounded border border-white/10 bg-ed-raised object-cover"
            />
          ))}
        </div>
      ) : null}
    </li>
  );
}

function DraftChange({
  ops,
  changed,
  describeMention,
  onMentionClick,
}: {
  ops: Extract<ChatItem, { kind: "draft_change" }>["ops"];
  changed: string[];
  describeMention: (m: Mention) => string;
  onMentionClick: (m: Mention) => void;
}) {
  const n = changed.length || ops.length;
  return (
    <div className="rounded-[10px] border border-ed-line bg-ed-panel text-[12px]">
      <p className="flex items-center gap-1.5 px-2.5 pt-2 font-medium text-ed-text">
        <PencilSimple size={13} aria-hidden="true" className="text-ed-ok" />
        Changed {n} {n === 1 ? "item" : "items"}
      </p>
      <ul className="px-2.5 pb-2 pt-1">
        {ops.map((op, i) => {
          const target = opMention(op);
          const text = describeOp(op, describeMention);
          return (
            <li key={i} className="py-0.5 text-ed-muted">
              {target ? (
                <button
                  type="button"
                  onClick={() => onMentionClick(target)}
                  className="text-left underline decoration-ed-line2 underline-offset-2 hover:text-ed-text hover:decoration-ed-accent2"
                >
                  {text}
                </button>
              ) : (
                text
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
