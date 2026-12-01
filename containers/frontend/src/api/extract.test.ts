import { afterEach, expect, it, vi } from "vitest";
import { extractApi } from "./extract";

afterEach(() => vi.unstubAllGlobals());

it("posts pasted text as JSON to the extract route", async () => {
  const fetchMock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ fields: [] }), { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  await extractApi.extract("Acme was founded in 2001.");
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/extract");
  expect(init?.method).toBe("POST");
  expect(new Headers(init?.headers).get("Content-Type")).toBe("application/json");
  expect(JSON.parse(init?.body as string)).toEqual({ text: "Acme was founded in 2001." });
});
