import { expect, type Page, test } from "@playwright/test";

import { LEAD } from "./staff";

async function signIn(page: Page, account: { username: string; password: string }) {
  await page.goto("/console");
  await page.getByLabel("Username").fill(account.username);
  await page.getByLabel("Password").fill(account.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "Ops" }).click();
}

async function flip(page: Page, label: string, explains: string) {
  const switches = page.getByTestId("switches");
  await switches.getByRole("button", { name: label }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toContainText(explains);
  await dialog.getByRole("button", { name: `Yes, ${label.toLowerCase()}` }).click();
  await expect(switches.getByRole("status")).toContainText(`Done: ${label.toLowerCase()}`);
}

/**
 * US6/#45: a lead turns the write tools off from the ops view. The refund the customer asks
 * for becomes a ticket, with no confirmation card; then the lead turns them back on.
 */
test("kill switch: write tools off, a refund becomes a ticket, then back on", async ({ browser }) => {
  const lead = await (await browser.newContext()).newPage();
  await signIn(lead, LEAD);
  await flip(lead, "Turn off write tools", "Support and Escalation keep working");
  try {
    const customer = await (await browser.newContext()).newPage();
    await customer.goto("/chat");
    await customer.getByRole("button", { name: /Maya/ }).click();
    await customer.getByLabel("Your message").fill("Please refund the blanket.");
    await customer.getByRole("button", { name: "Send" }).click();

    await expect(customer.getByTestId("line-system")).toContainText("Handed to a person");
    await expect(customer.getByTestId("confirmation-card")).toBeHidden();
  } finally {
    await flip(lead, "Turn on write tools", "within policy"); // the next spec needs them on
  }
});
