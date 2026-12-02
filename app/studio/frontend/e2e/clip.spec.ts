import { expect, test, type Page } from "@playwright/test";

const DEMO = "20261102_demo_feature_agentic";

test.use({ viewport: { width: 1920, height: 1080 } });

async function at(page: Page, t: number) {
  await page.goto(`/#/clip/${DEMO}?t=${t}`);
  await expect(page.locator(".clip-stage")).toHaveAttribute("data-ready", "1");
  await expect(page.locator(".clip-stage")).toHaveAttribute("data-t", String(t));
}

const step = (page: Page, phase: string) => page.locator(`.clip-step[data-step="${phase}"]`);

test("clip mode: the steps band and the caption follow the clip's time", async ({ page }) => {
  await at(page, 1);
  await expect(page.locator(".clip-band")).toBeVisible();
  await expect(step(page, "ONBOARD")).toHaveAttribute("data-state", "current");
  await expect(step(page, "REPORT")).toHaveAttribute("data-state", "todo");
  await expect(page.locator(".clip-caption")).toHaveText("Explorer — reads the project");
  await expect(page.locator(".clip-scene[data-scene='onboard']")).toContainText("Reading the project");

  await at(page, 26.5);
  for (const done of ["ONBOARD", "BASELINE", "AUDIT", "INVESTIGATE", "PLAN"]) await expect(step(page, done)).toHaveAttribute("data-state", "done");
  await expect(step(page, "EXECUTE")).toHaveAttribute("data-state", "current");
  await expect(step(page, "FINAL_VERIFY")).toHaveAttribute("data-state", "todo");
  await expect(page.locator(".clip-caption")).toHaveText("Validator — runs the old and the new code on the same inputs");
  await expect(page.locator(".clip-probe")).toContainText("_round_money(0.125)");
  await expect(page.locator(".clip-probe")).toContainText("Behavior changed");

  await at(page, 36);
  await expect(step(page, "REPORT")).toHaveAttribute("data-state", "current");
  await expect(page.locator(".clip-step[data-state='done']")).toHaveCount(7);
  await expect(page.locator(".clip-caption")).toHaveText("Reporter — writes the before / after");
  await expect(page.locator(".clip-final")).toHaveText("✓ Result: everything runs.");
  await expect(page.locator(".clip-stage")).not.toContainText("not recorded");
});
