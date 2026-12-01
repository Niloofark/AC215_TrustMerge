import { useState } from "react";
import { extractApi, type ExtractResponse } from "../api/extract";
import { submitErrorText } from "../utils/jobs";

// Matches ExtractField's eight supported values in the generated API schema.
const EXTRACT_FIELD_COUNT = 8;

export function PasteTextJob({ maxChars, extracted, onExtracted, onStartOver }: {
  maxChars: number;
  extracted?: ExtractResponse;
  onExtracted: (response: ExtractResponse) => void;
  onStartOver: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  async function readText() {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError(undefined);
    try {
      onExtracted(await extractApi.extract(text));
    } catch (err) {
      setError(submitErrorText(err));
    } finally {
      setBusy(false);
    }
  }

  if (extracted) {
    const found = extracted.fields.length;
    const leftOut = EXTRACT_FIELD_COUNT - found;
    return (
      <div className="paste-text-result">
        <p className="notice notice-ok" role="status">
          Found {found} of {EXTRACT_FIELD_COUNT} fields. {leftOut} {leftOut === 1 ? "was" : "were"} not found or not supported by the text.
        </p>
        <button type="button" className="link-button" onClick={onStartOver}>Paste different text</button>
      </div>
    );
  }

  return (
    <div className="paste-text-job">
      <label className="field">
        <span>Text about one company</span>
        <textarea value={text} maxLength={maxChars} disabled={busy} onChange={(event) => setText(event.target.value)} />
        <span className="hint">{text.length.toLocaleString()} of {maxChars.toLocaleString()} characters</span>
      </label>
      <p className="notice" role="note">The text you paste is sent to Google's Gemini model on Vertex AI to read it. Don't paste private or confidential text.</p>
      <div className="submit-row">
        <button type="button" className="button primary" disabled={!text.trim() || busy} onClick={() => void readText()}>
          {busy ? "Reading the text…" : "Read the text"}
        </button>
        {error && <p className="notice notice-error" role="alert">Could not read the text: {error}</p>}
      </div>
    </div>
  );
}
