import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PasteTextJob } from "./PasteTextJob";

describe("PasteTextJob", () => {
  it("shows the privacy notice, character limit, and read button", () => {
    const html = renderToStaticMarkup(<PasteTextJob maxChars={20_000} onExtracted={() => {}} onStartOver={() => {}} />);
    expect(html.replaceAll("&#x27;", "'")).toContain("The text you paste is sent to Google's Gemini model on Vertex AI to read it. Don't paste private or confidential text.");
    expect(html).toContain("0 of 20,000 characters");
    expect(html).toContain("Read the text");
  });

  it("counts every omitted supported field, not only values the server named as dropped", () => {
    const html = renderToStaticMarkup(<PasteTextJob maxChars={20_000} onExtracted={() => {}} onStartOver={() => {}} extracted={{ suggested_id: "web-0123456789", fields: [], dropped: [{ field: "country", reason: "empty" }], model: "test", text_chars: 10 }} />);
    expect(html).toContain("Found 0 of 8 fields. 8 were left out because the text did not back them up.");
    expect(html).toContain("Paste different text");
  });

  it("counts missing values when Gemini returns no dropped entries", () => {
    const html = renderToStaticMarkup(<PasteTextJob maxChars={20_000} onExtracted={() => {}} onStartOver={() => {}} extracted={{ suggested_id: "web-0123456789", fields: [{ field: "name", value: "Acme", quote: "Acme", start: 0, end: 4 }, { field: "country", value: "Canada", quote: "Canada", start: 10, end: 16 }], dropped: [], model: "test", text_chars: 16 }} />);
    expect(html).toContain("Found 2 of 8 fields. 6 were left out because the text did not back them up.");
  });
});
