"use client";

import { ArrowUp, At, Stop, X } from "@phosphor-icons/react";
import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import type { Mention } from "@/api/types";
import { cx } from "@/ui/cx";

const SUGGESTIONS = [
  "Make it tighter",
  "Cut the first few seconds",
  "Use a calmer voice",
  "Turn on captions",
];

export type ComposerMention = { mention: Mention; label: string; onRemove: () => void };

type Props = {
  text: string;
  onTextChange: (text: string) => void;
  mentions: ComposerMention[];
  mentionOptions: () => { mention: Mention; label: string }[];
  onAddMention: (m: Mention) => void;
  /** A turn is queued or running: an empty composer offers Stop, text is sent as a steer. */
  running: boolean;
  stopping: boolean;
  /** A send or stop request is in flight. */
  busy: boolean;
  disabled?: boolean;
  /** Sends the trimmed text (the owner clears `text` once it is accepted). */
  onSend: (text: string) => void;
  onStop: () => void;
};

const MAX_HEIGHT = 140;

export function ChatComposer({
  text,
  onTextChange: setText,
  mentions,
  mentionOptions,
  onAddMention,
  running,
  stopping,
  busy,
  disabled,
  onSend,
  onStop,
}: Props) {
  // The "@" that opened the picker (index in text), or null when the picker is closed.
  const [atIndex, setAtIndex] = useState<number | null>(null);
  const [caret, setCaret] = useState(0);
  const [active, setActive] = useState(0);
  const ref = useRef<HTMLTextAreaElement>(null);
  const listId = useId();

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, [text]);

  const query = atIndex !== null ? text.slice(atIndex + 1, caret).toLowerCase() : "";
  const options =
    atIndex !== null ? mentionOptions().filter((o) => o.label.toLowerCase().includes(query)) : [];
  const pickerOpen = atIndex !== null;

  const trimmed = text.trim();
  const mode: "send" | "steer" | "stop" = running ? (trimmed ? "steer" : "stop") : "send";

  const submit = () => {
    if (mode === "stop") {
      if (!stopping) onStop();
      return;
    }
    if (!trimmed || busy || disabled) return;
    setAtIndex(null);
    onSend(trimmed);
  };

  const choose = (m: Mention) => {
    if (atIndex !== null) {
      const next = text.slice(0, atIndex) + text.slice(caret);
      setText(next);
      const pos = atIndex;
      requestAnimationFrame(() => ref.current?.setSelectionRange(pos, pos));
    }
    setAtIndex(null);
    onAddMention(m);
    ref.current?.focus();
  };

  const onChange = (value: string, pos: number) => {
    setText(value);
    setCaret(pos);
    const typed = value.length > text.length && value[pos - 1] === "@";
    const before = pos >= 2 ? value[pos - 2] : " ";
    if (typed && /\s/.test(before ?? " ")) {
      setAtIndex(pos - 1);
      setActive(0);
    } else if (atIndex !== null) {
      // Close when the "@" was deleted, the caret left the query, or the query has a space in it.
      const q = value.slice(atIndex + 1, pos);
      if (value[atIndex] !== "@" || pos <= atIndex || /\s/.test(q)) setAtIndex(null);
    }
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (pickerOpen) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!options.length) return;
        const d = e.key === "ArrowDown" ? 1 : -1;
        setActive((a) => (a + d + options.length) % options.length);
        return;
      }
      if ((e.key === "Enter" || e.key === "Tab") && options.length) {
        e.preventDefault();
        choose(options[Math.min(active, options.length - 1)].mention);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setAtIndex(null);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const openPicker = () => {
    const el = ref.current;
    const pos = el?.selectionStart ?? text.length;
    const needsSpace = pos > 0 && !/\s/.test(text[pos - 1]);
    const insert = needsSpace ? " @" : "@";
    const next = text.slice(0, pos) + insert + text.slice(pos);
    setText(next);
    const at = pos + insert.length - 1;
    setAtIndex(at);
    setCaret(at + 1);
    setActive(0);
    el?.focus();
    requestAnimationFrame(() => ref.current?.setSelectionRange(at + 1, at + 1));
  };

  const activeId = pickerOpen && options.length ? `${listId}-${active}` : undefined;
  const sendLabel =
    mode === "stop" ? (stopping ? "Stopping…" : "Stop") : mode === "steer" ? "Steer" : "Send";

  return (
    <div className="shrink-0">
      {!running && !trimmed && !disabled ? (
        <div className="flex flex-wrap gap-1.5 px-3.5 pb-2.5" aria-label="Suggestions">
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => {
                setText(s);
                ref.current?.focus();
              }}
              className="rounded-full border border-ed-line2 px-2.5 py-1 text-[12px] text-ed-muted hover:bg-ed-hover hover:text-ed-text"
            >
              {s}
            </button>
          ))}
        </div>
      ) : null}
      <div className="relative mx-3 mb-3 rounded-[14px] border border-ed-line2 bg-ed-raised/40 transition-colors focus-within:border-ed-accent/55">
        {pickerOpen ? (
          <ul
            id={listId}
            role="listbox"
            aria-label="Mention an item"
            className="absolute inset-x-0 bottom-full mb-1.5 max-h-56 overflow-y-auto rounded-[10px] border border-ed-line2 bg-ed-raised p-1 shadow-[0_8px_24px_#0008]"
          >
            {options.length ? (
              options.map((o, i) => (
                <li
                  key={`${o.mention.kind}-${"id" in o.mention ? o.mention.id : o.mention.src.join("-")}`}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={i === active}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    choose(o.mention);
                  }}
                  onMouseEnter={() => setActive(i)}
                  className={cx(
                    "cursor-pointer truncate rounded-md px-2 py-1.5 text-[12.5px]",
                    i === active ? "bg-ed-hover text-ed-text" : "text-ed-muted",
                  )}
                >
                  {o.label}
                </li>
              ))
            ) : (
              <li className="px-2 py-1.5 text-[12px] text-ed-dim">Nothing to mention</li>
            )}
          </ul>
        ) : null}
        {mentions.length ? (
          <div className="flex flex-wrap gap-1.5 px-2.5 pt-2" aria-label="Attached items">
            {mentions.map((m, i) => (
              <span
                key={i}
                className="inline-flex max-w-full items-center gap-1 rounded-[5px] bg-ed-accent/15 pl-1.5 text-[12px] text-ed-accent2"
              >
                <span className="truncate">{m.label}</span>
                <button
                  type="button"
                  aria-label={`Remove ${m.label}`}
                  onClick={m.onRemove}
                  className="inline-flex size-[18px] items-center justify-center rounded hover:bg-ed-accent/25"
                >
                  <X size={11} aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        ) : null}
        <textarea
          ref={ref}
          rows={1}
          value={text}
          disabled={disabled}
          aria-label="Message the editor agent"
          aria-controls={pickerOpen ? listId : undefined}
          aria-activedescendant={activeId}
          placeholder={running ? "Steer the agent, or stop it…" : "Describe the edit…"}
          onChange={(e) => onChange(e.target.value, e.target.selectionStart)}
          onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
          onKeyDown={onKeyDown}
          onBlur={() => setAtIndex(null)}
          className="block max-h-[140px] min-h-[44px] w-full resize-none bg-transparent px-3 py-2.5 text-[13px] text-ed-text outline-none placeholder:text-ed-dim disabled:opacity-50"
        />
        <div className="flex items-center gap-1 px-2 pb-2">
          <button
            type="button"
            aria-label="Mention a clip, line, zoom, title or blur (@)"
            title="Mention a clip, line, zoom, title or blur (@)"
            disabled={disabled}
            onMouseDown={(e) => e.preventDefault()}
            onClick={openPicker}
            className="inline-flex size-[30px] items-center justify-center rounded-lg text-ed-muted hover:bg-ed-hover hover:text-ed-text disabled:opacity-35"
          >
            <At size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label={sendLabel}
            title={sendLabel}
            onClick={submit}
            disabled={disabled || (mode === "stop" ? stopping : busy || !trimmed)}
            className={cx(
              "ml-auto inline-flex h-[30px] min-w-[30px] items-center justify-center gap-1 rounded-[9px] px-1.5 text-[12px] font-medium transition-colors disabled:opacity-40",
              mode === "stop"
                ? "border border-ed-line2 bg-ed-raised text-ed-text hover:bg-ed-hover"
                : "bg-ed-text text-ed-page hover:bg-white",
            )}
          >
            {mode === "stop" ? (
              <Stop size={14} weight="fill" aria-hidden="true" />
            ) : (
              <ArrowUp size={15} weight="bold" aria-hidden="true" />
            )}
            {mode === "steer" ? <span className="pr-1">Steer</span> : null}
          </button>
        </div>
      </div>
    </div>
  );
}
