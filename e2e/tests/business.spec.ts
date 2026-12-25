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

test("a company pays for its staff, who join in private, and the report names nobody", async ({ browser }) => {
  const owner = await signIn(browser, "owner@example.com", "owner123", /\/owner$/);
  await expect(owner.getByRole("heading", { name: /is online$|^Take / }).first()).toBeVisible();
  await shot(owner, "biz-owner-home");
  await owner.getByRole("link", { name: "Companies" }).first().click();
  const company = `Banyan Foods ${Date.now()}`;
  await owner.getByRole("button", { name: "Add a company" }).first().click();
  await owner.getByLabel("Company name").fill(company);
  await owner.getByLabel("Price for each session").fill("1200");
  await owner.getByRole("button", { name: "Create programme" }).click();
  const row = owner.getByRole("listitem").filter({ hasText: company });
  const join = await row.getByText(/\/join\//).first().innerText();
  await expect(row).toContainText("Fewer than 5");
  const sample = owner.getByRole("listitem").filter({ hasText: "Lotus Textiles" });
  await sample.getByRole("button", { name: "Make a report link" }).click();
  const link = await sample.getByText(/company-report#token=/).last().innerText();
  await shot(owner, "biz-companies");

  const visitor = await (await browser.newContext()).newPage();
  await visitor.goto(new URL(join.match(/https?:\S+/)![0]).pathname);
  await expect(visitor.getByText(`${company} pays for 6 sessions`)).toBeVisible();
  await shot(visitor, "biz-join");
  const client = await signIn(browser, "client2@example.com", "client123", /\/client$/);
  await client.goto(new URL(join.match(/https?:\S+/)![0]).pathname);
  await client.getByRole("button", { name: "Join and choose a therapist" }).click();
  await expect(client).toHaveURL(/\/p\//);
  await client.goto("/client/invoices");
  await expect(client.getByText(new RegExp(`${company}: 6 of 6 sessions left`))).toBeVisible();

  const url = new URL(link.match(/https?:\S+/)![0]);
  await visitor.goto(url.pathname + url.hash);
  await expect(visitor.getByRole("heading", { name: "Lotus Textiles" })).toBeVisible();
  await expect(visitor.getByText(/5 or more, of 80 places/)).toBeVisible();
  await shot(visitor, "biz-report");
});

test("a visitor is matched with reasons, and an app sees a card for a shared link", async ({ page, request }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Match me with a therapist" }).first().click();
  await page.getByText("Sleep", { exact: true }).click();
  await page.getByLabel("Most you can pay for a session").selectOption("2000");
  await page.getByRole("button", { name: "Show therapists" }).click();
  await expect(page.getByRole("heading", { name: "Therapists for you" })).toBeVisible();
  await expect(page.getByText("Within your budget").first()).toBeVisible();
  await shot(page, "biz-match");
  const card = await (await request.get("/p/calm-minds-bengaluru", { headers: { "User-Agent": "WhatsApp/2.23" } })).text();
  expect(card).toContain('property="og:title"');
  expect(await (await request.get("/p/calm-minds-bengaluru")).text()).toContain('<div id="root">');
  expect(await (await request.get("/sitemap.xml")).text()).toContain("/p/calm-minds-bengaluru");
  await page.goto("/for-practices");
  await shot(page, "biz-for-practices");
});

test("a client plans the session, says how it was, and takes their record along", async ({ browser }) => {
  const client = await signIn(browser, "client@example.com", "client123", /\/client$/);
  await client.goto("/client/sessions");
  const agenda = client.getByLabel("What would you like to use this session for?").first();
  await agenda.fill("The week before my review");
  await client.getByRole("button", { name: "Save", exact: true }).first().click();
  await expect(client.getByText("Saved. Your therapist can see it.")).toBeVisible();
  await client.getByRole("button", { name: /How was this session\?|Change your answers/ }).first().click();
  for (const group of await client.getByRole("group").all()) await group.getByText("4", { exact: true }).click();
  await shot(client, "biz-feedback");
  await client.getByRole("button", { name: "Send to my therapist" }).click();
  await expect(client.getByRole("button", { name: "Send to my therapist" })).toBeHidden();

  await client.goto("/client/care-record");
  await client.getByLabel("Questionnaire scores").check();
  await client.getByLabel("In my own words").fill("What helped most was the evening routine.");
  await client.getByRole("button", { name: "See what they will see" }).click();
  await client.getByLabel("Who is it for?").fill("New therapist");
  await shot(client, "biz-record");
  await client.getByRole("button", { name: "Make a private link" }).click();
  const link = new URL(await client.getByText(/care-record#token=/).innerText());
  const pin = (await client.getByText(/^PIN/).innerText()).match(/\d{6}/)![0];
  const reader = await (await browser.newContext()).newPage();
  await reader.goto(link.pathname + link.hash);
  await reader.getByLabel("6-digit PIN").fill(pin);
  await reader.getByRole("button", { name: "Open", exact: true }).click();
  await expect(reader.getByText("What helped most was the evening routine.")).toBeVisible();
  await expect(reader.getByText("PHQ-9").first()).toBeVisible();
  await client.getByRole("button", { name: "Done", exact: true }).click();
  await client.reload();
  await client.getByRole("button", { name: "Stop sharing" }).first().click();
  await client.getByRole("button", { name: "Yes, stop it" }).click();
  await expect(client.getByText("New therapist")).toBeHidden();

  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  await therapist.getByRole("link", { name: "Bookings" }).first().click();
  const id = (await (await therapist.request.get("/api/messages")).json()).items.find((i: { name: string }) => i.name !== "Rohan Mehta").user_id;
  await therapist.goto(`/therapist/clients/${id}`);
  await expect(therapist.getByText("The week before my review")).toBeVisible();
  await shot(therapist, "biz-client-file");
});
