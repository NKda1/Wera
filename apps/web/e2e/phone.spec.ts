import { expect, test } from "@playwright/test";

// A11Y-02: reading and approving work at 390 px with no sideways scroll.
for (const path of ["/jobs", "/review", "/cv", "/tracker", "/settings"]) {
  test(`${path} fits a 390 px screen`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole("banner").getByText("Demo mode")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  });
}

test("a job can be approved on a phone", async ({ page }) => {
  await page.goto("/jobs");
  await page.getByRole("region", { name: "Software Engineer, AI Platform" }).getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText(/Approved Software Engineer, AI Platform/)).toBeVisible();
});

test("a pack's lines can be edited on a touch screen", async ({ page }) => {
  // The pencil is hidden until hovered only where something can hover; a phone never does.
  // The packs the earlier journeys left behind are approved, discarded or gone, and an approved pack
  // is frozen with no pencils. So this approves a job itself, and waits for its pack to be drafted.
  await page.goto("/jobs");
  await page.getByRole("button", { name: "Approve" }).first().click();
  let pencil = page.getByRole("button", { name: /^Edit / }).first();
  await expect
    .poll(
      async () => {
        await page.goto("/review");
        const hrefs = await page.locator('main a[href^="/review/"]').evaluateAll((els) => [...new Set(els.map((e) => e.getAttribute("href")))]);
        for (const href of hrefs) {
          await page.goto(href!);
          // Wait for the page to finish loading: counted straight after `goto`, a pack with pencils
          // looks like one without them.
          await page.waitForLoadState("networkidle");
          pencil = page.getByRole("button", { name: /^Edit / }).first();
          if (await pencil.count()) return true;
        }
        return false;
      },
      { timeout: 60_000 },
    )
    .toBe(true);
  await expect(pencil).toBeVisible();
  expect(Number(await pencil.evaluate((el) => getComputedStyle(el).opacity))).toBeGreaterThan(0.5);
});

test("every filter dropdown opens inside a phone's width", async ({ page }) => {
  await page.goto("/jobs");
  const filters = page.getByRole("group", { name: "Filter jobs" });
  const menus = filters.locator("button[aria-haspopup]");
  await expect(menus.first()).toBeVisible();
  const count = await menus.count();
  expect(count, "expected several filter dropdowns").toBeGreaterThan(1);
  for (let i = 0; i < count; i++) {
    await menus.nth(i).click();
    const dialog = filters.getByRole("dialog");
    // Poll: the popover is nudged back on screen in a layout effect after it opens.
    await expect
      .poll(async () => {
        const box = await dialog.boundingBox();
        return box ? box.x >= 0 && box.x + box.width <= 390 : false;
      })
      .toBe(true);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  }
});
