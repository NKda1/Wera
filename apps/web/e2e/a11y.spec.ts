import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// 15 Dec (M46): an axe check on the main pages, so new UI is checked as it lands. A serious or critical
// violation of WCAG 2.1 A/AA fails the test; moderate and minor ones are left to review. Demo mode, so
// self-hosted: `/` and `/onboarding` redirect to /jobs (the demo account is set up), and the hosted-only
// cookie banner isn't shown; the sign-in page and the legal pages render as they do hosted.

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

async function seriousViolations(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  return results.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.slice(0, 5).map((n) => `${n.target.join(" ")}  ${n.html.slice(0, 160)}`) }));
}

const PAGES: [string, string][] = [
  ["landing", "/"],
  ["sign in", "/login"],
  ["create account", "/login?mode=create"],
  ["jobs", "/jobs"],
  ["settings", "/settings"],
  ["onboarding", "/onboarding"],
  ["upskills", "/upskills"],
  ["tracker", "/tracker"],
  ["privacy", "/privacy"],
  ["terms", "/terms"],
  ["subprocessors", "/subprocessors"],
];

for (const [name, path] of PAGES) {
  test(`a11y: ${name} (${path}) has no serious or critical axe violations`, async ({ page }) => {
    await page.goto(path);
    await expect(page.locator("main").first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(await seriousViolations(page)).toEqual([]);
  });
}

test("a11y: the Feedback dialog", async ({ page }) => {
  await page.goto("/jobs");
  await page.getByRole("button", { name: "Feedback" }).click();
  const dialog = page.getByRole("dialog", { name: "Send feedback" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel("Your message")).toBeVisible();
  // 19 Dec: contrast is measured once the dialog has finished fading in, not part-way through.
  await dialog.evaluate((d) => Promise.all(d.getAnimations({ subtree: true }).map((a) => a.finished)));
  expect(await seriousViolations(page)).toEqual([]);
});

test("Feedback: a message and a rating are sent from any page (M46)", async ({ page }) => {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Feedback" }).click();
  const dialog = page.getByRole("dialog", { name: "Send feedback" });
  await dialog.getByLabel("Your message").fill("The shortlist is easy to read.");
  await dialog.getByLabel("4 out of 5").check({ force: true });
  await dialog.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Thanks. Your feedback was sent.")).toBeVisible();
  await expect(dialog).toBeHidden();
});
