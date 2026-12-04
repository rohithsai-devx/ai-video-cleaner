"use client";

import { X } from "@phosphor-icons/react";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { EdButton, IconButton } from "../chrome";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * A dark, accessible modal: role=dialog + aria-modal, labelled by its title, focus trapped while
 * open, Escape or the scrim closes it, and focus returns to whatever opened it.
 */
export function Modal({
  open,
  title,
  description,
  onClose,
  children,
  footer,
  width = 440,
}: {
  open: boolean;
  title: ReactNode;
  description?: ReactNode;
  onClose: () => void;
  children?: ReactNode;
  footer?: ReactNode;
  width?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descId = useId();
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    const box = ref.current;
    const first =
      box?.querySelector<HTMLElement>("[data-autofocus]") ??
      box?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? box)?.focus();

    function onKey(e: KeyboardEvent) {
      if (!box) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab") return;
      const items = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (!items.length) {
        e.preventDefault();
        return;
      }
      const a = items[0];
      const z = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === a || !box.contains(active))) {
        e.preventDefault();
        z.focus();
      } else if (!e.shiftKey && (active === z || !box.contains(active))) {
        e.preventDefault();
        a.focus();
      }
    }
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      if (opener && document.contains(opener)) opener.focus();
    };
  }, [open]);

  if (!open || typeof document === "undefined") return null;
  return createPortal(
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descId : undefined}
        tabIndex={-1}
        style={{ width: `min(100%, ${width}px)` }}
        className="max-h-[90dvh] overflow-y-auto overscroll-contain rounded-2xl border border-ed-line2 bg-ed-raised p-5 text-[13px] text-ed-text shadow-2xl outline-none"
      >
        <div className="flex items-start justify-between gap-3">
          <h2 id={titleId} className="m-0 font-sans text-base font-semibold tracking-normal">
            {title}
          </h2>
          <IconButton label="Close" onClick={onClose} className="-mr-1.5 -mt-1">
            <X size={14} aria-hidden="true" />
          </IconButton>
        </div>
        {description ? (
          <p id={descId} className="m-0 mt-1 text-[12.5px] leading-normal text-ed-muted">
            {description}
          </p>
        ) : null}
        {children}
        {footer ? <div className="mt-5 flex flex-wrap justify-end gap-2">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}

/** A dark yes/no confirm built on Modal. */
export function ConfirmModal({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel = "Cancel",
  danger,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  description?: string;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Modal
      open={open}
      title={title}
      description={description}
      onClose={onCancel}
      width={400}
      footer={
        <>
          <EdButton onClick={onCancel} data-autofocus>
            {cancelLabel}
          </EdButton>
          <EdButton tone={danger ? "danger" : "primary"} onClick={onConfirm}>
            {confirmLabel}
          </EdButton>
        </>
      }
    />
  );
}

/** A labelled select for the version picker, shared by Export and Share. */
export function VersionPicker({
  value,
  options,
  onChange,
  disabled,
}: {
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className="mt-4 flex flex-col gap-1.5">
      <label htmlFor={id} className="text-[11.5px] font-medium text-ed-muted">
        Version
      </label>
      <select
        id={id}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        className="h-9 rounded-lg border border-ed-line2 bg-ed-panel px-2.5 text-ed-text outline-none focus:border-ed-accent disabled:opacity-50"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  );
}
