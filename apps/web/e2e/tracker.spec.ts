import { expect, test, type Page } from "@playwright/test";

// TRK-01/02/04 (23 Nov): drag a pack to Approved, mark it submitted with the day you applied, and
// see it under "Due this week" once a follow-up is set. Runs after the journeys, on their demo
// database, where "Software Engineer, Applied AI" (Veridian Health) is still waiting for review.
const ROLE = "Software Engineer, Applied AI";

const column = (page: Page, name: string) => page.locator("[data-column]").filter({ has: page.getByRole("heading", { name: new RegExp(`^${name}`) }) });
const card = (page: Page) => page.locator("li[id^=card-]").filter({ has: page.getByRole("heading", { name: ROLE }) });

const isoDay = (offset: number) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

test("drag to Approved, mark submitted with a date, and a follow-up due this week", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/tracker");
  await page.getByRole("button", { name: "Board", exact: true }).click();
  await expect(column(page, "To review").getByRole("heading", { name: ROLE })).toBeVisible();

  // An illegal drop snaps back and says why.
  await card(page).dragTo(column(page, "Submitted"));
  await expect(page.getByText(/Approve the pack first/)).toBeVisible();
  await expect(column(page, "To review").getByRole("heading", { name: ROLE })).toBeVisible();

  // Native drag to Approved asks before it approves (Gate 2).
  await card(page).dragTo(column(page, "Approved"));
  const approve = page.getByRole("dialog", { name: /^Approve the pack for/ });
  await approve.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(column(page, "Approved").getByRole("heading", { name: ROLE })).toBeVisible();

  // Mark submitted from the keyboard path, with the day they applied: three days ago.
  await card(page).getByRole("combobox", { name: new RegExp(`^Move ${ROLE}`) }).selectOption("submitted");
  const submit = page.getByRole("dialog", { name: /submitted\?$/ });
  await submit.getByLabel("Applied on").fill(isoDay(-3));
  await submit.getByRole("button", { name: "Mark submitted" }).click();
  await expect(column(page, "Submitted").getByRole("heading", { name: ROLE })).toBeVisible();
  await expect(card(page).getByRole("button", { name: /^Applied / })).toBeVisible();

  // Set the follow-up for two days on, in place, and it shows under Due this week.
  await card(page).getByRole("button", { name: new RegExp(`^Actions for ${ROLE}`) }).click();
  await page.getByRole("menuitem", { name: "Change the follow-up" }).click();
  await card(page).getByLabel("Follow up on").fill(isoDay(2));
  await card(page).getByRole("button", { name: "Save" }).click();
  const due = page.getByRole("region", { name: "Due this week" });
  await expect(due.getByRole("button", { name: /Follow up.*Veridian Health.*in 2 days/ })).toBeVisible();

  // The list view has the same rows, sortable, and is remembered.
  await page.getByRole("button", { name: "List", exact: true }).click();
  await page.getByRole("button", { name: "Company" }).click();
  await expect(page.getByRole("row").filter({ hasText: ROLE })).toContainText("Submitted");
  await page.reload();
  await expect(page.getByRole("table")).toBeVisible();
  await page.getByRole("button", { name: "Board", exact: true }).click();
});
