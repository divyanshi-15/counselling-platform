import { createHmac } from "node:crypto";
import { expect, test } from "@playwright/test";

/** The six digits an authenticator app would show (RFC 6238). */
function code(secret: string, ahead = 0) {
  const bits = [...secret].map((c) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(c).toString(2).padStart(5, "0")).join("");
  const key = Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
  const step = Buffer.alloc(8);
  step.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + ahead));
  const d = createHmac("sha1", key).update(step).digest();
  return String((d.readUInt32BE(d[19] & 15) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

test("two-step login: turn it on, log in with a code, then with a recovery code", async ({ page }) => {
  const email = `two-step-${Date.now()}@example.com`, password = "a-long-password";
  await page.goto("/signup");
  await page.getByLabel("Name").fill("Tara Sen");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel(/^Password/).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/client$/);
  await page.goto("/account");
  await page.getByRole("button", { name: "Set up two-step login" }).click();
  await page.locator("#ts-pass").fill(password);
  await page.getByRole("button", { name: "Continue" }).click();
  const secret = (await page.getByText("Or type this key").locator("span").textContent())!;
  await page.getByLabel("Code from the app").fill(code(secret));
  await page.getByRole("button", { name: "Turn on" }).click();
  const recovery = (await page.getByRole("list", { name: "Recovery codes" }).getByRole("listitem").first().textContent())!;
  await page.getByRole("button", { name: "I have saved them" }).click();
  await expect(page.getByText("On. You have 8 recovery codes left.")).toBeVisible();

  for (const answer of [() => code(secret, 1), () => recovery]) {
    await page.getByRole("button", { name: "Log out", exact: true }).click();
    await page.goto("/login");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Log in", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Enter your code" })).toBeVisible();
    await page.getByLabel("Code from your authenticator app").fill(answer());
    await page.getByRole("button", { name: "Log in", exact: true }).click();
    await expect(page).toHaveURL(/\/client$/);
  }
});
