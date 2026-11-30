import { useRef, useState } from "react";
import { api, type SourcePreview } from "../api/client";

/** Preview an uploaded CSV without changing the loaded pipeline run. */
export function SourceUpload({ onPreview }: { onPreview: (preview: SourcePreview, file: File) => void }) {
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const pending = useRef(false);

  async function previewFile(file: File | undefined) {
    // A ref also guards consecutive drop events before React updates the button.
    if (!file || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError(undefined);
    try {
      onPreview(await api.previewSource(file), file);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="source-upload" aria-labelledby="upload-title">
      <div
        className={`dropzone${dragging ? " is-dragging" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          void previewFile(event.dataTransfer.files[0]);
        }}
        aria-busy={busy}
      >
        <p id="upload-title">Preview another source (CSV)</p>
        <div className="upload-row">
          <label className={`button tiny${busy ? " is-disabled" : ""}`}>
            {busy ? "Reading the file…" : "Choose CSV file"}
            <input
              type="file"
              accept=".csv,text/csv"
              className="visually-hidden"
              disabled={busy}
              onChange={(event) => {
                void previewFile(event.target.files?.[0]);
                event.target.value = "";
              }}
            />
          </label>
          <span className="hint">or drop a CSV here</span>
        </div>
        <p className="hint" role="status">
          {busy ? "Reading columns and suggesting mappings…" : "Shows how its columns would map to the schema. It does not add the source to this run or start the pipeline."}
        </p>
      </div>
      {error && (
        <p className="notice notice-error" role="alert">
          Could not preview the file: {error}
        </p>
      )}
    </section>
  );
}
