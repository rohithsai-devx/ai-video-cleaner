import { expect, test } from "@playwright/test";
import { createUploadedVideo, signUp } from "./helpers";

test("an uploaded video is listed and opens its video page", async ({ page }) => {
  await signUp(page);
  const id = await createUploadedVideo(page, "Coupon bug repro");

  await page.goto("/library");
  const card = page.getByRole("link", { name: /Coupon bug repro/ });
  await expect(card).toContainText("Uploaded");
  await card.click();
  await page.waitForURL(`**/videos/${id}`);
  await expect(page.getByRole("heading", { name: "Coupon bug repro" })).toBeVisible();
});
