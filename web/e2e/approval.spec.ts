import { expect, test } from "@playwright/test";

import { STAFF } from "./staff";

/**
 * US3/#31: a refund over USD 50 waits for a specialist. The customer confirms, the console
 * approves it with a reason, and the receipt appears in the open chat.
 */
test("a refund over $50: approve in the console, receipt in the chat", async ({ browser }) => {
  const customer = await (await browser.newContext()).newPage();
  await customer.goto("/chat");
  await customer.getByRole("button", { name: /Sam/ }).click();
  await customer.getByLabel("Your message").fill("My lamp arrived broken.");
  await customer.getByRole("button", { name: "Send" }).click();

  const card = customer.getByTestId("confirmation-card");
  await expect(card).toContainText("120.00");
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(customer.getByTestId("approval-pending")).toBeVisible();

  const staff = await (await browser.newContext()).newPage();
  await staff.goto("/console");
  await staff.getByLabel("Username").fill(STAFF.username);
  await staff.getByLabel("Password").fill(STAFF.password);
  await staff.getByRole("button", { name: "Sign in" }).click();

  // Oldest first, so ours is the newest row for the lamp's order.
  const row = staff.getByTestId("approval-queue").getByRole("row").filter({ hasText: "HP-48213" });
  await row.last().getByRole("button", { name: "Review" }).click();
  const detail = staff.getByTestId("approval-detail");
  await expect(detail).toContainText("120.00");
  await expect(detail).toContainText("Policy trace");

  await staff.getByRole("button", { name: "Approve" }).click();
  await expect(detail.getByText("A reason is required.")).toBeVisible();
  await staff.getByLabel(/Reason/).fill("Photo of the damage is on file.");
  await staff.getByRole("button", { name: "Approve" }).click();
  await expect(staff.getByRole("status")).toContainText("Decision saved");

  await expect(customer.getByTestId("line-receipt")).toBeVisible({ timeout: 30_000 });
  await expect(customer.getByTestId("approval-pending")).toBeHidden();
});
