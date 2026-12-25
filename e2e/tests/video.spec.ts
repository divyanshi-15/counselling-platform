import { expect, test, type Browser, type Page } from "@playwright/test";

const SHOTS = process.env.E2E_SHOTS;
const shot = async (page: Page, name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); };

async function person(browser: Browser) {
  const context = await browser.newContext({ permissions: ["camera", "microphone"] });
  return context.newPage();
}

const playing = (page: Page, label: string) => expect.poll(() => page.getByLabel(label, { exact: true }).evaluate((v: HTMLVideoElement) => v.videoWidth > 0 && v.currentTime > 0), { timeout: 20_000 }).toBe(true);

test("video session with the AI note-taker", async ({ browser }) => {
  const client = await person(browser), therapist = await person(browser);
  await client.goto("/signup");
  await client.getByLabel("Name").fill("Kavya Iyer");
  await client.getByLabel("Email").fill(`video-${Date.now()}@example.com`);
  await client.getByLabel(/^Password/).fill("first-password");
  await client.getByRole("button", { name: "Create account" }).click();
  await expect(client).toHaveURL(/\/client$/);
  await client.goto("/p/calm-minds-bengaluru");
  await client.locator("div.shadow-sm", { hasText: /Dr Meera Krishnan/ }).getByRole("link", { name: "Book a session" }).first().click();
  await client.getByRole("button", { name: "Select" }).nth(4).click();
  await client.getByRole("button", { name: /^Confirm/ }).click();
  await expect(client.getByRole("heading", { name: "Booking confirmed" })).toBeVisible();
  await client.goto("/client");
  await client.getByRole("link", { name: "Join session" }).click();
  await client.getByLabel("I have read this and I agree").check();
  await client.getByRole("button", { name: "Continue" }).click();
  await client.getByRole("button", { name: "Join now" }).click();
  await expect(client.getByText(/^Waiting for Dr Meera/)).toBeVisible();
  const id = client.url().split("/").pop();

  await therapist.goto(`/login?next=/therapist/bookings/${id}`);
  await therapist.getByLabel("Email").fill("therapist@example.com");
  await therapist.getByLabel("Password").fill("therapist123");
  await therapist.getByRole("button", { name: "Log in", exact: true }).click();
  await therapist.getByRole("link", { name: "Open session room" }).click();
  await therapist.getByRole("button", { name: "Join now" }).click();
  await expect(client.getByText("Your therapist is here and will let you in shortly.")).toBeVisible();
  await therapist.getByRole("button", { name: "Admit Kavya Iyer" }).click();
  await playing(therapist, "Kavya Iyer");
  await playing(client, "Dr Meera Krishnan");
  await expect(therapist.getByText("Connecting…")).toBeHidden();

  // a reload on either side reconnects by itself once they rejoin
  await client.reload();
  await client.getByRole("button", { name: "Join now" }).click();
  await playing(client, "Dr Meera Krishnan");
  await playing(therapist, "Kavya Iyer");

  await therapist.getByRole("button", { name: "Ask to use it" }).click();
  await shot(client, "call-client-asked");
  await client.getByRole("button", { name: "Yes, that is fine" }).click();
  await expect(client.getByText("AI note-taker is on")).toBeVisible();
  await expect(therapist.getByText(/^Listening/)).toBeVisible();
  const uploaded = therapist.waitForResponse((r) => r.url().includes("/note-taker/audio") && r.ok());
  await uploaded;
  await shot(therapist, "call-therapist");
  await therapist.getByLabel("Session notes (private to you)").fill("Typed during the call.");
  await therapist.getByRole("button", { name: "End session" }).click();
  await therapist.getByRole("button", { name: "Yes, end it" }).click();
  await expect(client.getByText("The session has ended.")).toBeVisible();
  await therapist.getByRole("link", { name: "Open session page" }).click();
  await expect(therapist.getByLabel("Session notes (private to you)")).toHaveValue("Typed during the call."); // saved without being asked
  await expect(therapist.getByLabel("Edit, then save as your session note")).toHaveValue(/Client reported/, { timeout: 30_000 });
  await shot(therapist, "note-draft");
  await therapist.getByRole("button", { name: "Save as session note" }).click();
  await expect(therapist.getByLabel("Session notes (private to you)")).toHaveValue(/Client reported/);
  await expect(therapist.getByRole("button", { name: "Save as session note" })).toBeHidden();
});
