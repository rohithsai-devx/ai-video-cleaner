"use client";

import { FilmSlate, WarningCircle } from "@phosphor-icons/react";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import type { EditDocView, PlaybackPlan } from "@/api/types";
import { useEditor, usePlayhead } from "../state/editor-store";
import { useEditorDoc, type EditorDoc } from "../state/use-draft";
import { WebAudioMixer } from "./mixer";
import { PlaybackEngine } from "./engine";
import {
  activeBlurs,
  activeCaption,
  activeClicks,
  activeTitle,
  aspectOf,
  fitFrame,
  type Size,
} from "./frame";
import { setStageElement } from "./stage-store";
import { activeView, cropTransform, toView } from "./zoom";

const STAGE =
  "relative flex min-h-0 flex-1 items-center justify-center overflow-hidden bg-[radial-gradient(ellipse_at_center,var(--color-ed-panel)_0%,var(--color-ed-page)_70%)] p-[18px]";

/** The output frame at the playhead (design §15): units over the mezzanine plus effects as overlays. */
export function Preview() {
  const { data, isPending, isError } = useEditorDoc();
  if (isError) {
    return (
      <StageMessage icon={<WarningCircle size={22} aria-hidden="true" />} tone="error">
        The preview could not load. Reload the page to try again.
      </StageMessage>
    );
  }
  if (isPending || !data) {
    return (
      <div className={STAGE} aria-busy="true">
        <div className="aspect-video h-full max-h-full max-w-full animate-pulse rounded-[10px] bg-ed-raised" />
        <span className="sr-only">Loading the preview…</span>
      </div>
    );
  }
  if (!data.plan.units.length && !data.plan.effects.title_cards.length) {
    return (
      <StageMessage icon={<FilmSlate size={22} aria-hidden="true" />}>
        {data.readOnly
          ? "This version has no clips."
          : "No clips in this draft. Ask the agent to bring parts of the recording back, or undo the last change."}
      </StageMessage>
    );
  }
  return <PreviewStage editorDoc={data} />;
}

function StageMessage({
  icon,
  tone,
  children,
}: {
  icon: ReactNode;
  tone?: "error";
  children: ReactNode;
}) {
  return (
    <div className={STAGE}>
      <div
        role={tone === "error" ? "alert" : "status"}
        className="flex max-w-sm flex-col items-center gap-2 text-center text-ed-muted"
      >
        <span className={tone === "error" ? "text-ed-danger" : "text-ed-dim"}>{icon}</span>
        {children}
      </div>
    </div>
  );
}

function PreviewStage({ editorDoc }: { editorDoc: EditorDoc }) {
  const { doc, plan, media } = editorDoc;
  const { playhead } = useEditor();
  const stageRef = useRef<HTMLDivElement>(null);
  const videoA = useRef<HTMLVideoElement>(null);
  const videoB = useRef<HTMLVideoElement>(null);
  const [avail, setAvail] = useState<Size>({ w: 0, h: 0 });
  const [videoState, setVideoState] = useState<"loading" | "ready" | "error">("loading");
  const [engine] = useState(
    () =>
      new PlaybackEngine({
        mixer: new WebAudioMixer(),
        onTick: (t) => playhead.tick(t),
        onEnd: () => playhead.setPlaying(false),
        makeAudio: (url) => {
          const a = new Audio(url);
          a.preload = "auto";
          return a;
        },
      }),
  );

  // Fit the frame in whatever space the stage has (also in fullscreen).
  useLayoutEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    setStageElement(el);
    const measure = () => {
      const cs = getComputedStyle(el);
      const padX = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight) || 0;
      const padY = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) || 0;
      setAvail({ w: el.clientWidth - padX, h: el.clientHeight - padY });
    };
    measure();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    ro?.observe(el);
    return () => {
      ro?.disconnect();
      setStageElement(null);
    };
  }, []);

  useEffect(() => {
    engine.setVideos(videoA.current, videoB.current);
    return () => engine.destroy();
  }, [engine]);

  useEffect(() => {
    engine.setPlan(plan, doc.voice.mode);
    if (!engine.playing) engine.seek(playhead.get().t);
  }, [engine, plan, doc.voice.mode, playhead]);

  // Follow the playhead store: seeks from elsewhere jump; play/pause starts and stops the engine.
  useEffect(() => {
    let seen = playhead.seekCount;
    const follow = () => {
      const snap = playhead.get();
      if (playhead.seekCount !== seen) {
        seen = playhead.seekCount;
        engine.seek(snap.t);
      }
      if (snap.playing && !engine.playing) engine.play(snap.t);
      else if (!snap.playing && engine.playing) engine.pause();
    };
    follow();
    return playhead.subscribe(follow);
  }, [engine, playhead]);

  const frame = fitFrame(avail, aspectOf(media, plan.effects.crop));
  const bg = plan.effects.background;
  const scale = frame.h / 1080;
  const inset: CSSProperties = bg.enabled
    ? {
        left: `${bg.padding * 100}%`,
        right: `${bg.padding * 100}%`,
        top: `${bg.padding * 100}%`,
        bottom: `${bg.padding * 100}%`,
        borderRadius: bg.radius * scale,
      }
    : { inset: 0 };

  const videoProps = {
    src: plan.mezz_url,
    muted: true,
    playsInline: true,
    preload: "auto" as const,
    disablePictureInPicture: true,
    className: "absolute inset-0 size-full object-fill",
    onError: () => setVideoState("error"),
  };

  return (
    <div ref={stageRef} className={STAGE} data-testid="preview-stage">
      <div
        className="relative overflow-hidden rounded-[10px] shadow-[0_20px_60px_#0009]"
        style={{ width: frame.w, height: frame.h, background: bg.enabled ? bg.fill : "#000" }}
        role="img"
        aria-label="Preview of the edited video"
      >
        <div className="absolute overflow-hidden bg-black" style={inset}>
          <ZoomLayer plan={plan}>
            <video
              ref={videoA}
              {...videoProps}
              onLoadedData={() => setVideoState("ready")}
              aria-hidden="true"
            />
            <video ref={videoB} {...videoProps} aria-hidden="true" style={{ opacity: 0 }} />
            <ClickRings plan={plan} frameH={frame.h} />
          </ZoomLayer>
          <BlurLayer plan={plan} frameH={frame.h} />
        </div>
        <CaptionLayer plan={plan} doc={doc} frameH={frame.h} />
        <TitleLayer plan={plan} frameH={frame.h} />
        {videoState !== "ready" ? (
          <div className="absolute inset-0 flex items-center justify-center bg-black/60 text-xs text-ed-muted">
            {videoState === "error" ? (
              <span role="alert" className="flex items-center gap-1.5">
                <WarningCircle size={14} className="text-ed-danger" aria-hidden="true" />
                The recording could not be loaded.
              </span>
            ) : (
              <span role="status">Loading video…</span>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ZoomLayer({ plan, children }: { plan: PlaybackPlan; children: ReactNode }) {
  const { t } = usePlayhead();
  const crop = activeView(plan.effects, t);
  return (
    <div
      className="absolute inset-0"
      style={{ transformOrigin: "0 0", transform: cropTransform(crop) }}
      data-testid="zoom-layer"
    >
      {children}
    </div>
  );
}

function BlurLayer({ plan, frameH }: { plan: PlaybackPlan; frameH: number }) {
  const { t } = usePlayhead();
  const view = activeView(plan.effects, t);
  const look = plan.effects.model.blur;
  return activeBlurs(plan, t).map((blur) => {
    const { x, y, w, h } = toView(blur.rect, view);
    return (
      <span
        key={`${blur.id}-${blur.out_start}`}
        aria-hidden="true"
        className="pointer-events-none absolute"
        style={{
          left: `${x * 100}%`,
          top: `${y * 100}%`,
          width: `${w * 100}%`,
          height: `${h * 100}%`,
          backdropFilter: `blur(${look.max_radius * frameH * blur.strength}px)`,
          borderRadius: look.corner_radius * frameH,
        }}
      />
    );
  });
}

function ClickRings({ plan, frameH }: { plan: PlaybackPlan; frameH: number }) {
  const { t } = usePlayhead();
  if (!plan.effects.cursor.highlight) return null;
  const ring = plan.effects.model.click_ring;
  return (
    <>
      {activeClicks(plan, t, ring.dur_s).map(({ click, progress }) => {
        const r = ring.radius * frameH * (0.5 + 0.5 * progress);
        return (
          <span
            key={`${click.out_t}-${click.x}-${click.y}`}
            aria-hidden="true"
            data-testid="click-ring"
            className="pointer-events-none absolute rounded-full"
            style={{
              left: `${click.x * 100}%`,
              top: `${click.y * 100}%`,
              width: r * 2,
              height: r * 2,
              marginLeft: -r,
              marginTop: -r,
              border: `${Math.max(1.5, frameH * 0.004)}px solid ${ring.color}`,
              opacity: 1 - progress,
            }}
          />
        );
      })}
    </>
  );
}

function CaptionLayer({
  plan,
  doc,
  frameH,
}: {
  plan: PlaybackPlan;
  doc: EditDocView;
  frameH: number;
}) {
  const { t } = usePlayhead();
  if (!doc.captions.enabled) return null;
  const cue = activeCaption(plan, t);
  if (!cue) return null;
  const style = plan.effects.model.captions[doc.captions.style];
  const fontPx = style.font_size * frameH;
  const o = Math.max(1, fontPx * 0.06);
  const outline = style.outline
    ? [`${-o}px ${-o}px`, `${o}px ${-o}px`, `${-o}px ${o}px`, `${o}px ${o}px`]
        .map((d) => `${d} 0 ${style.outline}`)
        .join(", ")
    : undefined;
  return (
    <div
      className="pointer-events-none absolute inset-x-0 flex justify-center px-[5%]"
      style={doc.captions.position === "top" ? { top: "6%" } : { bottom: "6%" }}
    >
      <span
        data-testid="caption"
        className="rounded-[0.3em] text-center leading-tight"
        style={{
          fontSize: fontPx,
          fontWeight: style.font_weight,
          textTransform: style.uppercase ? "uppercase" : "none",
          color: style.color,
          background: style.background ?? "transparent",
          padding: style.background ? "0.3em 0.7em" : 0,
          textShadow: outline,
          maxWidth: `${style.max_chars_per_line}ch`,
        }}
      >
        {cue.text}
      </span>
    </div>
  );
}

function TitleLayer({ plan, frameH }: { plan: PlaybackPlan; frameH: number }) {
  const { t } = usePlayhead();
  const card = activeTitle(plan, t);
  if (!card) return null;
  const layout = plan.effects.model.title_card;
  return (
    <div
      data-testid="title-card"
      className="absolute inset-0 flex items-center justify-center px-[8%] text-center"
      style={{
        background: layout.background,
        color: layout.color,
        fontSize: layout.font_size * frameH,
        fontWeight: layout.font_weight,
      }}
    >
      {card.text}
    </div>
  );
}
