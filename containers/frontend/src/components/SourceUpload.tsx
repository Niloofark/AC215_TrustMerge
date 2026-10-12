import { useState } from "react";
import { api, type SourcePreview } from "../api/client";
import { formatCount } from "../utils/format";

/**
 * Upload a CSV to see its columns and the suggested mapping to the target
 * schema. This is a preview only: the loaded run does not change.
 */
export function SourceUpload({ titleOf }: { titleOf: (attribute: string) => string }) {
  const [preview, setPreview] = useState<SourcePreview>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  async function previewFile(file: File | undefined) {
    // One preview at a time, so a slow earlier file cannot overwrite a later one.
    if (!file || busy) return;
    setBusy(true);
    setError(undefined);
    setPreview(undefined);
    try {
      setPreview(await api.previewSource(file));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="section" aria-labelledby="upload-title">
      <h2 id="upload-title">Add a source</h2>
      <label
        className={`dropzone${dragging ? " is-dragging" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          previewFile(event.dataTransfer.files[0]);
        }}
      >
        <input
          type="file"
          accept=".csv,text/csv"
          className="visually-hidden"
          disabled={busy}
          onChange={(event) => {
            previewFile(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
        <span className="dropzone-title">{busy ? "Reading the file…" : "Choose a CSV file, or drop one here"}</span>
        <span className="hint">Shows its columns and how they map to the target schema. The loaded run is not changed.</span>
      </label>

      {error && (
        <p className="notice notice-error" role="alert">
          Could not preview the file: {error}
        </p>
      )}
      {preview && (
        <div className="preview">
          <p>
            <strong>{preview.filename}</strong>: {formatCount(preview.n_rows)} rows, {preview.n_columns} columns
          </p>
          {preview.unmapped_required.length > 0 && (
            <p className="notice notice-warn">
              No column maps to these required attributes: {preview.unmapped_required.map(titleOf).join(", ")}.
            </p>
          )}
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Column</th>
                  <th scope="col">Sample values</th>
                  <th scope="col">Maps to</th>
                  <th scope="col" className="num">
                    Match score
                  </th>
                </tr>
              </thead>
              <tbody>
                {preview.columns.map((column) => (
                  <tr key={column.name}>
                    <th scope="row">
                      {column.name}
                      <span className="cell-note">
                        {formatCount(column.non_empty)} of {formatCount(preview.n_rows)} filled
                      </span>
                    </th>
                    <td className="samples">{column.sample_values.slice(0, 3).join(", ")}</td>
                    <td>{column.suggested_attribute ? titleOf(column.suggested_attribute) : <span className="muted">Not mapped</span>}</td>
                    <td className="num">{column.suggested_attribute ? column.score.toFixed(2) : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
