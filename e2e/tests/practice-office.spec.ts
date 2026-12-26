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
const local = (link: string) => { const u = new URL(link.match(/https?:\S+/)![0]); return u.pathname + u.hash; };

test("the owner invites a receptionist, who books for a client and never sees care", async ({ browser }) => {
  const owner = await signIn(browser, "owner@example.com", "owner123", /\/owner$/);
  const email = `desk${Date.now()}@example.com`;
  await owner.getByLabel("Their email").first().fill(email);
  await owner.getByRole("button", { name: "Invite to front desk" }).first().click();
  const link = await owner.getByText(/front-desk#token=/).innerText();
  await shot(owner, "office-owner");

  const desk = await (await browser.newContext()).newPage();
  await desk.goto(local(link));
  await desk.getByLabel("Your name").fill("Asha Pillai");
  await desk.getByLabel(/Choose a password/).fill("desk-password-1");
  await desk.getByRole("button", { name: "Create my account" }).click();
  await expect(desk).toHaveURL(/\/desk$/);
  await desk.getByRole("link", { name: "Book" }).first().click();
  await desk.getByLabel("Name or email").fill("client2");
  await desk.getByRole("button", { name: /client2@example.com/ }).click();
  await desk.getByLabel("Therapist", { exact: true }).selectOption({ index: 1 });
  await desk.locator("fieldset label").last().click();
  await shot(desk, "office-book");
  await desk.getByRole("button", { name: "Book this time" }).click();
  await expect(desk.getByText(/is booked for/)).toBeVisible();
  await desk.getByRole("link", { name: "Payments" }).first().click();
  await expect(desk.getByRole("heading", { name: "Payments" })).toBeVisible();
  await shot(desk, "office-payments");
  await desk.goto("/therapist/clients");
  await expect(desk).not.toHaveURL(/therapist/);

  await owner.reload();
  await owner.getByRole("listitem").filter({ hasText: email }).getByRole("button", { name: "Remove" }).click();
  await owner.getByRole("button", { name: "Yes, remove" }).click();
  await expect(owner.getByText(email)).toBeHidden();
  expect((await desk.request.get("/api/desk/day")).status()).toBe(401);
});

test("a company gets an invoice, pays it, and the practice pays for its plan", async ({ browser }) => {
  const owner = await signIn(browser, "owner@example.com", "owner123", /\/owner$/);
  await owner.goto("/owner/companies");
  const row = owner.getByRole("listitem").filter({ hasText: "Lotus Textiles" }).first();
  await row.getByRole("button", { name: "Make invoice" }).click();
  await row.getByLabel("Company's address (optional)").fill("12 Mill Road, Bengaluru");
  await row.getByRole("button", { name: "Create invoice" }).click();
  const link = await row.getByRole("link", { name: "Open" }).getAttribute("href");
  await shot(owner, "office-company");
  const company = await (await browser.newContext()).newPage();
  await company.goto(local(link!));
  await expect(company.getByRole("heading", { name: /^Invoice S/ })).toBeVisible();
  await shot(company, "office-invoice");
  await company.getByLabel(/transaction or UTR number/).fill("UTR20270110");
  await company.getByRole("button", { name: "We have paid" }).click();
  await expect(company.getByText(/will check that the payment/)).toBeVisible();
  await owner.reload();
  await row.getByRole("button", { name: "Record payment" }).click();
  await row.getByRole("button", { name: "The money is here" }).click();
  await expect(row.getByText("paid", { exact: true })).toBeVisible();

  await owner.goto("/owner/plan");
  await expect(owner.getByText(/You are trying everything until/).first()).toBeVisible();
  await owner.getByRole("button", { name: "Choose Clinic" }).first().click();
  await owner.getByLabel(/enter the transaction number/).fill(`UPI${Date.now()}`);
  await shot(owner, "office-plan");
  await owner.getByRole("button", { name: "I have paid" }).click();
  await expect(owner.getByText("We are checking your last payment.").first()).toBeVisible();
  const admin = await signIn(browser, "admin@example.com", "admin123", /\/admin$/);
  await admin.goto("/admin/plans");
  await admin.getByRole("button", { name: "Money arrived" }).first().click();
  await admin.getByRole("button", { name: "Yes, it arrived" }).click();
  await expect(admin.getByText("received").first()).toBeVisible();
  await owner.reload();
  await expect(owner.getByText(/Paid until/).first()).toBeVisible();

  await admin.goto("/admin/activity");
  await admin.getByRole("button", { name: "Check the log" }).click();
  await expect(admin.getByText(/sealed entries are as they were written/)).toBeVisible();
  await shot(admin, "office-activity");
});

test("a therapist writes their own intake form", async ({ browser }) => {
  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  await therapist.goto("/therapist/intake-form");
  await expect(therapist.getByRole("heading", { name: /intake/i }).first()).toBeVisible();
  await shot(therapist, "office-intake");
});
