import { expect, test, type Page } from "@playwright/test";

// UX-03 (23 Nov): fast scrolling on the Jobs board — End and Home, and the floating Top / Bottom.
// Read-only: it only scrolls, so the journeys that follow see the demo shortlist untouched.
const cards = (page: Page) => page.getByRole("region", { name: "Shortlisted jobs" }).getByRole("heading", { level: 3 });
const scrollY = (page: Page) => page.evaluate(() => window.scrollY);

test("End and Bottom reach the end of the shortlist with every card rendered; Home and Top come back", async ({ page }) => {
  await page.goto("/jobs");
  await expect(page.getByRole("heading", { name: "Today's shortlist" })).toBeVisible();
  const total = await cards(page).count();
  expect(total).toBeGreaterThan(0);

  // End, from the page: every card is on the page, the end is in view and has focus. The key
  // listener attaches on hydration, and a key pressed before that is dropped, so on a cold dev
  // server the press is repeated until it lands. End is idempotent, so a repeat is harmless.
  await expect.poll(async () => {
    await page.keyboard.press("End");
    // `evaluate`, not a `:focus` locator: a locator waits for an element that may not exist yet, and
    // would hang here instead of pressing End again.
    return page.evaluate(() => document.activeElement?.textContent ?? "");
  }).toContain("End of the shortlist");
  await expect(page.getByRole("region", { name: "Shortlisted jobs" }).getByLabel("Loading more jobs")).toHaveCount(0);
  await expect.poll(() => scrollY(page)).toBeGreaterThan(200);
  await expect(page.getByRole("button", { name: /^Find up to \d+ more$/ })).toBeInViewport();

  // The control is up once a long page has been scrolled; Top returns to the heading.
  const jumpNav = page.getByRole("navigation", { name: "Jump through the shortlist" });
  await expect(jumpNav).toBeVisible();
  await jumpNav.getByRole("button", { name: "Top" }).click();
  await expect.poll(() => scrollY(page)).toBe(0);
  await expect(page.getByRole("heading", { name: "Today's shortlist" })).toBeFocused();

  // Bottom does what End does.
  await page.mouse.wheel(0, 900);
  await expect(jumpNav.getByRole("button", { name: "Bottom" })).toBeEnabled();
  await jumpNav.getByRole("button", { name: "Bottom" }).click();
  await expect(page.locator(":focus")).toContainText("End of the shortlist");
  await expect(cards(page)).toHaveCount(total);

  // Home goes back up. (A field keeps its own Home and End: `jump.test.ts`.)
  await page.keyboard.press("Home");
  await expect.poll(() => scrollY(page)).toBe(0);
  await expect(page.getByRole("heading", { name: "Today's shortlist" })).toBeFocused();
});
