import { expect, test } from "@playwright/test";

// 15 Dec (M49): "Improve with Luna" on the Master CV, in demo mode: the keywords, Luna's changes before
// and after, staging the accepted ones into the draft — unsaved until Update CV, which this doesn't press.

test("improve with Luna: choose keywords, review the changes, stage them unsaved, and take them back out", async ({ page }) => {
  await page.goto("/cv");
  await expect(page.getByRole("heading", { name: "Master CV", level: 1 })).toBeVisible();
  await expect(page.getByText("All changes saved")).toBeVisible();

  await page.getByRole("button", { name: /^Improve with Luna/ }).click();
  const dialog = page.getByRole("dialog", { name: "Improve with Luna" });
  await expect(dialog.getByRole("button", { name: "Improve my CV" })).toBeEnabled();
  // No gap is ticked for the person.
  for (const box of await dialog.getByRole("group", { name: "Tick only skills that are true for you" }).getByRole("checkbox").all()) {
    await expect(box).not.toBeChecked();
  }
  await dialog.getByRole("button", { name: "Improve my CV" }).click();

  // The demo cuts ", with real users" off Fieldmark's first line: before and after, accepted by default.
  const changes = dialog.getByRole("list", { name: "Luna's changes" });
  await expect(changes).toContainText("Founder and Developer, Fieldmark · line 1");
  await expect(changes).toContainText("with real users");
  const accept = dialog.getByRole("checkbox", { name: "Accept the change to Founder and Developer, Fieldmark · line 1" });
  await expect(accept).toBeChecked();
  await accept.uncheck();
  await dialog.getByRole("button", { name: "Accept all" }).click();
  await expect(accept).toBeChecked();
  await dialog.getByRole("button", { name: /^Stage \d+ accepted$/ }).click();
  await expect(dialog).toBeHidden();

  const staged = page.getByRole("list", { name: "Staged changes" });
  await expect(staged).toContainText("Improved 1 line");
  await expect(page.getByText(/Unsaved changes · saves as version \d+/).first()).toBeVisible();

  // Remove puts the line back as it was.
  await staged.getByRole("button", { name: /^Remove: Improved 1 line/ }).click();
  await expect(page.getByText("All changes saved")).toBeVisible();
});
