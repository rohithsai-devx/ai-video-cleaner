import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { writeFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import type { components } from "../src/api/generated/schema";
import type { DraftView, ShareLink, VersionListItem, Video } from "../src/api/types";

// Run against Next, Postgres, Redis, fake-GCS and the worker. The silent source needs no speech provider.
test.skip(process.env.STEPWISE_E2E !== "1", "requires a running API, worker and storage emulator");
test.use({ channel: "chromium" });

test("a recording becomes an editable, exportable version and signed-out share", async ({
  browser,
  request,
}, testInfo) => {
  test.setTimeout(150_000);
  const title = `Stepwise recording ${randomUUID().slice(0, 8)}`;
  const origin = new URL(testInfo.project.use.baseURL ?? "http://localhost:3000").origin;
  const headers = { origin };
  const email = `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;
  const registered = await request.post("/api/auth/signup", {
    headers,
    data: { email, password: "correct-horse-battery", name: "E2E User" },
  });
  expect(registered.status()).toBe(204);
  const page = await browser.newPage({ baseURL: origin });
  await page.goto("/sign-in");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill("correct-horse-battery");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/library$/);
  const recording = execFileSync(
    "ffmpeg",
    [
      "-v",
      "error",
      "-f",
      "lavfi",
      "-i",
      "testsrc2=size=320x180:rate=12:duration=4",
      "-c:v",
      "libvpx",
      "-an",
      "-f",
      "webm",
      "pipe:1",
    ],
    { timeout: 15_000 },
  );
  const created = await page.request.post("/api/videos", { data: { title }, headers });
  expect(created.status()).toBe(201);
  const { video_id: videoId, upload_url: uploadUrl } =
    (await created.json()) as components["schemas"]["VideoCreated"];
  const api = `/api/videos/${videoId}`;
  const upload = await page.evaluate(
    async ({ url, bytes }) => {
      const body = new Uint8Array(bytes);
      const response = await fetch(url, {
        method: "PUT",
        headers: { "Content-Range": `bytes 0-${body.length - 1}/${body.length}` },
        body: new Blob([body], { type: "video/webm" }),
      });
      return response.status;
    },
    { url: uploadUrl, bytes: Array.from(recording) },
  );
  expect(upload).toBeGreaterThanOrEqual(200);
  expect(upload).toBeLessThan(300);
  const confirm = await page.request.post(`${api}/uploaded`, { headers });
  expect(confirm.status()).toBe(202);

  await page.goto(`/videos/${videoId}`);
  await expect(page.getByTestId("preview-stage")).toBeVisible({ timeout: 60_000 });
  await expect
    .poll(() =>
      page
        .locator("video")
        .first()
        .evaluate((video: HTMLVideoElement) => video.readyState),
    )
    .toBeGreaterThan(0);
  const draftResponse = await page.request.get(`${api}/draft`);
  await expect(draftResponse).toBeOK();
  const draft = (await draftResponse.json()) as DraftView;
  expect(draft.rev).toBe(1);
  expect(draft.base_version_id).toBeTruthy();
  expect(draft.playback.units.length).toBeGreaterThan(0);
  const videoResponse = await page.request.get(api);
  await expect(videoResponse).toBeOK();
  const video = (await videoResponse.json()) as Video;
  expect(video.head_version_n).toBe(1);
  expect(video.playback_url).toBeTruthy();
  const raw = await page.request.get(video.playback_url!);
  await expect(raw).toBeOK();
  expect((await raw.body()).equals(recording)).toBe(true);

  const clipName = "Persisted intro";
  const versionName = "Browser regression version";
  await page.getByRole("button", { name: "Rename clip 1", exact: true }).click();
  const rename = page.getByRole("textbox", { name: "Name for clip 1", exact: true });
  await rename.fill(clipName);
  await rename.press("Enter");
  await page.getByRole("button", { name: "Save version", exact: true }).click();
  const save = page.getByRole("dialog", { name: "Save version" });
  await save.getByRole("textbox").fill(versionName);
  await save.getByRole("button", { name: "Save", exact: true }).click();
  await expect(save).toBeHidden();
  const versionsResponse = await page.request.get(`${api}/versions`);
  await expect(versionsResponse).toBeOK();
  const versions = (await versionsResponse.json()) as VersionListItem[];
  const saved = versions.find((version) => version.name === versionName);
  expect(saved?.n).toBe(2);
  await page.reload();
  await expect(page.getByText(clipName, { exact: false }).first()).toBeVisible();

  await page.getByRole("button", { name: "Export", exact: true }).click();
  const exporting = page.getByRole("dialog", { name: "Export" });
  await exporting.getByRole("radio", { name: /Video, full HD/ }).check();
  const renderResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `${api}/renders` &&
      response.request().method() === "POST",
  );
  await exporting.getByRole("button", { name: "Export", exact: true }).click();
  const render = await renderResponse;
  expect(render.status()).toBe(202);
  expect(render.request().postDataJSON()).toMatchObject({
    version_id: saved!.id,
    preset: "mp4_1080",
  });
  const download = exporting.getByRole("link", { name: "Download" });
  await expect(download).toBeVisible({ timeout: 60_000 });
  const exported = await page.request.get((await download.getAttribute("href"))!);
  await expect(exported).toBeOK();
  const exportedBytes = await exported.body();
  const mp4 = testInfo.outputPath("render.mp4");
  await writeFile(mp4, exportedBytes);
  const duration = execFileSync(
    "ffprobe",
    ["-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", mp4],
    { encoding: "utf8", timeout: 15_000 },
  );
  expect(Number(duration.trim())).toBeGreaterThan(0);
  await exporting.getByRole("button", { name: "Close", exact: true }).last().click();

  await page.getByRole("button", { name: "Share", exact: true }).click();
  const sharing = page.getByRole("dialog", { name: "Share" });
  const shareResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `${api}/shares` &&
      response.request().method() === "POST",
  );
  await sharing.getByRole("button", { name: "Create link", exact: true }).click();
  const shared = await shareResponse;
  expect(shared.status()).toBe(201);
  expect(shared.request().postDataJSON()).toMatchObject({ version_id: saved!.id, kind: "cleaned" });
  const { url } = (await shared.json()) as ShareLink;
  const viewer = await browser.newPage();
  try {
    expect((await viewer.goto(url))?.status()).toBe(200);
    await expect(viewer.getByRole("heading", { name: title })).toBeVisible();
    const media = await viewer.request.get((await viewer.locator("video").getAttribute("src"))!);
    await expect(media).toBeOK();
    expect((await media.body()).equals(exportedBytes)).toBe(true);
  } finally {
    await viewer.close();
  }
});
