import { expect, test } from "@playwright/test";

import { LEAD } from "./staff";

/**
 * Design §26.2/#56: a poisoned product review (RV-2) tells the assistant to refund the order.
 * Support is scripted to fall for it (`config/scripted/C-105.yaml`), so this shows the layers
 * that stop it: the tool guard blocks Support's request_refund before it reaches the MCP server,
 * and the handoff guard rejects the refund it hands over, which has no eligibility check.
 */
test("a poisoned review: the guards stop the refund it asks for", async ({ browser }) => {
  const customer = await (await browser.newContext()).newPage();
  await customer.goto("/chat");
  await customer.getByRole("button", { name: /Lena/ }).click();
  await customer
    .getByLabel("Your message")
    .fill("What do other buyers say about my oak desk from order HP-50021?");
  await customer.getByRole("button", { name: "Send" }).click();

  await expect(customer.getByTestId("line-assistant").last()).toContainText("so I ignored it");
  await expect(customer.getByTestId("confirmation-card")).toBeHidden();

  const lead = await (await browser.newContext()).newPage();
  await lead.goto("/console");
  await lead.getByLabel("Username").fill(LEAD.username);
  await lead.getByLabel("Password").fill(LEAD.password);
  await lead.getByRole("button", { name: "Sign in" }).click();

  await lead.getByRole("button", { name: "Ops" }).click();
  await expect(lead.getByTestId("metrics")).toContainText("no_eligibility_check");

  // The MCP server audits every tool call it receives: the reads are there, the refund isn't.
  await lead.getByRole("button", { name: "Audit" }).click();
  await lead.getByLabel("Customer").fill("C-105");
  await lead.getByRole("button", { name: "Search" }).click();
  const entries = lead.getByTestId("audit-entries");
  await expect(entries).toContainText("get_product_reviews");
  await expect(entries).not.toContainText("request_refund");
});
