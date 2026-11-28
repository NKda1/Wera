import { expect, test } from "@playwright/test";

// CV-10…12 (23 Nov): the Master CV's collapsible sections, live preview, line checks and skill
// suggestions, in demo mode. Saves once, at the end, so it runs after the journeys or on its own.

test("collapse a section, edit a line, see the preview and its check change, add a suggested skill", async ({ page }) => {
  await page.goto("/cv");
  await expect(page.getByRole("heading", { name: "Master CV", level: 1 })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "CV sections" })).toBeVisible();
  await expect(page.getByRole("region", { name: "How your CV performs" })).toContainText("Action verbs");

  // Collapse and expand: a closed section shows its digest, an open one its fields.
  const summary = page.getByRole("button", { name: "Summary", exact: true });
  await expect(summary).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator("#summary-digest")).toContainText("words");
  await summary.click();
  await expect(summary).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("textbox", { name: "Summary" })).toBeVisible();
  await summary.click();
  await expect(page.getByRole("textbox", { name: "Summary" })).toBeHidden();

  // The preview renders the CV as it prints.
  const page1 = page.getByRole("img", { name: "Page 1 of your CV" });
  await expect(page1).toBeVisible();
  const before = await page1.getAttribute("src");

  // Edit a line: its writing check and the preview follow, about 1.5 s after typing stops.
  const line = page.getByRole("textbox", { name: "Line exp-idsu-01" });
  await line.fill("Responsible for the prompt gateway.");
  await expect(page.getByRole("list", { name: "How line exp-idsu-01 reads" })).toContainText("Opens weakly with “Responsible for”");
  await expect.poll(() => page1.getAttribute("src")).not.toBe(before);
  await expect(page.getByRole("link", { name: /Experience.*unsaved/ })).toBeVisible();

  // Add a suggested skill from Upskills' quick wins.
  await page.getByRole("navigation", { name: "CV sections" }).getByRole("link", { name: "Skills" }).click();
  const suggested = page.getByRole("group", { name: "Suggested skills" }).getByRole("button", { name: /^Add ‘/ }).first();
  const term = ((await suggested.textContent()) ?? "").replace(/^\s*Add ‘|’\s*$/g, "");
  await suggested.click();
  await expect(page.getByRole("group", { name: "Added, not saved yet" })).toContainText(term);
  await expect(page.getByText(/re-scores your shortlist/)).toBeVisible();

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText(/Saved as version \d+\./)).toBeVisible();
  await expect(page.getByText("All changes saved")).toBeVisible();
});
