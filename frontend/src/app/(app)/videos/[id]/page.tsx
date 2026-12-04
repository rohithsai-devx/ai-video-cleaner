import type { Metadata } from "next";
import { VideoRoute } from "./video-route";

export const metadata: Metadata = { title: "Editor · Stepwise" };

export default async function VideoPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <VideoRoute id={id} />;
}
