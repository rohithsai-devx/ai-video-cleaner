import type { ChatEvent, VideoEvent } from "@/api/types";

/** In-memory pub/sub behind the two SSE streams (chat and video events). */
type Listener<T> = (event: T) => void;

class Channel<T> {
  private listeners = new Set<Listener<T>>();
  emit(event: T): void {
    for (const l of [...this.listeners]) l(event);
  }
  subscribe(l: Listener<T>): () => void {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  }
  get size(): number {
    return this.listeners.size;
  }
}

const videoChannels = new Map<string, Channel<VideoEvent>>();
const chatChannels = new Map<string, Channel<ChatEvent>>();

function channel<T>(map: Map<string, Channel<T>>, key: string): Channel<T> {
  let c = map.get(key);
  if (!c) {
    c = new Channel<T>();
    map.set(key, c);
  }
  return c;
}

export const videoBus = (videoId: string) => channel(videoChannels, videoId);
export const chatBus = (chatId: string) => channel(chatChannels, chatId);

export function emitVideo(videoId: string, event: VideoEvent): void {
  videoBus(videoId).emit(event);
}

export function resetBus(): void {
  videoChannels.clear();
  chatChannels.clear();
}
