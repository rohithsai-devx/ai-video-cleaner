"use client";

import { RawShareCard } from "@/features/shares/raw-share-card";
import { VideoScreen } from "@/features/videos/video-screen";

export function VideoWithShare({ id }: { id: string }) {
  return (
    <VideoScreen
      id={id}
      renderShare={(video) => (
        <RawShareCard
          videoId={video.id}
          status={video.status}
          originalUrl={video.playback_url}
          downloadUrl={video.original_download_url}
        />
      )}
    />
  );
}
