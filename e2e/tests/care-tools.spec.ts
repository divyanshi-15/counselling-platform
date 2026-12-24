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

test("questionnaire, homework and messages between a client and their therapist", async ({ browser }) => {
  const therapist = await signIn(browser, "therapist@example.com", "therapist123", /\/therapist$/);
  const client = await signIn(browser, "client2@example.com", "client123", /\/client$/);
  const file = `/therapist/clients/${(await (await therapist.request.get("/api/messages")).json()).items.find((i: { name: string }) => i.name === "Rohan Mehta").user_id}`;

  // the therapist sends a questionnaire and their own homework task
  await therapist.goto(file);
  await therapist.getByLabel("Questionnaire").selectOption("DASS21");
  await therapist.getByRole("button", { name: "Send to client" }).click();
  await expect(therapist.getByText(/DASS-21: waiting for the client/)).toBeVisible();
  const task = `Call one friend ${Date.now()}`;
  await therapist.getByLabel("Task", { exact: true }).fill(task);
  await therapist.getByLabel("Instructions (optional)").fill("Ten minutes is enough.");
  await therapist.getByRole("button", { name: "Give homework" }).click();
  await expect(therapist.getByText(task)).toBeVisible();

  // the client finds both through the bell
  await client.goto("/client");
  await client.getByRole("button", { name: /^Notifications \(/ }).click();
  await shot(client, "care-bell");
  await client.getByRole("link", { name: /sent you a questionnaire/ }).first().click();
  await client.locator('a[href="/client/screening/DASS21"]').first().click();
  for (let i = 0; i < 21; i++) {
    await client.getByLabel("Applied to me to some degree, or some of the time").check();
    if (i === 3) await shot(client, "care-question");
    await client.getByRole("button", { name: i < 20 ? "Next" : "Finish" }).click();
  }
  await expect(client.getByText("Depression 14/42 · Anxiety 14/42 · Stress 14/42")).toBeVisible();
  await expect(client.getByRole("main")).not.toContainText("moderate");
  await client.goto("/client");
  await client.locator("div.shadow-sm", { hasText: task }).getByRole("link", { name: "Open" }).click();
  await expect(client.getByText("Ten minutes is enough.")).toBeVisible();
  await client.getByLabel(/How did it go/).fill("We talked for twenty minutes.");
  for (const n of await client.locator("input[type=number]").all()) await n.fill("4");
  await client.getByRole("button", { name: "Save check-in" }).click();
  await expect(client.getByText("Check-in saved.")).toBeVisible({ timeout: 30_000 });

  // results and answers reach the therapist, who replies
  await therapist.goto(file);
  await expect(therapist.getByText(/Depression 14\/42 \(moderate\)/).first()).toBeVisible();
  const item = therapist.getByRole("listitem").filter({ hasText: task });
  await item.getByRole("button", { name: "Give feedback" }).click();
  await item.getByLabel("Feedback to the client").fill("Lovely. Same again next week?");
  await item.getByRole("button", { name: "Send feedback" }).click();
  await expect(item.getByText("Your feedback: Lovely. Same again next week?")).toBeVisible();
  await shot(therapist, "care-file");
  await therapist.getByRole("link", { name: "Message", exact: true }).click();
  await therapist.getByLabel("Your message").fill("See you on Thursday.");
  await therapist.getByRole("button", { name: "Send" }).click();
  await expect(therapist.getByRole("log")).toContainText("See you on Thursday.");

  await client.goto("/client/messages");
  await client.getByRole("link", { name: /new/ }).first().click();
  await expect(client.getByRole("log")).toContainText("See you on Thursday.");
  await client.getByLabel("Your message").fill("I want to end my life");
  await client.getByRole("button", { name: "Send" }).click();
  await expect(client.getByRole("alert")).toContainText("Tele-MANAS on 14416");
  await client.getByRole("button", { name: "Back to messages" }).click();
  await shot(client, "care-thread");
});
