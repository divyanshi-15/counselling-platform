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
const clientFile = async (therapist: Page, name: string) => `/therapist/clients/${(await (await therapist.request.get("/api/messages")).json()).items.find((i: { name: string }) => i.name === name).user_id}`;

test("resources: written, shared, read and marked as opened", async ({ browser }) => {
  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  const client = await signIn(browser, "client2@example.com", "client123", /\/client$/);
  const title = `A slow breath ${Date.now()}`;
  await therapist.goto("/therapist/resources");
  await therapist.getByRole("button", { name: "Add a resource" }).click();
  await therapist.getByLabel("Title").fill(title);
  await therapist.getByLabel("One-line summary").fill("Two minutes, anywhere.");
  await therapist.getByRole("textbox", { name: "Article" }).fill("Breathe out for longer than you breathe in.");
  await therapist.getByRole("button", { name: "Save", exact: true }).click();
  await expect(therapist.getByText(title)).toBeVisible();
  await shot(therapist, "tools-library");

  const file = await clientFile(therapist, "Rohan Mehta");
  await therapist.goto(file);
  await therapist.getByLabel("Resource to share").selectOption({ label: title });
  await therapist.getByRole("button", { name: "Share", exact: true }).click();
  await expect(therapist.getByRole("listitem").filter({ hasText: title })).toContainText("not opened yet");

  await client.goto("/client/resources");
  await client.getByRole("link", { name: title }).click();
  await expect(client.getByText("Breathe out for longer than you breathe in.")).toBeVisible();
  await shot(client, "tools-article");
  await therapist.reload();
  await expect(therapist.getByRole("listitem").filter({ hasText: title })).not.toContainText("not opened yet");
});

test("a file travels in a message and only as the type it claims to be", async ({ browser }) => {
  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  const client = await signIn(browser, "client2@example.com", "client123", /\/client$/);
  await client.goto("/client/messages");
  await client.getByRole("main").getByRole("link").first().click();
  const name = `letter-${Date.now()}.pdf`;
  await client.locator("#msg-file").setInputFiles({ name: "page.pdf", mimeType: "application/pdf", buffer: Buffer.from("<script>") });
  await client.getByRole("button", { name: "Send", exact: true }).click();
  await expect(client.getByRole("alert")).toBeVisible();
  await client.locator("#msg-file").setInputFiles({ name, mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\nhello\n%%EOF") });
  await client.getByRole("button", { name: "Send", exact: true }).click();
  await expect(client.getByRole("link", { name: new RegExp(name) })).toBeVisible();
  await shot(client, "tools-file");
  await therapist.goto((await clientFile(therapist, "Rohan Mehta")).replace("clients", "messages"));
  const [download] = await Promise.all([therapist.waitForEvent("download"), therapist.getByRole("link", { name: new RegExp(name) }).click()]);
  expect(download.suggestedFilename()).toBe(name);
});

test("reviews and groups are on the public profile, without names", async ({ page }) => {
  await page.goto("/directory");
  await page.locator('a[href^="/therapists/"]').first().click();
  await expect(page.getByRole("heading", { name: "Reviews" })).toBeVisible();
  await expect(page.getByText("Shown without names.")).toBeVisible();
  await shot(page, "tools-profile");
  await page.goto("/p/calm-minds-bengaluru");
  await expect(page.getByRole("heading", { name: "Good reads" })).toBeVisible();
  await expect(page.getByText("Calmer evenings").first()).toBeVisible();
  await shot(page, "tools-practice");
});

test("an answer about a client cites their records", async ({ browser }) => {
  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  await therapist.goto(await clientFile(therapist, "Rohan Mehta"));
  await therapist.getByLabel("Your question").fill("What do the session dates say?");
  await therapist.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(therapist.getByText("AI answer, please confirm")).toBeVisible({ timeout: 30_000 });
  await therapist.getByRole("button", { name: /^\[R\d+\]$/ }).first().click();
  await expect(therapist.getByText(/Booked sessions, newest first/)).toBeVisible();
  await shot(therapist, "tools-ask");
  await therapist.getByLabel("Your question").fill("Any mention of zebras?");
  await therapist.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(therapist.getByText("The records do not answer this.")).toBeVisible({ timeout: 30_000 });
});

test("an owner connects their own address, and a visitor there sees the practice", async ({ browser }) => {
  const owner = await signIn(browser, "owner@example.com", "owner123", /\/owner$/);
  const card = owner.getByRole("heading", { name: "Your own web address" }).locator("..");
  await card.getByLabel("An address you already own").first().fill("calmminds.in");
  await card.getByRole("button", { name: "Use this address" }).first().click();
  await expect(card.getByText("_saarthi.calmminds.in")).toBeVisible();
  await shot(owner, "tools-address");
  await card.getByRole("button", { name: "Remove address" }).click();
  await card.getByRole("button", { name: "Yes, remove" }).click();
  await expect(card.getByText("_saarthi.calmminds.in")).toBeHidden();

  // the page itself, with the lookup answered the way it is once DNS is in place
  const visitor = await (await browser.newContext()).newPage();
  await visitor.route("**/api/site", (r) => r.fulfill({ json: { slug: "calm-minds-bengaluru", name: "Calm Minds" } }));
  await visitor.goto("/");
  await expect(visitor.getByRole("heading", { name: "Verified therapists" })).toBeVisible();
  await expect(visitor.getByRole("banner").getByText("Calm Minds")).toBeVisible();
  await expect(visitor.getByRole("banner").getByRole("link", { name: "Find a therapist" })).toHaveCount(0);
  await shot(visitor, "tools-own-site");
});

test("the group and package are offered to clients", async ({ browser }) => {
  const client = await signIn(browser, "client2@example.com", "client123", /\/client$/);
  await client.goto("/client/groups");
  await expect(client.getByText("Calmer evenings").first()).toBeVisible();
  await shot(client, "tools-groups");
  await client.goto("/client/sessions");
  await expect(client.getByRole("main")).toBeVisible();
  await shot(client, "tools-sessions");
});
