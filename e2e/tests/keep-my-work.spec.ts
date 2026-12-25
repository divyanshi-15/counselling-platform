import { expect, test, type Page } from "@playwright/test";

async function join(page: Page): Promise<string> {
  const email = `keep-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`;
  await expect(page.getByRole("heading", { name: "Sign up" })).toBeVisible(); // the page before it has a form with a name too
  await page.getByLabel("Name").fill("Kavya Iyer");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel(/^Password/).fill("first-password");
  await page.getByRole("button", { name: "Create account" }).click();
  return email;
}

test("the time chosen before signing up is still chosen afterwards", async ({ page }) => {
  await page.goto("/p/calm-minds-bengaluru");
  await page.locator("div.shadow-sm", { hasText: /Dr Meera Krishnan/ }).getByRole("link", { name: "Book a session" }).first().click();
  await expect(page).toHaveURL(/\/signup\?next=/);
  await join(page);
  await expect(page).toHaveURL(/\/client\/book\/\d+/);
  await page.getByRole("button", { name: "Select" }).nth(6).click();
  await expect(page.getByRole("button", { name: /^Confirm/ })).toBeInViewport();
});

test("a signed-out client logs back in and keeps what they wrote", async ({ page }) => {
  await page.goto("/signup");
  await join(page);
  await expect(page).toHaveURL(/\/client$/);
  await page.goto("/client/journal");
  const box = page.locator("textarea").last();
  await box.fill("A long walk helped today.");
  await page.context().clearCookies();
  await page.getByRole("button", { name: "Save entry" }).click();
  const again = page.getByRole("dialog", { name: "Please log in again" });
  await expect(again).toBeVisible();
  await expect(again.getByText(/14416/)).toBeVisible();
  await again.getByLabel("Password").fill("first-password");
  await again.getByRole("button", { name: "Carry on" }).click();
  await expect(again).toBeHidden();
  await expect(box).toHaveValue("A long walk helped today.");
  await page.getByRole("button", { name: "Save entry" }).click();
  await expect(page.getByText("A long walk helped today.").last()).toBeVisible();
  await expect(box).toHaveValue("");
});
