import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MediaPlayer } from "./media-player";

const segments = [
  { start: 10, end: 20, kind: "removed" as const, label: "Long pause removed" },
  { start: 30, end: 50, kind: "speed" as const, speed: 2, label: "Slow page sped up" },
];

let currentTime = 0;
const media = vi.hoisted(() => ({ play: vi.fn(), pause: vi.fn() }));

function setCurrentTime(video: HTMLVideoElement, time: number) {
  currentTime = time;
  Object.defineProperty(video, "currentTime", {
    configurable: true,
    get: () => currentTime,
    set: (value: number) => {
      currentTime = value;
    },
  });
}

describe("MediaPlayer", () => {
  beforeEach(() => {
    currentTime = 0;
    media.play.mockReset().mockResolvedValue(undefined);
    media.pause.mockReset();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(media.play);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(media.pause);
  });

  it("uses custom transport and exposes named play controls without native controls", () => {
    render(
      <MediaPlayer src="/recording.mp4" duration={60} mode="file" badge="Original recording" />,
    );
    const video = screen.getByLabelText("Original recording") as HTMLVideoElement;

    expect(video).not.toHaveAttribute("controls");
    expect(screen.getByRole("button", { name: "Back 5 seconds" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Forward 5 seconds" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(media.play).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
  });

  it("supports Space and K play keys and arrow-key seeks from the video", () => {
    render(<MediaPlayer src="/recording.mp4" duration={60} mode="file" onTime={vi.fn()} />);
    const video = screen.getByLabelText("Video player") as HTMLVideoElement;
    setCurrentTime(video, 20);
    fireEvent.timeUpdate(video);

    fireEvent.keyDown(video, { key: " " });
    expect(media.play).toHaveBeenCalledOnce();
    fireEvent.keyDown(video, { key: "k" });
    expect(media.pause).toHaveBeenCalledOnce();

    fireEvent.keyDown(video, { key: "ArrowLeft" });
    expect(video.currentTime).toBe(15);
    fireEvent.keyDown(video, { key: "ArrowRight" });
    expect(video.currentTime).toBe(20);
  });

  it("skips removed spans, applies speed spans, and maps the clock to output time", () => {
    const onTime = vi.fn();
    const props = {
      src: "/recording.mp4",
      duration: 100,
      segments,
      onTime,
    };
    const { rerender } = render(<MediaPlayer {...props} mode="cleaned-preview" />);
    const video = screen.getByLabelText("Video player") as HTMLVideoElement;
    setCurrentTime(video, 15);
    fireEvent.timeUpdate(video);
    expect(video.currentTime).toBe(20);
    expect(onTime).toHaveBeenLastCalledWith(20);

    setCurrentTime(video, 40);
    fireEvent.timeUpdate(video);
    expect(video.playbackRate).toBe(2);
    expect(screen.getByText("0:25 of the cleaned video · skips removed parts")).toBeInTheDocument();
    expect(onTime).toHaveBeenLastCalledWith(40);
    expect(screen.getByText("2×")).toBeInTheDocument();

    rerender(<MediaPlayer {...props} mode="file" />);
    expect(video.playbackRate).toBe(1);
    expect(video.currentTime).toBe(40);
  });

  it("maps cleaned-preview seeks back to source time and seeks to chapter marks", () => {
    render(
      <MediaPlayer
        src="/recording.mp4"
        duration={100}
        mode="cleaned-preview"
        segments={segments}
        chapters={[{ title: "Billing page", start: 30 }]}
      />,
    );
    const video = screen.getByLabelText("Video player") as HTMLVideoElement;
    const seek = screen.getByRole("slider", { name: "Seek" });

    fireEvent.change(seek, { target: { value: "25" } });
    expect(video.currentTime).toBe(40);

    fireEvent.click(screen.getByRole("button", { name: "Jump to Billing page at 0:30" }));
    expect(video.currentTime).toBe(30);
  });

  it("shows removed-span shading in file mode without skipping", () => {
    render(<MediaPlayer src="/recording.mp4" duration={60} mode="file" segments={segments} />);
    const video = screen.getByLabelText("Video player") as HTMLVideoElement;
    const removed = screen.getByLabelText("Removed in the cleaned version · long pause removed");
    setCurrentTime(video, 15);
    fireEvent.timeUpdate(video);

    expect(removed).toBeInTheDocument();
    expect(video.currentTime).toBe(15);
  });

  it("seeks again when the same time is requested twice", () => {
    const { rerender } = render(
      <MediaPlayer src="/recording.mp4" duration={60} mode="file" seekTo={{ time: 12 }} />,
    );
    const video = screen.getByLabelText("Video player") as HTMLVideoElement;
    setCurrentTime(video, 12);
    rerender(<MediaPlayer src="/recording.mp4" duration={60} mode="file" seekTo={{ time: 12 }} />);
    video.currentTime = 30;
    rerender(<MediaPlayer src="/recording.mp4" duration={60} mode="file" seekTo={{ time: 12 }} />);
    expect(video.currentTime).toBe(12);
  });

  it("uses the played file's own length once its metadata loads", () => {
    render(<MediaPlayer src="/cleaned.mp4" duration={40} mode="file" />);
    const video = screen.getByLabelText("Video player") as HTMLVideoElement;
    Object.defineProperty(video, "duration", { configurable: true, value: 52 });
    fireEvent.loadedMetadata(video);
    expect(screen.getByRole("slider", { name: "Seek" })).toHaveAttribute("max", "52");
  });

  it("walks the render plan: clip from 0 on the audio, output seeks map to source, flips keep position", () => {
    const plan = [
      {
        pieces: [{ src: [10, 14], speed: 1, freeze_s: 0 }],
        audio: "clip" as const,
        block_id: "b1",
        seconds: 4,
      },
      {
        pieces: [{ src: [20, 24], speed: 2, freeze_s: 0 }],
        audio: "silence" as const,
        block_id: null,
        seconds: 2,
      },
    ];
    const ai = { kind: "ai" as const, clips: { b1: { url: "/clip-1.wav" } } };
    const onTime = vi.fn();
    const { rerender } = render(
      <MediaPlayer
        src="/video.mp4"
        duration={60}
        mode="cleaned-preview"
        badge="Cleaned · AI voice"
        voice={ai}
        plan={plan}
        onTime={onTime}
      />,
    );
    const video = screen.getByLabelText("Cleaned · AI voice") as HTMLVideoElement;
    setCurrentTime(video, 0);
    expect(video.muted).toBe(true);
    expect(screen.getByRole("slider", { name: "Seek" })).toHaveAttribute("max", "6");

    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    const audio = screen.getByTestId("voice-audio") as HTMLAudioElement;
    expect(audio.getAttribute("src")).toBe("/clip-1.wav");

    fireEvent.change(screen.getByRole("slider", { name: "Seek" }), { target: { value: "5" } });
    expect(currentTime).toBe(22);
    expect(onTime).toHaveBeenLastCalledWith(22);

    fireEvent.change(screen.getByRole("slider", { name: "Seek" }), { target: { value: "2" } });
    rerender(
      <MediaPlayer
        src="/video.mp4"
        duration={60}
        mode="cleaned-preview"
        badge="Cleaned · My voice"
        voice={{ kind: "original", url: "/audio.wav" }}
        plan={plan}
        onTime={onTime}
      />,
    );
    expect(audio.getAttribute("src")).toBe("/audio.wav");
    expect(currentTime).toBe(12);
    expect(screen.getByText(/^0:02 of the cleaned video/)).toBeInTheDocument();
  });

  it("starts a line clip when its lead-in ends and switches clips between lines of one block", () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance", "Date"] });
    try {
      const plan = [
        {
          pieces: [{ src: [0, 1], speed: 1, freeze_s: 0 }],
          audio: "clip" as const,
          block_id: "b1",
          clip_key: "b1#0",
          seconds: 1,
        },
        {
          pieces: [{ src: [1, 3], speed: 1, freeze_s: 0 }],
          audio: "clip" as const,
          block_id: "b1",
          clip_key: "b1#1",
          audio_offset: 0.3,
          seconds: 2,
        },
      ];
      const ai = {
        kind: "ai" as const,
        clips: { "b1#0": { url: "/line-0.wav" }, "b1#1": { url: "/line-1.wav" } },
      };
      render(
        <MediaPlayer
          src="/video.mp4"
          duration={60}
          mode="cleaned-preview"
          badge="Cleaned · AI voice"
          voice={ai}
          plan={plan}
        />,
      );
      const audio = screen.getByTestId("voice-audio") as HTMLAudioElement;
      fireEvent.click(screen.getByRole("button", { name: "Play" }));
      expect(audio.getAttribute("src")).toBe("/line-0.wav");

      // Into line 2's lead-in: the first line's clip stops and nothing new starts yet.
      act(() => vi.advanceTimersByTime(1120));
      expect(audio.getAttribute("src")).toBe("/line-0.wav");
      media.play.mockClear();

      // The lead-in ends part-way through the unit: line 2's clip starts from its beginning.
      act(() => vi.advanceTimersByTime(320));
      expect(audio.getAttribute("src")).toBe("/line-1.wav");
      expect(audio.currentTime).toBeLessThan(0.3);
      expect(media.play).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});
