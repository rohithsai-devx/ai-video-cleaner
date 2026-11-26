/**
 * The cleaned preview as render will stitch it: `preview.units` laid end to end in output time.
 * Each unit plays its picture pieces (source span at a speed, then a held last frame) while its
 * sound plays from the unit start. Pure, so the player and its tests share one mapping.
 */

export type WalkInputUnit = {
  pieces: { src: number[]; speed?: number; freeze_s?: number }[];
  audio: "source" | "clip" | "silence";
  block_id?: string | null;
  /** Key of the clip in `voice.clips`: the block id, or `block_id#k` for line k of an anchored block. */
  clip_key?: string | null;
  /** Seconds of silence at the unit start before its clip plays (a line's lead-in). */
  audio_offset?: number;
  seconds?: number;
};

export type WalkPiece = {
  src: [number, number];
  speed: number;
  /** Output start of the piece within its unit. */
  offset: number;
  /** Output seconds of motion, then of the held last frame. */
  motion: number;
  hold: number;
};

export type WalkUnit = {
  outStart: number;
  seconds: number;
  audio: WalkInputUnit["audio"];
  blockId: string | null;
  clipKey: string | null;
  audioOffset: number;
  pieces: WalkPiece[];
};

export type Walk = { units: WalkUnit[]; total: number };

export type WalkPosition = {
  unit: number;
  piece: number;
  /** Seconds since the unit started (the clip offset). */
  unitOffset: number;
  /** Where the picture is in the recording; a held frame sits at its piece end. */
  sourceTime: number;
  holding: boolean;
  speed: number;
};

export type WalkVoice =
  | { kind: "ai"; clips: Record<string, { url: string } | null | undefined> }
  | { kind: "original"; url: string | null };

export type WalkCue = { url: string; offset: number; rate: number };

function rateOf(speed: number | undefined): number {
  return speed && Number.isFinite(speed) && speed > 0 ? speed : 1;
}

export function buildWalk(units: WalkInputUnit[]): Walk {
  let outStart = 0;
  const walkUnits = units.map((unit): WalkUnit => {
    let offset = 0;
    const pieces = unit.pieces.map((piece): WalkPiece => {
      const speed = rateOf(piece.speed);
      const src: [number, number] = [piece.src[0] ?? 0, piece.src[1] ?? 0];
      const motion = Math.max(0, src[1] - src[0]) / speed;
      const hold = Math.max(0, piece.freeze_s ?? 0);
      const walkPiece = { src, speed, offset, motion, hold };
      offset += motion + hold;
      return walkPiece;
    });
    // Render pins picture and sound to the unit length; a longer unit holds its last frame.
    const seconds = unit.seconds && unit.seconds > 0 ? unit.seconds : offset;
    const last = pieces[pieces.length - 1];
    if (last && seconds > offset) last.hold += seconds - offset;
    const walkUnit = {
      outStart,
      seconds,
      audio: unit.audio,
      blockId: unit.block_id ?? null,
      clipKey: unit.clip_key ?? null,
      audioOffset: Math.max(0, unit.audio_offset ?? 0),
      pieces,
    };
    outStart += seconds;
    return walkUnit;
  });
  return { units: walkUnits, total: outStart };
}

export function locate(walk: Walk, out: number): WalkPosition | null {
  if (walk.units.length === 0) return null;
  const time = Math.min(Math.max(0, out), walk.total);
  let index = walk.units.findIndex((unit) => time < unit.outStart + unit.seconds);
  if (index < 0) index = walk.units.length - 1;
  const unit = walk.units[index]!;
  const unitOffset = time - unit.outStart;
  let pieceIndex = unit.pieces.findIndex(
    (piece) => unitOffset < piece.offset + piece.motion + piece.hold,
  );
  if (pieceIndex < 0) pieceIndex = unit.pieces.length - 1;
  const piece = unit.pieces[pieceIndex];
  if (!piece) {
    return { unit: index, piece: 0, unitOffset, sourceTime: 0, holding: true, speed: 1 };
  }
  const into = unitOffset - piece.offset;
  const holding = into >= piece.motion;
  return {
    unit: index,
    piece: pieceIndex,
    unitOffset,
    sourceTime: holding ? piece.src[1] : piece.src[0] + into * piece.speed,
    holding,
    speed: piece.speed,
  };
}

/** The first output moment showing this source time; removed source jumps to the next piece. */
export function sourceToOutput(walk: Walk, source: number): number {
  let next: number | null = null;
  for (const unit of walk.units) {
    for (const piece of unit.pieces) {
      const pieceOut = unit.outStart + piece.offset;
      if (source >= piece.src[0] && source < piece.src[1]) {
        return pieceOut + (source - piece.src[0]) / piece.speed;
      }
      if (piece.src[0] > source && (next === null || pieceOut < next)) next = pieceOut;
    }
  }
  return next ?? walk.total;
}

/**
 * What the voice element plays at a position, or null for nothing. An AI voice unit plays its
 * clip after its lead-in (`audioOffset`), so the cue is null (silence) until the lead-in ends.
 */
export function audioCue(walk: Walk, position: WalkPosition, voice: WalkVoice): WalkCue | null {
  const unit = walk.units[position.unit];
  if (!unit || unit.audio === "silence") return null;
  if (voice.kind === "ai" && unit.audio === "clip") {
    const key = unit.clipKey ?? unit.blockId;
    const clip = key ? voice.clips[key] : null;
    const offset = position.unitOffset - unit.audioOffset;
    return clip && offset >= 0 ? { url: clip.url, offset, rate: 1 } : null;
  }
  if (voice.kind === "original" && voice.url && !position.holding) {
    return { url: voice.url, offset: position.sourceTime, rate: position.speed };
  }
  return null;
}
