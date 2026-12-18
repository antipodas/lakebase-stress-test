import { useEffect, useState } from 'react';
import { NavLink, Route, Routes, useLocation } from 'react-router-dom';
import {
  IconOverview,
  IconSchema,
  IconBuilder,
  IconRun,
  IconMetrics,
  IconResults,
  IconQuery,
  IconOps,
  IconSun,
  IconMoon,
} from './components/icons';
import { useDataSource } from './lib/hooks';
import Overview from './pages/Overview';
import SchemaDataset from './pages/SchemaDataset';
import WorkloadBuilder from './pages/WorkloadBuilder';
import RunTest from './pages/RunTest';
import LiveMetrics from './pages/LiveMetrics';
import Results from './pages/Results';
import QueryExplorer from './pages/QueryExplorer';
import Operations from './pages/Operations';
import { RunConfigProvider } from './lib/runConfig';
import ErrorBoundary from './components/ErrorBoundary';

type Theme = 'light' | 'dark' | 'system';

const NAV = [
  { to: '/', label: 'Overview', icon: IconOverview, title: 'Overview', crumb: 'Lab status' },
  { to: '/schema', label: 'Schema & Dataset', icon: IconSchema, title: 'Schema & Dataset', crumb: 'Data architecture' },
  { to: '/builder', label: 'Workload Builder', icon: IconBuilder, title: 'Workload Builder', crumb: 'Configure a test' },
  { to: '/run', label: 'Run Test', icon: IconRun, title: 'Run Test', crumb: 'Validate & launch' },
  { to: '/live', label: 'Live Metrics', icon: IconMetrics, title: 'Live Metrics', crumb: 'Real-time telemetry' },
  { to: '/results', label: 'Results & Analysis', icon: IconResults, title: 'Results & Analysis', crumb: 'Compare & export' },
  { to: '/queries', label: 'Query Explorer', icon: IconQuery, title: 'Query Explorer', crumb: 'Representative queries' },
  { to: '/operations', label: 'Operations', icon: IconOps, title: 'Operations & Runbook', crumb: 'Resources & runbook' },
];

function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem('rpl-theme') as Theme) || 'system');
  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', theme);
    localStorage.setItem('rpl-theme', theme);
  }, [theme]);
  return [theme, setTheme];
}

function ThemeToggle() {
  const [theme, setTheme] = useTheme();
  const isDark =
    theme === 'dark' || (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
  return (
    <button
      className="theme-toggle"
      onClick={() => setTheme(isDark ? 'light' : 'dark')}
      aria-label="Toggle color theme"
      title={`Theme: ${theme}`}
    >
      {isDark ? <IconSun width={17} height={17} /> : <IconMoon width={17} height={17} />}
    </button>
  );
}

function SourcePill() {
  const source = useDataSource();
  return (
    <span className="source-banner" title={source === 'live' ? 'Connected to the FastAPI backend.' : 'Backend unreachable, showing representative sample data.'}>
      <span className={`dot ${source === 'live' ? 'dot-success' : 'dot-warning'}`} />
      {source === 'live' ? 'Live API' : 'Sample data'}
    </span>
  );
}

// Auto-reload when the backend reports a newer frontend bundle than the one
// this tab is running. Guarantees a redeploy is picked up without a manual
// hard-refresh (the recurring "new UI doesn't appear" problem).
function useAutoUpdate() {
  useEffect(() => {
    let initial: string | null = null;
    let stop = false;
    const check = async () => {
      try {
        const res = await fetch('/api/version', { cache: 'no-store' });
        if (!res.ok) return;
        const { bundle } = (await res.json()) as { bundle: string };
        if (!bundle || bundle === 'unknown') return;
        if (initial === null) {
          initial = bundle;
        } else if (bundle !== initial && !stop) {
          stop = true;
          // A newer bundle is live, reload once to pick it up.
          window.location.reload();
        }
      } catch {
        /* backend unreachable, ignore, try again next tick */
      }
    };
    check();
    const iv = setInterval(check, 20000);
    return () => { stop = true; clearInterval(iv); };
  }, []);
}

export default function App() {
  useAutoUpdate();
  const location = useLocation();
  const active = NAV.find((n) => (n.to === '/' ? location.pathname === '/' : location.pathname.startsWith(n.to))) ?? NAV[0];

  return (
    <RunConfigProvider>
      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark">R</div>
            <div className="brand-text">
              <span className="brand-name">Retail Performance Lab</span>
              <span className="brand-sub">Lakebase Stress</span>
            </div>
          </div>

          <div className="nav-section-label">Workspace</div>
          {NAV.slice(0, 2).map((n) => (
            <NavItem key={n.to} {...n} />
          ))}

          <div className="nav-section-label">Testing</div>
          {NAV.slice(2, 6).map((n) => (
            <NavItem key={n.to} {...n} />
          ))}

          <div className="nav-section-label">Tools</div>
          {NAV.slice(6).map((n) => (
            <NavItem key={n.to} {...n} />
          ))}

          <div className="nav-spacer" />
          <div className="sidebar-footer">
            <SourcePill />
            <div className="tiny muted">retail_stress · pg16 · westus2</div>
          </div>
        </aside>

        <div className="main">
          <header className="topbar">
            <div className="topbar-title">
              <span className="crumb">{active.crumb}</span>
              <h1>{active.title}</h1>
            </div>
            <div className="topbar-right">
              <SourcePill />
              <ThemeToggle />
            </div>
          </header>

          <ErrorBoundary resetKey={location.pathname}>
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/schema" element={<SchemaDataset />} />
              <Route path="/builder" element={<WorkloadBuilder />} />
              <Route path="/run" element={<RunTest />} />
              <Route path="/live" element={<LiveMetrics />} />
              <Route path="/results" element={<Results />} />
              <Route path="/queries" element={<QueryExplorer />} />
              <Route path="/operations" element={<Operations />} />
              <Route path="*" element={<Overview />} />
            </Routes>
          </ErrorBoundary>
        </div>
      </div>
    </RunConfigProvider>
  );
}

function NavItem({ to, label, icon: Icon }: { to: string; label: string; icon: typeof IconOverview }) {
  return (
    <NavLink to={to} end={to === '/'} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
      <Icon className="nav-icon" />
      {label}
    </NavLink>
  );
}
