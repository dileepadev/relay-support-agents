import { expect, test } from "@playwright/test";

/** #30: a refund under USD 50 goes through on the customer's confirmation. */
test("a refund under $50: confirmation card, then a receipt", async ({ page }) => {
  await page.goto("/chat");
  await page.getByRole("button", { name: /Maya/ }).click();
  await expect(page.getByText("You are chatting with an AI assistant")).toBeVisible();

  await page.getByLabel("Your message").fill("Please refund the blanket.");
  await page.getByRole("button", { name: "Send" }).click();

  const card = page.getByTestId("confirmation-card");
  await expect(card).toBeVisible();
  await expect(card).toContainText("24.00");
  await card.getByRole("button", { name: "Confirm" }).click();

  await expect(page.getByTestId("line-receipt")).toBeVisible();
  await expect(card).toBeHidden();
});
