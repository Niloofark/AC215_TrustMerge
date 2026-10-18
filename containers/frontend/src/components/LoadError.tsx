/** Shown when a request fails: says what did not load and what to check. */
export function LoadError({ what, message }: { what: string; message: string }) {
  return (
    <p className="notice notice-error" role="alert">
      Could not load {what}: {message}. Check that the API is running and reachable at /api.
    </p>
  );
}
