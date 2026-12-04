import type { Mention, Op } from "@/api/types";
import { sourceSpans } from "@/features/editor/state/plan-math";
import { appendSaved, emitLive, toOpOut } from "./chat-store";
import { sleep, uuid } from "./clock";
import type { components } from "@/api/generated/schema";
import { activeTurn, db, type TurnRow } from "./db";
import type { Doc } from "./doc";
import { patchDraft } from "./drafts";
import { framesIn } from "./media";
import { contextFor, planFor } from "./views";

/**
 * A scripted stand-in for the agent loop (design §11, §14). A turn emits, over a few seconds:
 * phase queued → preparing → thinking (+ thinking) → running-tool (look_at_frames with frames and a
 * vision `subagent`, then apply_ops through the real draft service + draft_change) → text_delta
 * chunks → assistant → result → phase complete. Ops come from simple keyword routing on the message;
 * anything else gets a plain answer. "/error" ends the turn with an error event.
 */
export const STEP_MS = 600;

type ChatView = components["schemas"]["ChatView-Output"];

type ItemMention = components["schemas"]["ItemMention"];
type RangeMention = components["schemas"]["RangeMention"];

type Plan = {
  thinking: string;
  look: { src: [number, number]; question: string; answer: string } | null;
  ops: Op[];
  reply: string;
  error?: boolean;
};

const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const span = ([a, b]: readonly number[]) => `${fmt(a!)}-${fmt(b!)}`;

/** A mention as readable text (design §10: mentions are resolved to text for the model). */
export function describeMention(doc: Doc, m: Mention): string {
  if (m.kind === "range") return `the range ${span(m.src)}`;
  if (m.kind === "clip") {
    const c = doc.clips.find((x) => x.id === m.id);
    return c ? `clip "${c.label || c.id}" (${span(c.src)})` : `clip ${m.id} (deleted)`;
  }
  if (m.kind === "line") {
    const l = doc.lines.find((x) => x.id === m.id);
    return l ? `the line "${l.text}"` : `line ${m.id} (deleted)`;
  }
  if (m.kind === "title") {
    const card = doc.effects.title_cards.find((x) => x.id === m.id);
    return card ? `the title "${card.text}"` : `title ${m.id} (deleted)`;
  }
  if (m.kind === "blur") {
    const blur = doc.effects.blurs.find((x) => x.id === m.id);
    return blur ? `the blur at ${span(blur.src)}` : `blur ${m.id} (deleted)`;
  }
  const z = doc.effects.zooms.find((x) => x.id === m.id);
  return z ? `the zoom at ${span(z.src)}` : `zoom ${m.id} (deleted)`;
}

/** Shortens a narration line: its first clause, else its first ~60% of words. */
export function shorten(text: string): string {
  const clause = text.split(/,| and | so | to (?=\w+ \w+ \w+)/)[0]!.trim();
  const words = text.trim().split(/\s+/);
  let out =
    clause.split(/\s+/).length >= 3 && clause.length < text.length - 5
      ? clause
      : words.slice(0, Math.max(3, Math.ceil(words.length * 0.6))).join(" ");
  out = out.replace(/[,.;:!?]+$/, "");
  return `${out.charAt(0).toUpperCase()}${out.slice(1)}.`;
}

function routeMessage(videoId: string, doc: Doc, text: string, mentions: Mention[]): Plan {
  const t = text.toLowerCase();
  const ctx = contextFor(videoId);
  const said = mentions.map((m) => describeMention(doc, m));
  const about = said.length ? ` about ${said.join(" and ")}` : "";
  const item = (kind: ItemMention["kind"]) =>
    mentions.find((m): m is ItemMention => m.kind === kind);
  const clipM = item("clip");
  const lineM = item("line");
  const zoomM = item("zoom");
  const titleM = item("title");
  const blurM = item("blur");
  const rangeM = mentions.find((m): m is RangeMention => m.kind === "range");
  const clip = clipM && doc.clips.find((c) => c.id === clipM.id);
  const line = lineM && doc.lines.find((l) => l.id === lineM.id);
  const target: [number, number] | null = rangeM
    ? [rangeM.src[0], rangeM.src[1]]
    : clip
      ? [clip.src[0], clip.src[1]]
      : line
        ? (() => {
            const c = doc.clips.find((x) => x.id === line.clip_id);
            return c ? ([c.src[0], c.src[1]] as [number, number]) : null;
          })()
        : null;
  const look = (src: [number, number], question: string) => {
    const scene = Object.values(ctx.scenes).find((s) => s.start <= src[1] && s.end >= src[0]);
    return {
      src,
      question,
      answer: scene
        ? `${scene.label}. ${scene.actions.length ? `The user ${scene.actions.join(", then ")}.` : "Nothing changes on screen."}`
        : "Nothing changes on screen in that range.",
    };
  };
  const plain = (reply: string): Plan => ({
    thinking: `The message${about} asks for no edit I can make from keywords.`,
    look: null,
    ops: [],
    reply,
  });

  if (t.includes("/error")) {
    return { thinking: "Calling the model.", look: null, ops: [], reply: "", error: true };
  }

  if (/\b(shorter|shorten|tighten|trim|faster|speed up|too long)\b/.test(t)) {
    if (/\b(faster|speed up)\b/.test(t) || (clip && !line)) {
      const c =
        clip ?? [...doc.clips].sort((a, b) => b.src[1] - b.src[0] - (a.src[1] - a.src[0]))[0];
      if (!c) return plain("There are no clips to tighten yet.");
      if (/\b(faster|speed up)\b/.test(t)) {
        const speed = Math.min(4, Math.round((c.speed + 0.5) * 10) / 10);
        return {
          thinking: `Speeding up clip "${c.label || c.id}" from ${c.speed}x to ${speed}x.`,
          look: look([c.src[0], c.src[1]], "Is there idle time in this clip?"),
          ops: [{ op: "clip.speed", clip_id: c.id, speed, freeze_s: c.freeze_s }],
          reply: `Sped up "${c.label || c.id}" to ${speed}x.`,
        };
      }
      const len = c.src[1] - c.src[0];
      const end = Math.round((c.src[1] - Math.max(0.5, len * 0.2)) * 10) / 10;
      return {
        thinking: `Clip "${c.label || c.id}" (${span(c.src)}) ends on idle frames; trimming its end.`,
        look: look([c.src[0], c.src[1]], "Where does the action in this clip end?"),
        ops: [{ op: "clip.trim", clip_id: c.id, start: null, end }],
        reply: `Trimmed "${c.label || c.id}" to end at ${fmt(end)} (${span(c.src)} before).`,
      };
    }
    const l = line ?? [...doc.lines].sort((a, b) => b.text.length - a.text.length)[0];
    if (!l) return plain("There's no narration to shorten yet.");
    const shorter = shorten(l.text);
    return {
      thinking: `The line "${l.text}" is the ${line ? "one you mentioned" : "longest"}; rewording it shorter.`,
      look: target ? look(target, "What is on screen while this line plays?") : null,
      ops: [{ op: "line.set", line_id: l.id, text: shorter }],
      reply: `Shortened the line to "${shorter}".`,
    };
  }

  if (/\b(remove|cut|delete|drop)\b/.test(t)) {
    if (clip) {
      return {
        thinking: `Removing clip "${clip.label || clip.id}" and its narration.`,
        look: null,
        ops: [{ op: "clip.delete", clip_id: clip.id }],
        reply: `Removed clip "${clip.label || clip.id}" (${span(clip.src)}) and its lines.`,
      };
    }
    if (line) {
      return {
        thinking: `Deleting the line "${line.text}".`,
        look: null,
        ops: [{ op: "line.delete", line_id: line.id }],
        reply: `Deleted the line "${line.text}".`,
      };
    }
    if (titleM && doc.effects.title_cards.some((card) => card.id === titleM.id)) {
      return {
        thinking: "Removing the selected title card.",
        look: null,
        ops: [{ op: "title.delete", id: titleM.id }],
        reply: "Removed the title card.",
      };
    }
    if (blurM && doc.effects.blurs.some((blur) => blur.id === blurM.id)) {
      return {
        thinking: "Removing the selected blur.",
        look: null,
        ops: [{ op: "blur.delete", id: blurM.id }],
        reply: "Removed the blur.",
      };
    }
    if (rangeM) {
      return plain(
        "This demo can remove whole clips. Split at the range boundaries, then select the clip to remove.",
      );
    }
    if (zoomM && doc.effects.zooms.some((z) => z.id === zoomM.id)) {
      return {
        thinking: "Removing the mentioned zoom.",
        look: null,
        ops: [{ op: "zoom.delete", id: zoomM.id }],
        reply: `Removed ${said[0]}.`,
      };
    }
    if (/\bzoom/.test(t) && doc.effects.zooms.length) {
      return {
        thinking: "Removing every zoom.",
        look: null,
        ops: doc.effects.zooms.map((z) => ({ op: "zoom.delete" as const, id: z.id })),
        reply: `Removed ${doc.effects.zooms.length} zoom(s).`,
      };
    }
    return plain("Which part should I cut? Mention a clip or a line with @ and I'll remove it.");
  }

  if (/\bzoom/.test(t)) {
    const kept = (s: number) => doc.clips.some((c) => s >= c.src[0] && s < c.src[1]);
    const free = (a: number, b: number) =>
      !doc.effects.zooms.some((z) => z.src[0] < b && a < z.src[1]);
    const within = target
      ? ctx.clicks.filter((c) => c.t >= target[0] && c.t <= target[1])
      : ctx.clicks.filter((c) => kept(c.t));
    const click = within.find((c) => free(c.t - 1, c.t + 2.5)) ?? within[0];
    const src: [number, number] = rangeM
      ? [rangeM.src[0], rangeM.src[1]]
      : click
        ? [Math.max(0, click.t - 1), click.t + 2.5]
        : target
          ? [target[0], Math.min(target[1], target[0] + 4)]
          : [0, 0];
    if (src[1] <= src[0])
      return plain("I couldn't find a click to zoom on. Mention a range with @.");
    return {
      thinking: click
        ? `Zooming on the click at ${fmt(click.t)} (vision, confidence ${click.confidence}).`
        : `Zooming on the middle of ${span(src)}.`,
      look: look(src, "Where is the pointer in this range?"),
      ops: [
        { op: "zoom.upsert", src, x: click?.x ?? 0.5, y: click?.y ?? 0.5, scale: 2, ease_s: 0.4 },
      ],
      reply: `Added a 2x zoom at ${span(src)}${click ? " on the detected click" : ""}.`,
    };
  }

  if (/\bcaption/.test(t)) {
    const style = (["bold", "box", "minimal"] as const).find((s) => t.includes(s));
    const off = /\b(off|hide|remove|no|disable)\b/.test(t);
    const position = t.includes("top") ? "top" : t.includes("bottom") ? "bottom" : null;
    const op: Op = {
      op: "captions.set",
      enabled: !off,
      ...(style ? { style } : {}),
      ...(position ? { position } : {}),
    };
    return {
      thinking: "Changing the caption settings.",
      look: null,
      ops: [op],
      reply: off
        ? "Turned captions off."
        : `Captions are on${style ? `, ${style} style` : ""}${position ? `, at the ${position}` : ""}.`,
    };
  }

  if (/\b(voice|narration|narrator|mute|silent)\b/.test(t)) {
    const voice = (["coral", "ash", "sage"] as const).find((v) => t.includes(v));
    const mode = /\boriginal\b/.test(t)
      ? "original"
      : /\b(mute|silent|no voice|none)\b/.test(t)
        ? "none"
        : "ai";
    return {
      thinking: `Setting the voice to ${mode}${voice ? ` (${voice})` : ""}.`,
      look: null,
      ops: [{ op: "voice.set", mode, ...(voice ? { voice_id: voice } : {}) }],
      reply:
        mode === "ai"
          ? `Narration now uses the ${voice ?? doc.voice.voice_id} voice; new audio is being generated.`
          : mode === "original"
            ? "Switched to your original audio."
            : "Muted the narration track.",
    };
  }

  if (/\b(title|intro card|outro)\b/.test(t)) {
    const quoted = /"([^"]+)"|“([^”]+)”/.exec(text);
    const at = /\b(end|outro)\b/.test(t) ? "end" : "start";
    const existing = doc.effects.title_cards.find((c) => c.at === at);
    const cardText =
      quoted?.[1] ?? quoted?.[2] ?? (at === "end" ? "Thanks for watching" : "Walkthrough");
    return {
      thinking: `Setting the ${at} title card.`,
      look: null,
      ops: [{ op: "title.upsert", id: existing?.id ?? null, at, text: cardText, dur: 2.5 }],
      reply: `The ${at} title card now reads "${cardText}".`,
    };
  }

  if (target) {
    const l = look(target, "What happens on screen here?");
    return { thinking: `Looking at ${span(target)}${about}.`, look: l, ops: [], reply: l.answer };
  }
  const plan = planFor(videoId, doc);
  return plain(
    `The draft has ${doc.clips.length} clips and ${doc.lines.length} narration lines, ${fmt(plan.duration)} long. I can shorten or remove a clip or line, add a zoom, or change captions, voice or title cards. Mention a part with @ to point at it.`,
  );
}

class Stopped extends Error {}

/** Waits one step; throws Stopped when a stop was requested (checked before every step, §11). */
async function step(turn: TurnRow, ms = STEP_MS): Promise<void> {
  await sleep(ms);
  if (turn.stop_requested) throw new Stopped();
  // Steers are injected before the next model call: acknowledge them now.
  while (turn.steers.length) {
    const s = turn.steers.shift()!;
    appendSaved(turn.chat_id, turn.id, "thinking", {
      summary: `The user steered: "${s}". Taking that into account.`,
    });
  }
}

/** Starts a turn for a message; the user event is saved synchronously. */
export function postMessage(
  chatId: string,
  body: {
    text: string;
    mentions?: Mention[];
    steer?: boolean;
    view?: components["schemas"]["ChatView-Input"] | null;
  },
):
  | { kind: "accepted"; turn_id: string; seq: number }
  | { kind: "turn_running"; turn_id: string }
  | { kind: "missing" } {
  const chat = db.chats.get(chatId);
  if (!chat) return { kind: "missing" };
  const mentions = body.mentions ?? [];
  const view: ChatView | null = body.view
    ? {
        playhead_out_t: body.view.playhead_out_t,
        panel: body.view.panel ?? null,
        selection: body.view.selection ?? null,
      }
    : null;
  const running = activeTurn(chat.video_id);
  if (running) {
    if (!body.steer) return { kind: "turn_running", turn_id: running.id };
    const ev = appendSaved(chatId, running.id, "user", {
      text: body.text,
      mentions,
      view,
      steer: true,
    });
    running.steers.push(body.text);
    return { kind: "accepted", turn_id: running.id, seq: ev.seq! };
  }
  const turn: TurnRow = {
    id: uuid(),
    chat_id: chatId,
    video_id: chat.video_id,
    kind: "chat",
    status: "queued",
    stop_requested: false,
    steers: [],
  };
  db.turns.set(turn.id, turn);
  const ev = appendSaved(chatId, turn.id, "user", {
    text: body.text,
    mentions,
    view,
    steer: false,
  });
  emitLive(chatId, turn.id, "phase", { phase: "queued" });
  void runTurn(turn, body.text, mentions, view);
  return { kind: "accepted", turn_id: turn.id, seq: ev.seq! };
}

export function stopTurn(turnId: string): boolean {
  const turn = db.turns.get(turnId);
  if (!turn) return false;
  if (turn.status === "queued" || turn.status === "running") turn.stop_requested = true;
  return true;
}

async function runTurn(
  turn: TurnRow,
  text: string,
  mentions: Mention[],
  view: ChatView | null,
): Promise<void> {
  const started = Date.now();
  const chatId = turn.chat_id;
  const phase = (p: "preparing" | "thinking" | "running-tool" | "complete" | "stopped" | "error") =>
    emitLive(chatId, turn.id, "phase", { phase: p });
  const finish = (status: "complete" | "stopped") => {
    appendSaved(chatId, turn.id, "result", {
      status,
      duration_ms: Date.now() - started,
      cost_usd: Math.round((0.004 + text.length * 0.0001) * 1000) / 1000,
      tokens: 2400 + text.length * 12,
    });
    turn.status = status;
    phase(status);
  };
  try {
    await step(turn, 300);
    turn.status = "running";
    phase("preparing");
    await step(turn);
    const draft = db.drafts.get(turn.video_id);
    if (!draft) throw new Error("no draft");
    const baseRev = draft.rev;
    const playback = planFor(turn.video_id, draft.doc);
    const selected = view?.selection;
    const unit =
      view &&
      playback.units.find(
        (u) => view.playhead_out_t >= u.out_start && view.playhead_out_t < u.out_end,
      );
    const contextual: Mention[] =
      selected && "ids" in selected
        ? selected.ids.map((id) => ({ kind: selected.kind, id }))
        : selected && "range" in selected
          ? sourceSpans(playback, ...selected.range).map((src) => ({ kind: "range", src }))
          : unit
            ? [{ kind: "clip", id: unit.clip_id }]
            : [];
    const plan = routeMessage(
      turn.video_id,
      draft.doc,
      text,
      mentions.length ? mentions : contextual,
    );
    phase("thinking");
    appendSaved(chatId, turn.id, "thinking", { summary: plan.thinking });
    await step(turn);
    if (plan.error) {
      appendSaved(chatId, turn.id, "error", {
        code: "model_error",
        message: "The model provider returned an error (simulated by /error).",
        retryable: true,
      });
      turn.status = "failed";
      phase("error");
      return;
    }
    const replyParts: string[] = [];
    if (plan.look) {
      phase("running-tool");
      const callId = uuid();
      appendSaved(chatId, turn.id, "tool_use", {
        call_id: callId,
        tool: "look_at_frames",
        label: `Look at frames ${span(plan.look.src)}`,
        input: { src: plan.look.src },
      });
      appendSaved(chatId, turn.id, "subagent", {
        name: "vision",
        status: "running",
        question: plan.look.question,
        answer: null,
      });
      await step(turn, STEP_MS * 2);
      appendSaved(chatId, turn.id, "subagent", {
        name: "vision",
        status: "done",
        question: plan.look.question,
        answer: plan.look.answer,
      });
      const frames = framesIn(plan.look.src[0], plan.look.src[1]);
      appendSaved(chatId, turn.id, "tool_result", {
        call_id: callId,
        ok: true,
        summary: `${frames.length} frame(s) from ${span(plan.look.src)}`,
        frames,
      });
      await step(turn);
    }
    if (plan.ops.length) {
      phase("running-tool");
      const callId = uuid();
      appendSaved(chatId, turn.id, "tool_use", {
        call_id: callId,
        tool: "apply_ops",
        label: `Apply ${plan.ops.length} edit${plan.ops.length === 1 ? "" : "s"}`,
        input: { base_rev: baseRev, ops: plan.ops },
      });
      await step(turn);
      const res = patchDraft(turn.video_id, baseRev, plan.ops, "agent");
      if (res.kind === "ok") {
        appendSaved(chatId, turn.id, "tool_result", {
          call_id: callId,
          ok: true,
          summary: `Draft rev ${res.rev}; changed ${res.changed.join(", ")}`,
          frames: null,
        });
        appendSaved(chatId, turn.id, "draft_change", {
          rev_before: res.rev - 1,
          rev_after: res.rev,
          ops: plan.ops.map(toOpOut),
          changed: res.changed,
        });
        const focused = res.playback.units.find((u) => res.changed.includes(u.clip_id));
        const line = res.playback.lines.find((l) => res.changed.includes(l.line_id));
        const effect = [
          ...res.playback.effects.zooms.map((e) => ({ ...e, kind: "zoom" as const })),
          ...res.playback.effects.blurs.map((e) => ({ ...e, kind: "blur" as const })),
          ...res.playback.effects.title_cards.map((e) => ({ ...e, kind: "title" as const })),
        ].find((e) => res.changed.includes(e.id));
        appendSaved(chatId, turn.id, "ui_focus", {
          out_t:
            focused?.out_start ??
            line?.out_start ??
            effect?.out_start ??
            Math.min(res.playback.duration, view?.playhead_out_t ?? 0),
          selection: focused
            ? { kind: "clip", ids: [focused.clip_id] }
            : line
              ? { kind: "line", ids: [line.line_id] }
              : effect
                ? { kind: effect.kind, ids: [effect.id] }
                : null,
          label: plan.reply.slice(0, 120),
        });
        replyParts.push(plan.reply);
      } else {
        const message = res.kind === "invalid" ? res.message : res.kind;
        appendSaved(chatId, turn.id, "tool_result", {
          call_id: callId,
          ok: false,
          summary: `invalid_op: ${message}`,
          frames: null,
        });
        replyParts.push(`I couldn't make that edit: ${message}.`);
      }
      await step(turn);
    } else {
      replyParts.push(plan.reply);
    }
    phase("thinking");
    const reply = replyParts.join(" ");
    const chunks = reply.match(/.{1,24}(\s|$)/g) ?? [reply];
    for (const chunk of chunks) {
      emitLive(chatId, turn.id, "text_delta", { delta: chunk });
      await step(turn, 60);
    }
    appendSaved(chatId, turn.id, "assistant", { text: reply });
    finish("complete");
  } catch (e) {
    if (e instanceof Stopped) {
      finish("stopped");
      return;
    }
    appendSaved(chatId, turn.id, "error", {
      code: "internal",
      message: e instanceof Error ? e.message : "The turn failed.",
      retryable: true,
    });
    turn.status = "failed";
    phase("error");
  }
}

export { routeMessage };
