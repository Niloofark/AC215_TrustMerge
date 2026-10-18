import { Link, NavLink, Outlet, Route, Routes, useMatch, useSearchParams } from "react-router-dom";
import { ExportPage } from "./pages/ExportPage";
import { ReviewPage } from "./pages/ReviewPage";
import { SourcesPage } from "./pages/SourcesPage";
import { parseThreshold, runPagePath, sourcesPath } from "./utils/routes";

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<SourcesPage />} />
        <Route path="runs/:runId/review" element={<ReviewPage />} />
        <Route path="runs/:runId/export" element={<ExportPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

/** Header and navigation shared by every screen. */
function Layout() {
  const [params] = useSearchParams();
  const runRoute = useMatch("/runs/:runId/*");
  const runId = runRoute?.params.runId ?? params.get("run") ?? undefined;
  const threshold = parseThreshold(params.get("threshold"));

  return (
    <div className="app">
      <header className="topbar">
        <Link to={sourcesPath(runId, threshold)} className="brand">
          <MergeGlyph />
          TrustMerge
        </Link>
        <nav className="tabs" aria-label="Screens">
          <NavLink to={sourcesPath(runId, threshold)} end>
            Sources
          </NavLink>
          {runId ? (
            <>
              <NavLink to={runPagePath(runId, "review", threshold)}>Review</NavLink>
              <NavLink to={runPagePath(runId, "export", threshold)}>Export</NavLink>
            </>
          ) : (
            <>
              <span className="tab-off">Review</span>
              <span className="tab-off">Export</span>
            </>
          )}
        </nav>
        {runId && <span className="topbar-run">Run {runId}</span>}
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  );
}

function NotFound() {
  return (
    <section className="empty">
      <h1>This page does not exist</h1>
      <p>
        <Link to="/">Go to sources</Link> to pick a run.
      </p>
    </section>
  );
}

/** Three source lines merging into one record: the TrustMerge mark. */
function MergeGlyph() {
  return (
    <svg className="brand-glyph" viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="6" />
      <path d="M7 8c7 0 9 8 15 8M7 16h15M7 24c7 0 9-8 15-8" />
      <circle cx="24.5" cy="16" r="2.6" />
    </svg>
  );
}
