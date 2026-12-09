"use client";

import { ThemeToggle } from "@/ui/theme-toggle";
import { Wordmark } from "@/ui/wordmark";

import {
  DotsThree,
  MagnifyingGlass,
  PencilSimple,
  Trash,
  VideoCamera,
} from "@phosphor-icons/react";
import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type RefObject,
} from "react";
import { $api, asSchema, fetchClient } from "@/api/client";
import { signOut as endSession } from "@/api/session";
import type { Video } from "@/api/types";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { Skeleton } from "@/ui/skeleton";
import { cardMeta } from "./card-meta";
import { removeVideo, replaceVideo, type LibraryData } from "./library-cache";
import { formatDuration, statusBadge, videoHref } from "./video-status";

const PAGE_SIZE = 12;
const FAILED_LABEL: Record<Video["failed_runs"][number], string> = {
  preprocess: "Preparing the recording failed",
  draft: "The first draft failed",
  render: "An export failed",
  voice: "Narration failed",
};
const LIST_KEY = ["videos", "list"];
const TITLE_MAX = 200;

function initials(name: string | null | undefined, email: string | undefined): string {
  const source = (name?.trim() || email || "?").split(/[\s@.]+/).filter(Boolean);
  return source
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("");
}

function TopBar() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const me = $api.useQuery("get", "/me");
  const [menu, setMenu] = useState(false);
  const menuId = useId();
  const menuWrap = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const user = me.data?.user;

  useEffect(() => {
    if (!menu) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setMenu(false);
        trigger.current?.focus();
      }
    }
    function onPointer(e: PointerEvent) {
      if (!menuWrap.current?.contains(e.target as Node)) setMenu(false);
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [menu]);

  async function signOut() {
    await endSession();
    queryClient.clear();
    router.push("/sign-in");
  }

  return (
    <header className="flex min-h-16 flex-wrap items-center gap-2 border-b border-line bg-ed-chrome sm:gap-3 px-4 py-2 sm:px-8">
      <Wordmark />
      <nav aria-label="Main" className="hidden gap-1 text-sm sm:ml-6 sm:flex">
        <Link
          href="/library"
          aria-current="page"
          className="rounded-xl bg-sunken px-3 py-2 font-medium text-ink"
        >
          Library
        </Link>
      </nav>
      <div className="flex-1" />
      <Link
        href="/record"
        className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-action px-3 text-sm sm:px-4 font-medium text-on-action hover:bg-action-hover"
      >
        <span className="size-2.5 rounded-full bg-record" aria-hidden="true" />
        New recording
      </Link>
      <div ref={menuWrap} className="relative">
        <button
          ref={trigger}
          type="button"
          aria-controls={menuId}
          aria-label={user?.name || user?.email || "Account"}
          aria-expanded={menu}
          onClick={() => setMenu((m) => !m)}
          className="inline-flex size-9 items-center justify-center rounded-full bg-accent-soft sm:size-11 text-[13px] font-semibold text-ink"
        >
          {me.data ? initials(user?.name, user?.email) : ""}
        </button>
        {menu ? (
          <div
            id={menuId}
            className="absolute right-0 top-12 z-10 flex min-w-48 flex-col gap-1 rounded-2xl border border-line bg-surface p-2 shadow-lg"
          >
            <p className="truncate px-3 py-1 text-xs text-muted">{user?.email}</p>
            <Button variant="ghost" onClick={signOut} className="justify-start">
              Sign out
            </Button>
          </div>
        ) : null}
      </div>
      <ThemeToggle />
    </header>
  );
}

export function LibraryScreen() {
  const [query, setQuery] = useState("");
  const [now] = useState(() => new Date());
  const qc = useQueryClient();
  const videos = useInfiniteQuery({
    queryKey: LIST_KEY,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await fetchClient.GET("/videos", {
        params: { query: { limit: PAGE_SIZE, cursor: pageParam } },
      });
      if (error || !data) throw new Error("Could not load videos");
      return { ...data, items: data.items.map((v) => asSchema("Video", v)) };
    },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  const all = videos.data?.pages.flatMap((p) => p.items) ?? [];
  const needle = query.trim().toLowerCase();
  const items = needle ? all.filter((v) => v.title.toLowerCase().includes(needle)) : all;

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <TopBar />
      <main className="mx-auto flex max-w-[1280px] flex-col gap-7 px-4 py-10 sm:px-8">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-line pb-5">
          <h1 className="font-sans text-3xl font-semibold tracking-tight">Library</h1>
          <label className="flex h-10 w-full items-center gap-2 rounded-lg border border-line-strong bg-surface px-3 text-muted focus-within:border-link sm:w-64">
            <MagnifyingGlass size={16} aria-hidden="true" />
            <span className="sr-only">Search videos</span>
            <input
              type="search"
              name="query"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search videos…"
              className="min-w-0 flex-1 bg-transparent text-sm text-ink placeholder:text-faint focus:outline-none"
            />
          </label>
        </div>

        {videos.isPending ? (
          <div
            aria-label="Loading videos"
            className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-6"
          >
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i} className="flex flex-col gap-3">
                <Skeleton className="aspect-[16/10] rounded-2xl" />
                <Skeleton className="h-4 w-3/4" />
                <Skeleton className="h-4 w-1/3" />
              </div>
            ))}
          </div>
        ) : videos.isError ? (
          <div role="alert" className="flex flex-col items-start gap-3">
            <p className="text-sm text-danger">Could not load your videos.</p>
            <Button variant="secondary" onClick={() => videos.refetch()}>
              Try again
            </Button>
          </div>
        ) : all.length === 0 ? (
          <div className="flex flex-col items-start gap-4 rounded-3xl border border-line bg-surface p-10">
            <h2 className="text-2xl">No recordings yet</h2>
            <p className="text-sm text-muted">
              Record your screen and the agent drafts a cleaned video for you to edit.
            </p>
            <Link
              href="/record"
              className="inline-flex min-h-11 items-center rounded-lg bg-action px-5 text-sm font-medium text-on-action hover:bg-action-hover"
            >
              New recording
            </Link>
          </div>
        ) : (
          <>
            {items.length === 0 ? (
              <p className="text-sm text-muted">No videos match your search.</p>
            ) : null}
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-6">
              {items.map((v) => (
                <li key={v.id}>
                  <VideoCard
                    video={v}
                    now={now}
                    onRenamed={(updated) =>
                      qc.setQueryData<LibraryData>(LIST_KEY, (d) => replaceVideo(d, updated))
                    }
                    onDeleted={() =>
                      qc.setQueryData<LibraryData>(LIST_KEY, (d) => removeVideo(d, v.id))
                    }
                  />
                </li>
              ))}
            </ul>
            {videos.hasNextPage ? (
              <div>
                <Button
                  variant="secondary"
                  onClick={() => videos.fetchNextPage()}
                  disabled={videos.isFetchingNextPage}
                >
                  {videos.isFetchingNextPage ? "Loading…" : "Load more"}
                </Button>
              </div>
            ) : null}
          </>
        )}
      </main>
    </div>
  );
}

function VideoCard({
  video,
  now,
  onRenamed,
  onDeleted,
}: {
  video: Video;
  now: Date;
  onRenamed: (video: Video) => void;
  onDeleted: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rename = $api.useMutation("patch", "/videos/{video_id}");
  const remove = $api.useMutation("delete", "/videos/{video_id}");
  const retry = $api.useMutation("post", "/videos/{video_id}/retry");
  const menuButton = useRef<HTMLButtonElement>(null);
  const badge = statusBadge(video);
  const dur = formatDuration(video.duration_s);
  const href = videoHref(video);
  const path = { params: { path: { video_id: video.id } } };

  function saveTitle(title: string) {
    const next = title.trim();
    if (!next || next === video.title) {
      setRenaming(false);
      return;
    }
    setError(null);
    rename.mutate(
      { ...path, body: { title: next } },
      {
        onSuccess: (data) => {
          setRenaming(false);
          onRenamed(asSchema("Video", data));
        },
        onError: () => setError("Could not rename this video."),
      },
    );
  }

  function deleteVideo() {
    setConfirmDelete(false);
    setError(null);
    remove.mutate(path, {
      onSuccess: onDeleted,
      onError: () => setError("Could not delete this video."),
    });
  }

  function retryFailed() {
    setError(null);
    retry.mutate(path, {
      onSuccess: (data) => onRenamed(asSchema("Video", data)),
      onError: () => setError("Could not retry this video."),
    });
  }

  return (
    <article
      className="flex h-full flex-col rounded-xl border border-line bg-surface transition-colors hover:border-line-strong"
      aria-busy={remove.isPending || undefined}
    >
      <Link
        href={href}
        tabIndex={-1}
        aria-hidden="true"
        className="relative block aspect-video overflow-hidden rounded-t-xl border-b border-line bg-sunken"
      >
        {video.poster_url ? (
          // eslint-disable-next-line @next/next/no-img-element -- signed, short-lived GCS URL; next/image cannot cache it
          <img
            src={video.poster_url}
            alt=""
            width={1280}
            height={800}
            loading="lazy"
            className="size-full object-cover"
          />
        ) : (
          <span className="flex size-full items-center justify-center text-faint">
            <VideoCamera size={32} aria-hidden />
          </span>
        )}
        {dur ? (
          <span className="absolute bottom-2.5 right-2.5 rounded-md bg-black/80 px-2 py-0.5 font-mono text-xs text-white">
            {dur}
          </span>
        ) : null}
      </Link>
      <div className="flex items-start gap-2 px-4 py-3">
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          {renaming ? (
            <TitleInput
              initial={video.title}
              busy={rename.isPending}
              onSave={saveTitle}
              onCancel={() => {
                setRenaming(false);
                menuButton.current?.focus();
              }}
            />
          ) : (
            <Link
              href={href}
              className="line-clamp-2 break-words text-[15px] font-medium leading-snug text-ink no-underline hover:underline"
            >
              {video.title}
            </Link>
          )}
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted">
            <Badge tone={badge.tone}>{badge.label}</Badge>
            <span>{cardMeta(video, now)}</span>
          </div>
          {video.failed_runs.length ? (
            <div className="flex flex-wrap items-center gap-2 text-[13px] text-danger">
              <span>{video.failed_runs.map((run) => FAILED_LABEL[run]).join(" · ")}</span>
              <Button
                variant="secondary"
                onClick={retryFailed}
                disabled={retry.isPending}
                aria-label={`Retry ${video.title}`}
              >
                {retry.isPending ? "Retrying…" : "Retry"}
              </Button>
            </div>
          ) : null}
          {error ? (
            <p role="alert" className="text-[13px] text-danger">
              {error}
            </p>
          ) : null}
        </div>
        <CardMenu
          triggerRef={menuButton}
          title={video.title}
          disabled={remove.isPending}
          onRename={() => {
            setError(null);
            setRenaming(true);
          }}
          onDelete={() => setConfirmDelete(true)}
        />
      </div>
      <ConfirmDialog
        open={confirmDelete}
        title={`Delete “${video.title}”?`}
        description="The recording, its drafts and versions are deleted for good."
        confirmLabel="Delete video"
        cancelLabel="Keep it"
        danger
        onCancel={() => setConfirmDelete(false)}
        onConfirm={deleteVideo}
      />
    </article>
  );
}

function TitleInput({
  initial,
  busy,
  onSave,
  onCancel,
}: {
  initial: string;
  busy: boolean;
  onSave: (title: string) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(initial);
  const ref = useRef<HTMLInputElement>(null);
  // Set once Enter or Escape has decided; the blur that follows (disabling, unmounting) is not a second save.
  const settled = useRef(false);
  useEffect(() => {
    ref.current?.focus();
    ref.current?.select();
  }, []);
  // A failed save leaves the input open: let the next Enter or blur try again.
  useEffect(() => {
    if (!busy) settled.current = false;
  }, [busy]);

  function finish(action: () => void) {
    if (settled.current) return;
    settled.current = true;
    action();
  }

  function onKeyDown(e: ReactKeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      e.preventDefault();
      finish(() => onSave(value));
    } else if (e.key === "Escape") {
      e.preventDefault();
      finish(onCancel);
    }
  }

  return (
    <input
      ref={ref}
      aria-label="Video title"
      value={value}
      maxLength={TITLE_MAX}
      disabled={busy}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={onKeyDown}
      onBlur={() => finish(() => onSave(value))}
      className="min-h-9 rounded-lg border border-line-strong bg-surface px-2.5 text-[15px] font-medium text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
    />
  );
}

function CardMenu({
  triggerRef,
  title,
  disabled,
  onRename,
  onDelete,
}: {
  triggerRef: RefObject<HTMLButtonElement | null>;
  title: string;
  disabled: boolean;
  onRename: () => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const wrap = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    first.current?.focus();
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    function onPointer(e: PointerEvent) {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open, triggerRef]);

  function choose(action: () => void) {
    setOpen(false);
    action();
  }

  function onMenuKey(e: ReactKeyboardEvent<HTMLDivElement>) {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const items = [...(wrap.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    const next = (i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[next]?.focus();
  }

  const item =
    "flex min-h-10 w-full items-center gap-2.5 rounded-lg px-3 text-left text-sm hover:bg-sunken focus-visible:bg-sunken focus-visible:outline-none";

  return (
    <div ref={wrap} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label={`Actions for ${title}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex size-11 shrink-0 items-center justify-center rounded-xl text-muted hover:bg-sunken hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink disabled:opacity-50"
      >
        <DotsThree size={20} weight="bold" aria-hidden />
      </button>
      {open ? (
        <div
          id={menuId}
          role="menu"
          aria-label={`Actions for ${title}`}
          onKeyDown={onMenuKey}
          className="absolute right-0 top-12 z-10 flex min-w-40 flex-col gap-0.5 rounded-xl border border-line bg-surface p-1.5 shadow-lg"
        >
          <button
            ref={first}
            type="button"
            role="menuitem"
            className={item}
            onClick={() => choose(onRename)}
          >
            <PencilSimple size={16} aria-hidden />
            Rename
          </button>
          <button
            type="button"
            role="menuitem"
            className={`${item} text-danger`}
            onClick={() => choose(onDelete)}
          >
            <Trash size={16} aria-hidden />
            Delete
          </button>
        </div>
      ) : null}
    </div>
  );
}
