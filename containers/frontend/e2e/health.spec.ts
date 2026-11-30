import { expect, test } from "@playwright/test";

// The review app's nginx forwards /api/ to the API container; health is the one route that needs no key.
test("the API answers /api/health through the review app", async ({ request }) => {
  const response = await request.get("/api/health");
  expect(response.ok()).toBe(true);
  const body = await response.json();
  expect(body.status).toBe("ok");
  // The bundled sample run is always listed.
  expect(body.runs).toBeGreaterThanOrEqual(1);
});
