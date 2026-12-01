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

  it("shows only the safe field count after a response", () => {
    const html = renderToStaticMarkup(<PasteTextJob maxChars={20_000} onExtracted={() => {}} onStartOver={() => {}} extracted={{ suggested_id: "web-0123456789", fields: [], dropped: [{ field: "country", reason: "empty" }], model: "test", text_chars: 10 }} />);
    expect(html).toContain("Found 0 of 8 fields. 1 was left out because the text did not back it up.");
    expect(html).toContain("Paste different text");
  });
});
