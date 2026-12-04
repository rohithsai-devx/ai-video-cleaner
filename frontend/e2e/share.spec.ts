import { expect, test } from "@playwright/test";
import { createUploadedVideo, signUp } from "./helpers";

const ORIGIN = { origin: "http://localhost:3000" };

test("the raw card creates and copies an original recording link after upload", async ({
  page,
}) => {
  await signUp(page);
  const id = await createUploadedVideo(page, "Original card demo");
  await page.goto(`/videos/${id}`);

  const rawCard = page.getByRole("region", { name: "Share it as is" });
  await expect(rawCard).toBeVisible();
  await rawCard.getByRole("button", { name: "Create link" }).click();
  const link = rawCard.getByRole("textbox", { name: "Share it as is link" });
  await expect(link).toHaveValue(/\/s\//);

  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await rawCard.getByRole("button", { name: "Copy link" }).click();
  await expect(rawCard.getByRole("button", { name: "Copied" })).toBeVisible();
});

test("a raw link plays the original recording for a signed-out viewer", async ({
  page,
  browser,
}) => {
  await signUp(page);
  const id = await createUploadedVideo(page, "Shared raw recording");

  const videoResponse = await page.request.get(`/api/videos/${id}`, { headers: ORIGIN });
  expect(videoResponse.ok()).toBe(true);
  const video = (await videoResponse.json()) as { playback_url: string | null };
  expect(video.playback_url).toBeTruthy();

  const created = await page.request.post(`/api/videos/${id}/shares`, {
    data: { kind: "raw", visibility: "link", expires_at: null },
    headers: ORIGIN,
  });
  expect(created.ok()).toBe(true);
  const { slug } = (await created.json()) as { slug: string };
  const publicShareResponse = await page.request.get(`/api/s/${slug}`, { headers: ORIGIN });
  expect(publicShareResponse.ok()).toBe(true);
  const publicShare = (await publicShareResponse.json()) as {
    title: string;
    playback_url: string;
  };
  expect(new URL(publicShare.playback_url).pathname).toBe(new URL(video.playback_url!).pathname);

  const anon = await browser.newContext({ baseURL: "http://localhost:3000" });
  const pub = await anon.newPage();
  await pub.goto(`/s/${slug}`);
  await expect(pub.getByRole("heading", { name: "Shared raw recording" })).toBeVisible();
  await expect(pub.locator("video")).toHaveAttribute("src", publicShare.playback_url);
  await anon.close();
});
