"use client";

import { useCallback, useLayoutEffect, useRef, useState } from "react";

/**
 * The chat viewport's scroll behavior (the Message Scroller rules in
 * .coding-powers/specs/editor-session-followups.md). It owns the viewport only: the transcript rows
 * are the product's. State lives on this object, never in React state, except `away`, which only flips
 * when the live edge leaves or enters the view.
 *
 * Rows are elements with `data-chat-item="<key>"` inside the viewport (which must be positioned, so
 * `offsetTop` is measured from it). The spacer is the last element of the content: it reserves room
 * below an anchored user message so that message can sit near the top while the reply streams in.
 */

/** How much of the previous turn stays visible above an anchored message. */
export const PEEK = 48;
/** Distance from the live edge that still counts as "at the edge". */
const EDGE = 24;
/** Bottom padding kept under the live edge when following. */
const PAD = 14;

export class MessageScroller {
  /** Keep the live edge in view as content arrives. Only the reader turns this on. */
  following = true;
  away = false;
  private anchorKey: string | null = null;
  private pendingAnchor = false;
  /** The first visible row and its offset from the viewport top: restored when content above changes. */
  private reference: { key: string; delta: number } | null = null;
  private expectedTop: number | null = null;

  constructor(
    private readonly viewport: HTMLElement,
    private readonly spacer: HTMLElement,
    private readonly onAwayChange: (away: boolean) => void,
  ) {}

  private row(key: string): HTMLElement | null {
    return this.viewport.querySelector<HTMLElement>(`[data-chat-item="${CSS.escape(key)}"]`);
  }

  /** Where the transcript ends (the spacer is not content). */
  private contentEnd(): number {
    return this.spacer.offsetTop;
  }

  private liveEdgeVisible(): boolean {
    const v = this.viewport;
    return this.contentEnd() <= v.scrollTop + v.clientHeight + EDGE;
  }

  private setTop(top: number) {
    const next = Math.max(0, Math.round(top));
    if (Math.abs(this.viewport.scrollTop - next) < 1) return;
    this.expectedTop = next;
    this.viewport.scrollTop = next;
  }

  private remember() {
    const top = this.viewport.scrollTop;
    for (const el of this.viewport.querySelectorAll<HTMLElement>("[data-chat-item]")) {
      if (el.offsetTop + el.offsetHeight > top) {
        this.reference = { key: el.dataset.chatItem!, delta: el.offsetTop - top };
        return;
      }
    }
    this.reference = null;
  }

  private updateAway() {
    const away = !this.following && !this.liveEdgeVisible();
    if (away !== this.away) {
      this.away = away;
      this.onAwayChange(away);
    }
  }

  /** The reader scrolled (wheel, touch, keyboard, scrollbar, find-in-page). */
  onScroll() {
    const top = this.viewport.scrollTop;
    const ours = this.expectedTop !== null && Math.abs(top - this.expectedTop) < 2;
    this.expectedTop = null;
    if (!ours) this.following = this.liveEdgeVisible();
    this.remember();
    this.updateAway();
  }

  /** Selecting text, focusing a row's control or opening a link: hold the view where it is. */
  hold() {
    this.following = false;
    this.remember();
    this.updateAway();
  }

  /** Anchor this user message near the top on the next layout (a new turn, or a saved chat opening). */
  anchor(key: string) {
    this.anchorKey = key;
    this.pendingAnchor = true;
    this.following = false;
  }

  /** "Jump to latest": go to the live edge and follow it again. */
  jumpToLatest() {
    this.following = true;
    this.layout();
  }

  /** Content or viewport size changed: reserve anchor room, then follow, anchor, or hold the reference row. */
  layout() {
    const v = this.viewport;
    const anchorRow = this.anchorKey ? this.row(this.anchorKey) : null;
    const room = anchorRow ? v.clientHeight - PEEK - (this.contentEnd() - anchorRow.offsetTop) : 0;
    this.spacer.style.height = `${Math.max(0, Math.round(room))}px`;

    if (this.pendingAnchor && anchorRow) {
      this.pendingAnchor = false;
      this.setTop(anchorRow.offsetTop - PEEK);
      this.remember();
      this.reference = { key: this.anchorKey!, delta: PEEK };
    } else if (this.following) {
      if (!this.liveEdgeVisible()) this.setTop(this.contentEnd() + PAD - v.clientHeight);
    } else if (this.reference) {
      const el = this.row(this.reference.key);
      if (el) this.setTop(el.offsetTop - this.reference.delta);
    }
    this.updateAway();
  }
}

/**
 * Wire a MessageScroller to the chat viewport. `lastUserKey` is the newest user row; `anchorOnNext`
 * says the next new user row was sent by the reader (so it anchors). The first rows to arrive open the
 * chat at its last user message.
 */
export function useMessageScroller(lastUserKey: string | null, rowCount: number) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const spacerRef = useRef<HTMLDivElement>(null);
  const scroller = useRef<MessageScroller | null>(null);
  const anchorNext = useRef(false);
  const opened = useRef(false);
  const seenUser = useRef<string | null>(null);
  const [away, setAway] = useState(false);

  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    const spacer = spacerRef.current;
    if (!viewport || !spacer) return;
    const s = new MessageScroller(viewport, spacer, setAway);
    scroller.current = s;
    const onScroll = () => s.onScroll();
    const onSelection = () => {
      const sel = document.getSelection();
      if (sel && !sel.isCollapsed && sel.anchorNode && viewport.contains(sel.anchorNode)) s.hold();
    };
    const onFocusIn = (e: FocusEvent) => {
      if (e.target !== viewport) s.hold();
    };
    viewport.addEventListener("scroll", onScroll, { passive: true });
    viewport.addEventListener("focusin", onFocusIn);
    document.addEventListener("selectionchange", onSelection);
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => s.layout());
    ro?.observe(viewport);
    if (spacer.parentElement) ro?.observe(spacer.parentElement);
    return () => {
      viewport.removeEventListener("scroll", onScroll);
      viewport.removeEventListener("focusin", onFocusIn);
      document.removeEventListener("selectionchange", onSelection);
      ro?.disconnect();
      scroller.current = null;
    };
  }, []);

  useLayoutEffect(() => {
    const s = scroller.current;
    if (!s) return;
    if (lastUserKey !== null && lastUserKey !== seenUser.current) {
      // Open a saved chat at its last user message; anchor a message the reader just sent.
      if (!opened.current || anchorNext.current) s.anchor(lastUserKey);
      anchorNext.current = false;
      seenUser.current = lastUserKey;
    }
    if (rowCount > 0) opened.current = true;
    // Rows that only grow (streamed text, a finished step) reach layout() through the ResizeObserver.
    s.layout();
  }, [lastUserKey, rowCount]);

  return {
    viewportRef,
    spacerRef,
    away,
    /** The reader is sending from the composer: anchor the user row that comes back. */
    anchorNextMessage: useCallback(() => {
      anchorNext.current = true;
    }, []),
    jumpToLatest: useCallback(() => scroller.current?.jumpToLatest(), []),
  };
}
