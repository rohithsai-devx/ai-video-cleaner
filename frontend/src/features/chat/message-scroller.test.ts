import { describe, expect, it, vi } from "vitest";
import { MessageScroller, PEEK } from "./message-scroller";

/** A viewport whose rows stack without gaps; heights are set by the test (jsdom has no layout). */
function fakeChat(rows: [key: string, height: number][], viewportHeight = 300) {
  let top = 0;
  const viewport = document.createElement("div");
  const spacer = document.createElement("div");
  const heights = new Map(rows);
  const order = rows.map(([k]) => k);
  const offsetOf = (key: string) =>
    order.slice(0, order.indexOf(key)).reduce((sum, k) => sum + heights.get(k)!, 0);
  const render = () => {
    viewport.replaceChildren(
      ...order.map((key) => {
        const el = document.createElement("div");
        el.dataset.chatItem = key;
        Object.defineProperty(el, "offsetTop", { get: () => offsetOf(key) });
        Object.defineProperty(el, "offsetHeight", { get: () => heights.get(key)! });
        return el;
      }),
      spacer,
    );
  };
  render();
  Object.defineProperty(spacer, "offsetTop", {
    get: () => order.reduce((sum, k) => sum + heights.get(k)!, 0),
  });
  Object.defineProperty(viewport, "clientHeight", { get: () => viewportHeight });
  Object.defineProperty(viewport, "scrollTop", {
    get: () => top,
    set: (v: number) => {
      top = v;
    },
  });
  const onAway = vi.fn();
  const s = new MessageScroller(viewport, spacer, onAway);
  return {
    s,
    onAway,
    spacer,
    top: () => top,
    /** The reader scrolls. */
    scrollTo(v: number) {
      top = v;
      s.onScroll();
    },
    grow(key: string, height: number) {
      heights.set(key, height);
      s.layout();
    },
    append(key: string, height: number) {
      order.push(key);
      heights.set(key, height);
      render();
      s.layout();
    },
    prepend(key: string, height: number) {
      order.unshift(key);
      heights.set(key, height);
      render();
      s.layout();
    },
  };
}

describe("MessageScroller", () => {
  it("follows at the live edge and stops once the reader scrolls away", () => {
    const c = fakeChat([
      ["u1", 100],
      ["a1", 400],
    ]);
    c.s.layout();
    expect(c.top()).toBe(500 + 14 - 300);
    c.scrollTo(50);
    expect(c.s.following).toBe(false);
    c.grow("a1", 900);
    expect(c.top()).toBe(50);
    expect(c.onAway).toHaveBeenLastCalledWith(true);
  });

  it("anchors a new user message near the top with a peek of the previous turn", () => {
    const c = fakeChat([
      ["u1", 100],
      ["a1", 400],
    ]);
    c.s.layout();
    c.s.anchor("u2");
    c.append("u2", 40);
    expect(c.top()).toBe(500 - PEEK);
    // Room below the anchor so it can sit near the top while the reply is still short.
    expect(c.spacer.style.height).toBe(`${300 - PEEK - 40}px`);
    // The reply streams below the anchor without moving the reader, even past the fold.
    c.append("a2", 30);
    c.grow("a2", 800);
    expect(c.top()).toBe(500 - PEEK);
    expect(c.spacer.style.height).toBe("0px");
    expect(c.s.away).toBe(true);
  });

  it("keeps the visible row in place when content above grows or is prepended", () => {
    const c = fakeChat([
      ["u1", 100],
      ["a1", 400],
      ["u2", 40],
      ["a2", 400],
    ]);
    c.scrollTo(520); // u2 is the first visible row, 20px above the top
    c.prepend("older", 250);
    expect(c.top()).toBe(770);
    c.grow("a1", 460); // an image above finished loading
    expect(c.top()).toBe(830);
  });

  it("does not move for a stop, an error, or a result that arrives while the reader is away", () => {
    const c = fakeChat([
      ["u1", 100],
      ["a1", 800],
    ]);
    c.scrollTo(120);
    c.append("error", 60);
    c.append("result", 20);
    expect(c.top()).toBe(120);
    expect(c.s.following).toBe(false);
  });

  it("holds the place while the reader selects text, and Jump to latest resumes following", () => {
    const c = fakeChat([
      ["u1", 100],
      ["a1", 400],
    ]);
    c.s.layout();
    const edge = c.top();
    c.s.hold();
    c.grow("a1", 700);
    expect(c.top()).toBe(edge);
    c.s.jumpToLatest();
    expect(c.top()).toBe(800 + 14 - 300);
    expect(c.s.following).toBe(true);
    c.grow("a1", 900);
    expect(c.top()).toBe(1000 + 14 - 300);
  });

  it("ignores its own scroll events when deciding whether the reader left the edge", () => {
    const c = fakeChat([["u1", 1000]]);
    c.s.layout();
    c.s.onScroll(); // the event for the scroll the scroller just made
    expect(c.s.following).toBe(true);
  });
});
