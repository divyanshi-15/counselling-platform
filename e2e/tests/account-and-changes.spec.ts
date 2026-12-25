import { expect, test, type Page } from "@playwright/test";

/** Script errors and blocked resources on any page visited (the content security policy reports through the console). */
function watch(page: Page): string[] {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error" && /Content Security Policy|Refused to/i.test(m.text())) problems.push(m.text()); });
  return problems;
}

async function register(page: Page): Promise<string> {
  const email = `e2e-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Name").fill("Kavya Iyer");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel(/^Password/).fill("first-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/client$/);
  return email;
}

async function logIn(page: Page, email: string, password: string) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in", exact: true }).click();
}

test("a client moves and then cancels a session", async ({ page }) => {
  const problems = watch(page);
  await register(page);
  await page.goto("/p/calm-minds-bengaluru");
  await page.locator("div.shadow-sm", { hasText: /Dr Meera Krishnan/ }).getByRole("link", { name: "Book a session" }).first().click();
  await page.getByRole("button", { name: "Select" }).nth(8).click(); // far enough ahead to be changeable
  await page.getByRole("button", { name: /^Confirm/ }).click();
  await expect(page.getByRole("heading", { name: "Booking confirmed" })).toBeVisible();

  await page.goto("/client");
  await page.getByRole("link", { name: "Move session" }).click();
  await expect(page.getByRole("heading", { name: "Move your session" })).toBeVisible();
  await page.getByRole("button", { name: "Select" }).nth(9).click();
  const chosen = (await page.getByRole("button", { name: /^Confirm/ }).innerText()).replace("Confirm ", "");
  await page.getByRole("button", { name: /^Confirm/ }).click();
  await expect(page.getByRole("heading", { name: "Session moved" })).toBeVisible();
  await page.getByRole("link", { name: "Back to my dashboard" }).click();
  await expect(page.getByText(chosen)).toBeVisible();

  await page.getByRole("button", { name: "Cancel session" }).click();
  await page.getByRole("button", { name: "Keep it" }).click();
  await expect(page.getByText(chosen)).toBeVisible();
  await page.getByRole("button", { name: "Cancel session" }).click();
  await page.getByRole("button", { name: "Yes, cancel it" }).click();
  await expect(page.getByText("No upcoming session.")).toBeVisible();
  expect(problems).toEqual([]);
});

test("account page: language, password, data download and logging out everywhere", async ({ page, browser }) => {
  const problems = watch(page);
  const email = await register(page);
  const other = await (await browser.newContext()).newPage();
  await other.goto("/login");
  await logIn(other, email, "first-password");
  await expect(other).toHaveURL(/\/client$/);

  await page.getByRole("link", { name: "Account" }).click();
  await page.getByLabel("Current password").fill("first-password");
  await page.getByLabel(/^New password/).fill("second-password");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText(/^Password changed/)).toBeVisible();

  // the other device is asked to log in again, and lands back where it was
  await other.goto("/client/journal");
  await expect(other).toHaveURL(/\/login\?next=%2Fclient%2Fjournal/);
  await logIn(other, email, "second-password");
  await expect(other).toHaveURL(/\/client\/journal$/);

  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Download my data" }).click()]);
  expect(download.suggestedFilename()).toBe("saarthi-my-data.json");

  await page.getByLabel("Language").selectOption("hi");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { name: "मेरा खाता", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "सभी डिवाइस से लॉग आउट करें" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await other.goto("/client");
  await expect(other).toHaveURL(/\/login/);
  expect(problems).toEqual([]);
});

test("pages fit a phone and run under the content security policy", async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 375, height: 812 } })).newPage();
  const problems = watch(page);
  const fits = async (path: string) => {
    await page.goto(path);
    await expect(page.getByRole("contentinfo")).toBeVisible();
    await page.waitForLoadState("networkidle");
    await expect(page.getByRole("banner").getByRole("img", { name: "Saarthi" }).filter({ visible: true }), path).toHaveCount(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), path).toBeLessThanOrEqual(0);
  };
  for (const path of ["/", "/directory", "/match", "/for-practices", "/join", "/join/LOTUS234", "/company-report", "/care-record", "/p/calm-minds-bengaluru", "/login", "/signup", "/forgot-password", "/reset-password", "/safety", "/privacy", "/contact", "/no-such-page"]) await fits(path);
  await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
  for (const [email, password, home, paths] of [
    ["client@example.com", "client123", /\/client$/, ["/client", "/client/check-in", "/client/journal", "/client/insights", "/client/journeys", "/client/reminders", "/client/sessions", "/client/invoices", "/client/messages", "/client/screening", "/client/screening/PCL5", "/client/care-record", "/account"]],
    ["therapist@example.com", "therapist123", /\/therapist$/, ["/therapist", "/therapist/clients", "/therapist/groups", "/therapist/resources", "/therapist/inbox", "/therapist/bookings", "/therapist/availability", "/therapist/payments", "/therapist/messages", "/therapist/profile", "/therapist/activity"]],
    ["owner@example.com", "owner123", /\/owner$/, ["/owner", "/owner/payments", "/owner/companies", "/owner/web-address", "/owner/enquiries"]],
  ] as [string, string, RegExp, string[]][]) {
    await page.context().clearCookies();
    await page.goto("/login");
    await logIn(page, email, password);
    await expect(page).toHaveURL(home);
    for (const path of paths) await fits(path);
  }
  expect(problems).toEqual([]);
});
