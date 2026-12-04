/**
 * The sample recording and its stills, served by the dev bundler as static assets: Turbopack (and Vite
 * in tests) turn `new URL("./x", import.meta.url)` into an asset URL (`/_next/static/media/...` in
 * `next dev`), which answers Range requests, so the <video> element streams and seeks it directly.
 * Nothing here is in public/, and production builds never include frontend/mocks.
 */
export const SAMPLE_MP4_URL = new URL("./media/sample.mp4", import.meta.url).href;
export const POSTER_URL = new URL("./media/poster.jpg", import.meta.url).href;

/** 640x360 stills of the sample at these source seconds (for tool_result frames). */
const FRAME_URLS: Record<number, string> = {
  13: new URL("./media/frames/f0013.jpg", import.meta.url).href,
  21: new URL("./media/frames/f0021.jpg", import.meta.url).href,
  36: new URL("./media/frames/f0036.jpg", import.meta.url).href,
  69: new URL("./media/frames/f0069.jpg", import.meta.url).href,
  72: new URL("./media/frames/f0072.jpg", import.meta.url).href,
  79: new URL("./media/frames/f0079.jpg", import.meta.url).href,
  135: new URL("./media/frames/f0135.jpg", import.meta.url).href,
  138: new URL("./media/frames/f0138.jpg", import.meta.url).href,
};

/** Up to `max` still URLs inside [a, b] (nearest stills when none fall inside). */
export function framesIn(a: number, b: number, max = 3): string[] {
  const seconds = Object.keys(FRAME_URLS).map(Number);
  const inside = seconds.filter((t) => t >= a && t <= b);
  const picked = inside.length
    ? inside
    : seconds.sort((x, y) => Math.abs(x - a) - Math.abs(y - a)).slice(0, 2);
  return picked.slice(0, max).map((t) => FRAME_URLS[t]!);
}

/** Voice sample files that really exist in public/voice-samples. */
export function voiceSampleUrl(voiceId: string): string {
  return `/voice-samples/${voiceId}.mp3`;
}
