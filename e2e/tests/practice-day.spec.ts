import { expect, test, type Browser, type Page } from "@playwright/test";

async function signIn(browser: Browser, email: string, password: string, home: RegExp): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in", exact: true }).click();
  await expect(page).toHaveURL(home);
  return page;
}
const shot = async (page: Page, name: string) => { if (process.env.E2E_SHOTS) await page.screenshot({ path: `${process.env.E2E_SHOTS}/${name}.png`, fullPage: true }); };

test("weekly hours, time off, an invoice paid by UPI, and what the owner sees", async ({ browser }) => {
  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  const client = await signIn(browser, "client2@example.com", "client123", /\/client$/);
  const owner = await signIn(browser, "owner@example.com", "owner123", /\/owner$/);

  const paise = String(10 + Math.floor(Math.random() * 90)); // unique, so the test can run again on the same data
  const amount = `₹1,${200 + Math.floor(Math.random() * 700)}.${paise}`;
  const utr = `UTR${Date.now()}`;

  await therapist.goto("/therapist/availability");
  await therapist.getByLabel("From").fill("07:00");
  await therapist.getByLabel("To", { exact: true }).fill("08:00");
  await therapist.getByLabel("Weeks ahead").fill("12");
  await therapist.getByRole("button", { name: "Add weekly hours" }).click();
  await expect(therapist.getByText(/^Added \d+ slots/)).toBeVisible();
  const off = new Date(Date.now() + 60 * 86400_000).toISOString().slice(0, 10);
  await therapist.getByLabel("First day off").fill(off);
  await therapist.getByLabel("Last day off").fill(new Date(Date.now() + 66 * 86400_000).toISOString().slice(0, 10));
  await therapist.getByRole("button", { name: "Take time off" }).click();
  await expect(therapist.getByText(/^Took 5 open slots/)).toBeVisible();
  await shot(therapist, "day-availability");

  await owner.goto("/owner/payments");
  await owner.getByRole("button", { name: "Payment details" }).first().click();
  await owner.getByLabel("UPI ID clients pay to").first().fill("calmminds@sample");
  await owner.getByRole("button", { name: "Save payment details" }).first().click();
  await expect(owner.getByText("Saved.")).toBeVisible();

  const threads = await (await therapist.request.get("/api/messages")).json();
  await therapist.goto(`/therapist/clients/${threads.items.find((i: { name: string }) => i.name === "Rohan Mehta").user_id}`);
  await therapist.getByLabel("Amount (₹)").fill(amount.replace(/[₹,]/g, ""));
  await therapist.getByRole("button", { name: "Send invoice" }).click();
  await expect(therapist.getByText(amount)).toBeVisible();

  await client.goto("/client/invoices");
  await client.getByRole("listitem").filter({ hasText: amount }).getByRole("link", { name: "Pay" }).click();
  await expect(client.getByText("calmminds@sample", { exact: true })).toBeVisible();
  await expect(client.locator("svg", { has: client.locator("title", { hasText: "UPI" }) })).toBeVisible();
  await shot(client, "day-invoice");
  await client.getByLabel("Transaction number (UTR)").fill(utr);
  await client.getByRole("button", { name: "I have paid" }).click();
  await expect(client.getByText(/will confirm once the payment arrives/)).toBeVisible();

  await therapist.goto("/therapist/payments");
  const row = therapist.getByRole("listitem").filter({ hasText: utr });
  await shot(therapist, "day-payments");
  await row.getByRole("button", { name: "Payment received" }).click();
  await expect(row.getByText("paid", { exact: true })).toBeVisible();
  await client.reload();
  await expect(client.getByRole("heading", { name: /^Receipt/ })).toBeVisible();

  await owner.reload();
  await expect(owner.getByRole("row").filter({ hasText: utr })).toContainText("paid");
  await expect(owner.getByRole("main")).not.toContainText("Rohan");
  await shot(owner, "day-owner");

  await client.goto("/client/sessions");
  await shot(client, "day-sessions");
  const [ics] = await Promise.all([client.waitForEvent("download"), client.getByRole("link", { name: "Add to calendar" }).first().click()]);
  expect(ics.suggestedFilename()).toMatch(/^saarthi-session-\d+\.ics$/);
});
