import { expect, test } from "@playwright/test";

// UPSK-08 (23 Nov): the front of the Upskills page. It runs last, after the journeys, on their demo
// database: the one write it makes (a quick win added to the skills list) is the last thing any
// spec reads the CV after.
test("Upskills leads with where to start, and asks before adding a skill", async ({ page }) => {
  await page.goto("/upskills");
  const start = page.getByRole("region", { name: "Where to start" });
  await expect(start).toBeVisible();
  await expect(start.getByRole("heading", { name: "Your next moves" })).toBeVisible();
  await expect(start.getByRole("heading", { name: "Quick wins" })).toBeVisible();
  // The old card is folded in.
  await expect(page.getByRole("heading", { name: "Already on your CV — say so" })).toHaveCount(0);

  // 23 Nov, calmer: the heaviest three moves, the rest behind "Show all (n)"; who asks behind "More".
  const moves = start.getByRole("region", { name: "Your next moves" }).getByRole("listitem");
  const showAll = start.getByRole("button", { name: /^Show all \(\d+\)$/ });
  if (await showAll.count()) {
    await expect(moves).toHaveCount(3);
    const n = Number((await showAll.textContent())?.match(/\d+/)?.[0]);
    await showAll.click();
    await expect(moves).toHaveCount(n);
    await expect(start.getByRole("button", { name: "Show fewer" })).toHaveAttribute("aria-expanded", "true");
  }
  const more = start.getByRole("button", { name: /^More about / }).first();
  if (await more.count()) {
    await more.click();
    await expect(more).toHaveAttribute("aria-expanded", "true");
    await expect(page.locator(`[id="${await more.getAttribute("aria-controls")}"]`)).toBeVisible();
  }

  // A quick win's "+" asks once, with the re-score note; Cancel adds nothing, "Add it" adds it, and
  // the next add doesn't ask again.
  const add = start.getByRole("button", { name: /^Add .+ to my skills$/ });
  if (await add.count()) {
    const first = add.first();
    const term = (await first.getAttribute("aria-label"))!.replace(/^Add (.+) to my skills$/, "$1");
    await first.click();
    const confirm = page.getByRole("dialog", { name: `Add ${term} to your skills?` });
    await expect(confirm.getByText(/re-scores your shortlist/)).toBeVisible();
    await confirm.getByRole("button", { name: "Cancel" }).click();
    await expect(confirm).toBeHidden();
    await expect(first).toBeVisible(); // nothing was added

    await first.click();
    await confirm.getByRole("button", { name: "Add it" }).click();
    const t = term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    await expect(page.getByText(new RegExp(`^(Added ${t} to your skills|${t} is in your skills already)`))).toBeVisible();
    const chip = start.locator("li", { hasText: term }).filter({ has: page.getByText("Added", { exact: true }) });
    await expect(chip.first()).toBeAttached();
    await expect(start.getByRole("button", { name: `Add ${term} to my skills` })).toHaveCount(0);

    const next = start.getByRole("button", { name: /^Add .+ to my skills$/ }).first();
    if (await next.count()) {
      await next.click();
      await expect(page.getByRole("dialog", { name: /to your skills\?$/ })).toBeHidden();
    }
  }
});
