import { Link, NavLink, Outlet, Route, Routes, useMatch, useSearchParams } from "react-router-dom";
import { ExportPage } from "./pages/ExportPage";
import { JobPage } from "./pages/JobPage";
import { NewJobPage } from "./pages/NewJobPage";
import { ReviewPage } from "./pages/ReviewPage";
import { SourcesPage } from "./pages/SourcesPage";
import { parseThreshold, runPagePath, sourcesPath } from "./utils/routes";

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<SourcesPage />} />
        <Route path="jobs/new" element={<NewJobPage />} />
        <Route path="jobs/:jobId" element={<JobPage />} />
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
      </header>
      <p className="intro">
        TrustMerge merges company records from Forbes, DBpedia and FullContact into one record per company. Values it is confident about are accepted automatically; you review the rest, then export.
      </p>
      <main className="page">
        <nav aria-label="Steps">
          <ol className="steps">
            <li><NavLink className="step" to={sourcesPath(runId, threshold)} end>1. Sources</NavLink></li>
            <StepArrow />
            <li>{runId ? (
              <NavLink className="step" to={runPagePath(runId, "review", threshold)}>2. Review uncertain cases</NavLink>
            ) : <span className="step is-disabled" aria-disabled="true">2. Review uncertain cases</span>}</li>
            <StepArrow />
            <li>{runId ? (
              <NavLink className="step" to={runPagePath(runId, "export", threshold)}>3. Export consolidated data</NavLink>
            ) : <span className="step is-disabled" aria-disabled="true">3. Export consolidated data</span>}</li>
          </ol>
        </nav>
        <Outlet />
      </main>
    </div>
  );
}

function StepArrow() {
  return (
    <li className="step-arrow" aria-hidden="true">
      <svg viewBox="0 0 30 16"><path d="M1 8h26M21 2l6 6-6 6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
    </li>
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
