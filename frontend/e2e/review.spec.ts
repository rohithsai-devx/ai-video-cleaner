import { expect, test, type Page, type Route } from "@playwright/test";
import { readFileSync } from "node:fs";
import type { components } from "../src/api/generated/schema";
import { signUp } from "./helpers";

const RUN_ID = "9a01f97e-7b15-4cdf-8cb5-eae7a37bb4cc";
const VIDEO_ID = "5ff2f608-f08a-4f22-957c-9774ed658fcb";
const CREATED_AT = "2026-10-01T00:00:00Z";
const demo = JSON.parse(
  readFileSync(new URL("./fixtures/proposal-demo.json", import.meta.url), "utf8"),
) as components["schemas"]["ProposalView"];

async function fulfillJson(route: Route, json: unknown, status = 200) {
  await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(json) });
}

async function openReview(page: Page) {
  await signUp(page);

  const view = structuredClone(demo);
  view.proposal.run_id = RUN_ID;
  const run: components["schemas"]["Run"] = {
    id: RUN_ID,
    video_id: VIDEO_ID,
    mode: "review",
    voice: "ai",
    voice_id: "coral",
    status: "awaiting_review",
    attempt: 1,
    created_at: CREATED_AT,
    fix_options: { filler: false, pauses: false, retakes: false, slow_parts: false },
    flags: [],
    stage: null,
    started_at: null,
    finished_at: null,
    error: null,
  };
  const video = {
    id: VIDEO_ID,
    workspace_id: "workspace-fixture",
    title: "Post-upload review demo",
    status: "awaiting_review",
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
    duration_s: 372,
    original_url: "/fixture/original.mp4",
    original_download_url: null,
    playback_url: null,
    download_url: null,
    poster_url: null,
    width: 1280,
    height: 720,
    fps: 30,
    estimated_run_seconds: null,
    current_run: null,
  };

  await page.route(`**/api/runs/${RUN_ID}/proposal`, async (route) => {
    if (route.request().method() === "PUT") {
      const update = route.request().postDataJSON() as {
        base_version: number;
        script: unknown;
        edit_plan: unknown;
        chosen_fixes?: Record<string, string>;
      };
      view.proposal.version = update.base_version + 1;
      view.proposal.script = update.script as typeof view.proposal.script;
      view.proposal.edit_plan = update.edit_plan as typeof view.proposal.edit_plan;
      for (const spot of view.spots) {
        spot.chosen_fix_id = update.chosen_fixes?.[spot.spot_id] ?? null;
        spot.chosen_by = spot.chosen_fix_id ? "user" : null;
      }
    }
    await fulfillJson(route, view);
  });
  await page.route(`**/api/runs/${RUN_ID}/approve`, (route) => fulfillJson(route, {}, 202));
  await page.route(`**/api/runs/${RUN_ID}/events`, (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: `event: run.status\ndata: ${JSON.stringify({ status: "awaiting_review" })}\n\n`,
    }),
  );
  await page.route(`**/api/runs/${RUN_ID}`, (route) => fulfillJson(route, run));
  await page.route(`**/api/videos/${VIDEO_ID}`, (route) => fulfillJson(route, video));
  await page.route("**/api/voices", (route) =>
    fulfillJson(route, {
      default_voice_id: "coral",
      voices: [{ id: "coral", label: "Coral", hint: "Warm and clear", sample_path: "/sample.mp3" }],
    }),
  );
  await page.route("https://storage.example.test/waveform.json", (route) =>
    fulfillJson(route, { rate: 50, peaks: [0.1, 0.4, 0.8, 0.3, 0.6] }),
  );
  await page.route("**/fixture/original.mp4", (route) =>
    route.fulfill({ status: 200, contentType: "video/mp4", body: Buffer.alloc(0) }),
  );

  await page.goto(`/runs/${RUN_ID}/review`);
  await expect(page.getByText("Post-upload review demo")).toBeVisible();
  return { run };
}

test("review follows the playhead, switches sources, saves decisions, and renders", async ({
  page,
}) => {
  const { run } = await openReview(page);
  await page.setViewportSize({ width: 1440, height: 900 });

  await expect(page.getByRole("tab", { name: "Needs you 3" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Done by AI 8" })).toBeVisible();
  await expect(page.getByText("6:12 → 4:05")).toBeVisible();
  await page.screenshot({ path: "test-results/review-ai-1440.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "test-results/review-ai-390.png", fullPage: true });
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.getByRole("tab", { name: "Done by AI 8" }).click();
  await page.getByRole("button", { name: "Undo" }).first().click();
  await expect(page.getByText("6:12 → 4:25")).toBeVisible();
  await page.getByRole("button", { name: "Redo" }).first().click();
  await expect(page.getByText("6:12 → 4:05")).toBeVisible();

  await page.getByRole("button", { name: "Billing page, 1:05 to 2:40" }).click();
  const nowBar = page.getByText("Now", { exact: true }).locator("..");
  await expect(nowBar).toContainText("1:05");
  await page.getByText("Full recording", { exact: true }).click();
  await expect(nowBar).toContainText("1:05");
  await expect(page.getByLabel("Full recording · My voice")).toHaveAttribute(
    "src",
    "/fixture/original.mp4",
  );
  await page.getByText("Cleaned", { exact: true }).click();

  await page.getByRole("tab", { name: "Needs you 3" }).click();
  await page.getByRole("button", { name: "Shorten the narration" }).click();
  await expect(page.getByRole("button", { name: "Render video" })).toBeDisabled();
  await page.getByRole("button", { name: "Save edits" }).click();
  await expect(page.getByText("Saved as version 2.")).toBeVisible();

  await page.reload();
  await expect(page.getByText("You chose: Shorten the narration")).toBeVisible();
  await page.getByRole("button", { name: "Render video" }).click();
  const dialog = page.getByRole("dialog", { name: "Render this version?" });
  await dialog.getByRole("button", { name: "Render video" }).click();
  await page.waitForURL(`**/runs/${RUN_ID}`);

  run.voice = "original";
  run.voice_id = null;
  await page.goto(`/runs/${RUN_ID}/review`);
  await expect(page.getByText("Narration: my voice")).toBeVisible();
  await page.screenshot({ path: "test-results/review-my-voice-1440.png", fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "test-results/review-my-voice-390.png", fullPage: true });
});

test("player buttons show their icons at full size", async ({ page }) => {
  await openReview(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  for (const label of ["Back 5 seconds", "Play", "Forward 5 seconds"]) {
    const icon = page.getByRole("button", { name: label }).locator("svg");
    const box = await icon.boundingBox();
    // An 18px icon squeezed by leftover button padding renders 2–4px wide.
    expect(box?.width, label).toBeGreaterThanOrEqual(18);
  }
});

test("AI voice plays its clip over a muted video; My voice switches to the original audio", async ({
  page,
}) => {
  await openReview(page);
  const first = demo.script_lines[0];
  if (!first) throw new Error("fixture has no script lines");
  const preview = {
    voice: "ai",
    units: [
      {
        pieces: [{ src: [0, 60], speed: 1, freeze_s: 0 }],
        audio: "clip",
        block_id: first.block_id,
        seconds: 60,
      },
    ],
    clips: { [first.block_id]: { url: "/fixture/clip-1.wav", duration_s: 60 } },
    failed_blocks: [],
    original_audio_url: "/fixture/audio.wav",
  };
  const view = { ...structuredClone(demo), preview };
  await page.route(`**/api/runs/${RUN_ID}/proposal`, async (route) => {
    if (route.request().method() === "PUT") {
      view.proposal.script = route.request().postDataJSON().script;
      view.proposal.version += 1;
      view.preview.clips[first.block_id]!.url = "/fixture/clip-new.wav";
    }
    await fulfillJson(route, view);
  });
  // POST /runs/{id}/preview answers with the draft plan and the draft's issues.
  await page.route(`**/api/runs/${RUN_ID}/preview`, (route) =>
    fulfillJson(route, { units: preview.units, issues: [] }),
  );
  await page.route("**/fixture/*.wav", (route) =>
    route.fulfill({ status: 200, contentType: "audio/wav", body: "" }),
  );
  await page.reload();
  await expect(page.getByText("Post-upload review demo")).toBeVisible();

  await expect(page.getByLabel("Cleaned · AI voice")).toHaveJSProperty("muted", true);
  const audio = page.getByTestId("voice-audio");
  await page.getByRole("button", { name: "Play" }).click();
  await expect(audio).toHaveAttribute("src", "/fixture/clip-1.wav");
  await page.getByText("My voice", { exact: true }).click();
  await expect(page.getByLabel("Cleaned · My voice")).toHaveJSProperty("muted", true);
  await expect(audio).toHaveAttribute("src", "/fixture/audio.wav");

  await page.getByText("AI voice", { exact: true }).click();
  await page.getByRole("tab", { name: "Script", exact: true }).click();
  await page.getByRole("textbox").first().fill("A new narration line.");
  await page.getByRole("button", { name: "Save edits" }).click();
  await expect(page.getByText(`Saved as version ${view.proposal.version}.`)).toBeVisible();
  await expect(audio).toHaveAttribute("src", "/fixture/clip-new.wav");
});

test("a failed voice retry is polled until its new clip is ready", async ({ page }) => {
  await openReview(page);
  const block = demo.script_lines[0]!;
  let retrying = false;
  let reads = 0;
  await page.route(`**/api/runs/${RUN_ID}/proposal`, async (route) => {
    if (retrying) reads += 1;
    const ready = reads >= 3;
    await fulfillJson(route, {
      ...demo,
      preview: {
        voice: "ai",
        units: [
          {
            pieces: [{ src: [0, 60], speed: 1, freeze_s: 0 }],
            audio: "clip",
            block_id: block.block_id,
            seconds: 60,
          },
        ],
        clips: { [block.block_id]: ready ? { url: "/fixture/retried.wav", duration_s: 60 } : null },
        failed_blocks: ready ? [] : [block.block_id],
        failure_counts: ready ? {} : { [block.block_id]: 1 },
        original_audio_url: "/fixture/audio.wav",
      },
    });
  });
  await page.route(`**/api/runs/${RUN_ID}/voice/retry`, async (route) => {
    retrying = true;
    await fulfillJson(route, {}, 202);
  });
  await page.route("**/fixture/*.wav", (route) =>
    route.fulfill({ status: 200, contentType: "audio/wav", body: "" }),
  );
  await page.reload();
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page.getByTestId("voice-audio")).toHaveAttribute("src", "/fixture/retried.wav", {
    timeout: 10_000,
  });
  await expect(page.getByRole("button", { name: "Retry", exact: true })).toHaveCount(0);
});

for (const action of ["card", "instruction"] as const) {
  test(`an issue seeks, fixes through ${action}, and lands on the new version with Undo`, async ({
    page,
  }) => {
    const { run } = await openReview(page);
    const issue = {
      issue_id: "iss-e2e-1",
      where: "block:b-e2e",
      span: [10.04, 24.2],
      problem: "The narration runs 3.14159 s past this screen.",
      evidence: "est_dur=9.83",
      fix: "Shorten the line.",
      source: "check",
      check: "narration_fits_window",
      structural: false,
    };
    const before = structuredClone(demo);
    before.proposal.run_id = RUN_ID;
    before.proposal.issues = [issue as components["schemas"]["Issue"]];
    before.spots = [];
    const after = structuredClone(before);
    after.proposal.version = before.proposal.version + 1;
    after.proposal.issues = [];
    let landed = false;
    let fixBody: unknown = null;

    await page.route(`**/api/runs/${RUN_ID}/proposal`, (route) =>
      fulfillJson(route, landed ? after : before),
    );
    await page.route(`**/api/runs/${RUN_ID}/fix`, async (route) => {
      fixBody = route.request().postDataJSON();
      run.status = "fixing";
      await fulfillJson(route, {}, 202);
    });
    await page.route(`**/api/runs/${RUN_ID}`, async (route) => {
      if (run.status === "fixing") {
        await fulfillJson(route, run);
        run.status = "awaiting_review";
        landed = true;
        return;
      }
      await fulfillJson(route, run);
    });
    await page.reload();
    await expect(page.getByText("Post-upload review demo")).toBeVisible();

    const cards = page.getByRole("region", { name: "Problems to fix" });
    await expect(cards).toContainText("0:10-0:24");
    await expect(cards).toContainText("The narration runs 3.1 s past this screen.");
    await expect(cards).not.toContainText("iss-e2e-1");
    await expect(cards).not.toContainText("narration_fits_window");
    await expect(page.getByRole("button", { name: "Render video" })).toBeDisabled();
    await expect(
      page.getByText("1 problem blocks rendering. Fix them from the cards"),
    ).toBeVisible();

    await cards.getByRole("button", { name: /^0:10-0:24/ }).click();
    await expect(page.getByText(/^0:10$/).first()).toBeVisible();

    await expect(page.getByText("Nothing needs you.")).toHaveCount(0);
    if (action === "instruction") {
      await cards.getByLabel("Tell the AI what to change (optional)").fill("shorten it");
      await cards.getByRole("button", { name: "Send to AI" }).click();
    } else {
      await cards.getByRole("button", { name: "Fix with AI: 0:10-0:24" }).click();
    }
    await expect(page.getByText("Fixing… The preview keeps playing this version.")).toBeVisible();
    expect(fixBody).toMatchObject({
      base_version: before.proposal.version,
      issue_ids: ["iss-e2e-1"],
      ...(action === "instruction" ? { instruction: "shorten it" } : {}),
    });

    await expect(page.getByText(`Fixed by AI as version ${after.proposal.version}.`)).toBeVisible({
      timeout: 10_000,
    });
    await expect(page.getByRole("button", { name: "Undo" })).toBeVisible();
    await expect(
      page.getByText(`Version ${after.proposal.version}`, { exact: true }),
    ).toBeVisible();

    // Undo restores the base version server-side (a fix changes fields a hand edit may not).
    let restoreBody: unknown = null;
    const restored = structuredClone(before);
    restored.proposal.version = after.proposal.version + 1;
    await page.route(`**/api/runs/${RUN_ID}/proposal/restore`, async (route) => {
      restoreBody = route.request().postDataJSON();
      await fulfillJson(route, restored);
    });
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(
      page.getByText(`Went back. Saved as version ${restored.proposal.version}.`),
    ).toBeVisible();
    expect(restoreBody).toEqual({
      base_version: after.proposal.version,
      version: before.proposal.version,
    });
  });
}
