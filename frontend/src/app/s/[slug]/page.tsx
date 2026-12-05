import { ThemeToggle } from "@/ui/theme-toggle";
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { cache, type ReactNode } from "react";
import type { components } from "@/api/generated/schema";
import { upstreamFetch } from "@/lib/server/upstream";

type SharePublic = components["schemas"]["SharePublic"];

type ShareReady = { state: "ready"; share: SharePublic };
type SharePending = { state: "pending" };
type ShareFailed = { state: "failed" };
type ShareLookup = ShareReady | SharePending | ShareFailed | null;

/** The public share body, or null when it does not have the SharePublic shape. */
function readShare(body: unknown): SharePublic | null {
  if (typeof body !== "object" || body === null) return null;
  if (!("title" in body) || typeof body.title !== "string") return null;
  if (!("playback_url" in body) || typeof body.playback_url !== "string") return null;
  const poster = "poster_url" in body ? body.poster_url : null;
  if (poster !== null && poster !== undefined && typeof poster !== "string") return null;
  return { title: body.title, playback_url: body.playback_url, poster_url: poster ?? null };
}

function readCleanedUnavailable(body: unknown): "pending" | "failed" | null {
  if (typeof body !== "object" || body === null) return null;
  if (!("code" in body) || body.code !== "cleaned_not_available") return null;
  if (!("status" in body) || (body.status !== "pending" && body.status !== "failed")) return null;
  return body.status;
}

const loadShare = cache(async (slug: string): Promise<ShareLookup> => {
  const res = await upstreamFetch(`/s/${encodeURIComponent(slug)}`, {
    headers: { accept: "application/json" },
  });
  if (res.status === 404) return null;
  if (res.status === 409) {
    const phase = readCleanedUnavailable(await res.json());
    if (phase === "pending") return { state: "pending" };
    if (phase === "failed") return { state: "failed" };
    throw new Error("share lookup returned an unexpected 409 body");
  }
  if (!res.ok) throw new Error(`share lookup failed: ${res.status}`);
  const share = readShare(await res.json());
  if (!share) throw new Error("share lookup returned an unexpected body");
  return { state: "ready", share };
});

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  const loaded = await loadShare(slug);
  if (!loaded) return { title: "Video not found" };
  if (loaded.state === "pending") return { title: "Preparing video" };
  if (loaded.state === "failed") return { title: "Video unavailable" };
  return {
    title: loaded.share.title,
    openGraph: {
      title: loaded.share.title,
      type: "video.other",
      videos: [{ url: loaded.share.playback_url }],
      ...(loaded.share.poster_url ? { images: [{ url: loaded.share.poster_url }] } : {}),
    },
  };
}

function ShareChrome({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-surface text-ink">
      <header className="flex h-15 items-center justify-between border-b border-line px-4 sm:px-8">
        <span className="text-[15px] font-semibold">Stepwise</span>
        <Link href="/" className="text-sm text-muted no-underline hover:text-ink">
          Record your own
        </Link>
        <ThemeToggle className="ml-auto" />
      </header>
      <main className="mx-auto flex max-w-[1240px] flex-col gap-4 px-4 py-8 sm:px-8">
        {children}
      </main>
    </div>
  );
}

export default async function PublicSharePage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const loaded = await loadShare(slug);
  if (!loaded) notFound();

  if (loaded.state === "pending") {
    return (
      <ShareChrome>
        <div className="flex aspect-video w-full items-center justify-center rounded-2xl bg-black/90 text-center text-muted">
          <p className="m-0 text-lg">
            This cleaned video is still rendering. Check back in a moment.
          </p>
        </div>
      </ShareChrome>
    );
  }

  if (loaded.state === "failed") {
    return (
      <ShareChrome>
        <div className="flex aspect-video w-full items-center justify-center rounded-2xl bg-black/90 text-center text-muted">
          <p className="m-0 text-lg">This cleaned video is not available to watch.</p>
        </div>
      </ShareChrome>
    );
  }

  const { share } = loaded;
  return (
    <ShareChrome>
      <video
        controls
        playsInline
        preload="metadata"
        src={share.playback_url}
        poster={share.poster_url ?? undefined}
        className="aspect-video w-full rounded-2xl bg-black"
      />
      <h1 className="m-0 text-2xl font-semibold">{share.title}</h1>
    </ShareChrome>
  );
}
