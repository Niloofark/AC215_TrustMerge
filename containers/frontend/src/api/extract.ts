import { request } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type ExtractResponse = Schemas["ExtractResponse"];

/** Read one pasted company description. The server validates every proposed value against its quote. */
export const extractApi = {
  extract: (text: string) =>
    request<ExtractResponse>("/api/extract", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    }),
};
