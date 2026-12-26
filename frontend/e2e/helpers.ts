import type { Page } from "@playwright/test";
import { expect } from "@playwright/test";

// Shared real-backend onboarding path for every e2e spec that needs an
// authenticated Owner with an organization - each call uses its own
// unique email, so specs never collide with each other or with a
// non-empty test database.
export async function registerLoginAndCreateOrg(page: Page): Promise<{ email: string; orgName: string }> {
  const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `e2e-${unique}@flowdesk-e2e.example.com`;
  const orgName = `E2E Org ${unique}`;
  const password = "correct horse battery";

  // Email-first sign-up through the UI: the address only, then the
  // "check your email" step.
  await page.goto("/register");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  // The confirmation link only exists in the email (logged by the e2e
  // backend, never sent), so create the account through the API instead.
  // The e2e backend runs with FLASK_ENV=testing, where
  // EMAIL_VERIFICATION_REQUIRED is off and a sign-up carrying a name and
  // password creates the account directly (refused in production).
  const created = await page.request.post("/api/v1/auth/register", {
    data: { email, name: "E2E Owner", password },
  });
  expect(created.status()).toBe(202);

  await page.getByRole("link", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Log in to FlowDesk" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();

  await expect(page.getByRole("link", { name: "Create your first organization" })).toBeVisible();
  await page.getByRole("link", { name: "Create your first organization" }).click();

  await expect(page.getByRole("heading", { name: "Create an organization" })).toBeVisible();
  await page.getByLabel("Organization name").fill(orgName);
  await page.getByRole("button", { name: "Create organization" }).click();

  await expect(page.getByRole("navigation", { name: "Primary" })).toBeVisible();
  return { email, orgName };
}
