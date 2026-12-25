import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  Database,
  FileText,
  FolderKanban,
  Gauge,
  GitBranch,
  LayoutDashboard,
  Play,
  Square,
  Workflow,
  RefreshCw,
} from 'lucide-react';
import { PlotlyChart } from './components/PlotlyChart';
import { api, Experiment, Project } from './services/api';

type PageKey =
  | 'dashboard'
  | 'projects'
  | 'analysis'
  | 'datasets'
  | 'workflows'
  | 'workload'
  | 'monitoring'
  | 'results'
  | 'reports';

const NAV_ITEMS: { key: PageKey; label: string; icon: any }[] = [
  { key: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { key: 'projects', label: 'API Projects', icon: FolderKanban },
  { key: 'analysis', label: 'API Analysis', icon: GitBranch },
  { key: 'datasets', label: 'Synthetic Data', icon: Database },
  { key: 'workflows', label: 'Behaviour Sim', icon: Workflow },
  { key: 'workload', label: 'Workload Testing', icon: Gauge },
  { key: 'monitoring', label: 'Live Monitoring', icon: Activity },
  { key: 'results', label: 'Experiment Results', icon: BarChart3 },
  { key: 'reports', label: 'Reports', icon: FileText },
];

function StatCard({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return (
    <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4 transition-colors hover:border-zinc-700">
      <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">{label}</div>
      <div className="mt-1.5 text-2xl font-semibold tracking-tight text-zinc-100">{value}</div>
      {sub && <div className="mt-1 text-xs text-zinc-500">{sub}</div>}
    </div>
  );
}

export default function App() {
  const [page, setPage] = useState<PageKey>('dashboard');
  const [dashboard, setDashboard] = useState<any>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>('');
  const [selectedProject, setSelectedProject] = useState<Project | null>(null);
  const [datasetPreview, setDatasetPreview] = useState<any>(null);
  const [workflowPlan, setWorkflowPlan] = useState<any>(null);
  const [experiments, setExperiments] = useState<Experiment[]>([]);
  const [selectedExperiment, setSelectedExperiment] = useState<Experiment | null>(null);
  const [liveIntervals, setLiveIntervals] = useState<any[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [activeExpId, setActiveExpId] = useState<string | null>(null);
  const [preflightResult, setPreflightResult] = useState<any>(null);
  const [comparisonResult, setComparisonResult] = useState<any>(null);
  const [compareA, setCompareA] = useState<string>('');
  const [compareB, setCompareB] = useState<string>('');
  const [statusMessage, setStatusMessage] = useState<string>('');
  const [errorMessage, setErrorMessage] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);

  // Create project form
  const [projName, setProjName] = useState('E-Commerce REST API');
  const [projBaseUrl, setProjBaseUrl] = useState('http://test');
  const [projSource, setProjSource] = useState<'sample_ecommerce' | 'url'>('sample_ecommerce');
  const [projSpecUrl, setProjSpecUrl] = useState('');

  // Dataset form
  const [dsProfile, setDsProfile] = useState<'small' | 'medium' | 'large'>('small');
  const [dsSeed, setDsSeed] = useState(42);

  // Workload form
  const [expName, setExpName] = useState('Fixed vs Adaptive UCB1 Run');
  const [strategy, setStrategy] = useState<'fixed_vs_adaptive' | 'adaptive' | 'fixed'>('fixed_vs_adaptive');
  const [targetMode, setTargetMode] = useState<'demo_reference_api' | 'external_api'>('demo_reference_api');
  const [expBaseUrl, setExpBaseUrl] = useState('http://test');
  const [wlProfile, setWlProfile] = useState<'baseline' | 'low' | 'medium' | 'high' | 'custom'>('low');
  const [virtualUsers, setVirtualUsers] = useState(2);
  const [maxConcurrency, setMaxConcurrency] = useState(3);
  const [maxIntervals, setMaxIntervals] = useState(6);
  const [maxRps, setMaxRps] = useState(30);
  const [durationSec, setDurationSec] = useState(30);
  const [authorized, setAuthorized] = useState(false);
  const [allowDestructive, setAllowDestructive] = useState(false);
  const [apiKey, setApiKey] = useState('');

  const refreshAll = useCallback(async () => {
    try {
      const [dash, projs, exps] = await Promise.all([
        api.getDashboard(),
        api.listProjects(),
        api.listExperiments(),
      ]);
      setDashboard(dash);
      setProjects(projs);
      setExperiments(exps);
      if (projs.length > 0 && !selectedProjectId) {
        setSelectedProjectId(projs[0].id);
      }
      if (exps.length > 0 && !selectedExperiment) {
        const detail = await api.getExperiment(exps[0].id);
        setSelectedExperiment(detail);
        setLiveIntervals(detail.intervals || []);
      }
    } catch (err: any) {
      setErrorMessage(err.message || 'Failed to reach FastAPI backend.');
    }
  }, [selectedProjectId, selectedExperiment]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (!selectedProjectId) return;
    api.getProject(selectedProjectId).then(setSelectedProject).catch(() => {});
  }, [selectedProjectId]);

  // WebSocket live monitoring
  useEffect(() => {
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const wsUrl = `${protocol}://${window.location.host}/ws/monitoring`;
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => setWsConnected(true);
    ws.onclose = () => setWsConnected(false);
    ws.onerror = () => setWsConnected(false);
    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'interval_update' && msg.interval) {
          setLiveIntervals((prev) => [...prev, { strategy: msg.strategy, ...msg.interval }]);
        } else if (msg.type === 'experiment_status') {
          setStatusMessage(`Experiment ${msg.experiment_id}: ${msg.status}${msg.stop_reason ? ` (${msg.stop_reason})` : ''}`);
          if (msg.status !== 'running') {
            setActiveExpId(null);
            refreshAll();
            if (msg.experiment_id) {
              api.getExperiment(msg.experiment_id).then((exp) => {
                setSelectedExperiment(exp);
                setLiveIntervals(exp.intervals || []);
              });
            }
          }
        }
      } catch {
        // ignore malformed message
      }
    };
    return () => {
      ws.close();
    };
  }, [refreshAll]);

  const handleCreateProject = async () => {
    setBusy(true);
    setErrorMessage('');
    try {
      const created = await api.createProject({
        name: projName,
        base_url: projBaseUrl,
        source_type: projSource,
        spec_url: projSource === 'url' ? projSpecUrl : undefined,
      });
      setStatusMessage(`Created project "${created.name}" (${created.endpoint_count} endpoints).`);
      setSelectedProjectId(created.id);
      setSelectedProject(await api.getProject(created.id));
      await refreshAll();
      setPage('analysis');
    } catch (err: any) {
      setErrorMessage(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateDataset = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorMessage('');
    try {
      const preview = await api.generateDataset(selectedProjectId, dsProfile, dsSeed);
      setDatasetPreview(preview);
      setStatusMessage(`Generated synthetic dataset (${dsProfile}, seed=${dsSeed}).`);
    } catch (err: any) {
      setErrorMessage(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleLoadWorkflows = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setErrorMessage('');
    try {
      const plan = await api.getWorkflows(selectedProjectId);
      setWorkflowPlan(plan);
    } catch (err: any) {
      setErrorMessage(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handlePreflight = async () => {
    if (!selectedProjectId) {
      setErrorMessage('Create or select an API project first.');
      return;
    }
    setBusy(true);
    setErrorMessage('');
    try {
      const res = await api.preflight({
        project_id: selectedProjectId,
        base_url: expBaseUrl,
        target_mode: targetMode,
      });
      setPreflightResult(res);
    } catch (err: any) {
      setErrorMessage(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleStartExperiment = async () => {
    setBusy(true);
    setErrorMessage('');
    setLiveIntervals([]);
    try {
      const exp = await api.runExperiment({
        project_id: selectedProjectId || null,
        name: expName,
        strategy,
        target_mode: targetMode,
        base_url: expBaseUrl,
        profile: wlProfile,
        dataset_profile: dsProfile,
        seed: dsSeed,
        virtual_users: virtualUsers,
        max_concurrency: maxConcurrency,
        max_intervals: maxIntervals,
        max_rps: maxRps,
        duration_seconds: durationSec,
        authorized,
        allow_destructive: allowDestructive,
        api_key: apiKey || null,
        run_async: true,
      });
      setActiveExpId(exp.id);
      setSelectedExperiment(exp);
      setStatusMessage(`Started experiment ${exp.id}...`);
      setPage('monitoring');
    } catch (err: any) {
      setErrorMessage(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleStopExperiment = async () => {
    if (!activeExpId) return;
    await api.stopExperiment(activeExpId);
    setStatusMessage(`Stop requested for ${activeExpId}.`);
  };

  const handleCompare = async () => {
    if (!compareA || !compareB) return;
    try {
      setComparisonResult(await api.compareExperiments(compareA, compareB));
    } catch (err: any) {
      setErrorMessage(err.message);
    }
  };

  const adaptiveIntervals = liveIntervals.filter((i) => i.strategy === 'adaptive_ucb1');
  const fixedIntervals = liveIntervals.filter((i) => i.strategy === 'fixed');
  const armCounts = (selectedExperiment?.ucb1_history?.arm_summary || []).map((a: any) => a);

  return (
    <div className="flex min-h-screen bg-[#0b0b0d] text-zinc-100">
      {/* Sidebar */}
      <aside className="flex w-56 shrink-0 flex-col border-r border-zinc-800/90 bg-[#0e0e11] px-3 py-4">
        <div className="mb-5 border-b border-zinc-800/80 px-2 pb-4">
          <div className="text-sm font-semibold tracking-tight text-zinc-100">API Research Platform</div>
          <div className="mt-0.5 text-[11px] text-zinc-500">Synthetic Data &amp; Adaptive Load</div>
        </div>
        <nav className="flex-1 space-y-0.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = page === item.key;
            return (
              <button
                key={item.key}
                onClick={() => setPage(item.key)}
                className={`flex w-full items-center gap-2.5 rounded-md border px-2.5 py-2 text-[13px] transition-colors ${
                  active
                    ? 'border-zinc-700/80 bg-zinc-800/80 font-medium text-sky-400'
                    : 'border-transparent text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100'
                }`}
              >
                <Icon className={`h-4 w-4 shrink-0 ${active ? 'text-sky-400' : 'text-zinc-500'}`} />
                {item.label}
              </button>
            );
          })}
        </nav>
        <div className="mt-6 rounded-lg border border-zinc-800/90 bg-[#141417] p-3 text-xs">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${wsConnected ? 'bg-emerald-500' : 'bg-rose-500'}`} />
            <span className="text-zinc-300">Live WS: {wsConnected ? 'Connected' : 'Disconnected'}</span>
          </div>
          {activeExpId && (
            <button
              onClick={handleStopExperiment}
              className="mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-md border border-rose-500/40 bg-rose-600/20 px-2.5 py-1.5 text-xs font-medium text-rose-300 transition-colors hover:bg-rose-600/30"
            >
              <Square className="h-3 w-3" /> Stop {activeExpId}
            </button>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-y-auto bg-[#0b0b0d] px-6 py-5">
        <header className="mb-5 flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/90 pb-4">
          <div>
            <h1 className="text-lg font-semibold tracking-tight text-zinc-100">
              {NAV_ITEMS.find((n) => n.key === page)?.label}
            </h1>
            <p className="mt-0.5 text-xs text-zinc-500">
              Behaviour-Preserving Synthetic Data Generation and Adaptive Workload Testing for REST APIs
            </p>
          </div>
          <button
            onClick={refreshAll}
            className="flex items-center gap-1.5 rounded-md border border-zinc-800 bg-[#141417] px-3 py-1.5 text-xs font-medium text-zinc-200 transition-colors hover:border-zinc-700 hover:bg-zinc-800/70"
          >
            <RefreshCw className="h-3.5 w-3.5 text-zinc-400" /> Refresh
          </button>
        </header>

        {errorMessage && (
          <div className="mb-4 rounded-md border border-rose-500/30 bg-rose-950/30 px-3.5 py-2.5 text-xs text-rose-300">
            {errorMessage}
          </div>
        )}
        {statusMessage && (
          <div className="mb-4 rounded-md border border-sky-500/30 bg-sky-950/25 px-3.5 py-2.5 text-xs text-sky-300">
            {statusMessage}
          </div>
        )}

        {/* PAGE 1: Dashboard */}
        {page === 'dashboard' && (
          <div className="space-y-6">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <StatCard label="API Projects" value={dashboard?.total_projects ?? 0} sub={`${dashboard?.total_endpoints ?? 0} endpoints total`} />
              <StatCard label="Experiments" value={dashboard?.total_experiments ?? 0} sub={`${dashboard?.completed_experiments ?? 0} completed`} />
              <StatCard
                label="Latest P95 / P99"
                value={`${Number(dashboard?.latest_performance?.p95_response_time_ms ?? 0).toFixed(1)} ms`}
                sub={`P99: ${Number(dashboard?.latest_performance?.p99_response_time_ms ?? 0).toFixed(1)} ms`}
              />
              <StatCard
                label="Workflow Completion"
                value={`${(Number(dashboard?.latest_workflows?.completion_rate ?? 0) * 100).toFixed(1)}%`}
                sub={`${dashboard?.latest_workflows?.abandoned_workflows ?? 0} abandoned · ${dashboard?.latest_workflows?.failed_workflows ?? 0} failed`}
              />
            </div>

            <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
              <h2 className="mb-3 text-sm font-semibold text-zinc-100">Recent Experiments</h2>
              {(dashboard?.recent_runs || []).length === 0 ? (
                <p className="text-xs text-zinc-500">No experiments recorded yet. Create an API project and run a workload test.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-zinc-800 text-[11px] uppercase tracking-wider text-zinc-500">
                      <tr>
                        <th className="py-2.5 font-medium">Experiment</th>
                        <th className="py-2.5 font-medium">Mode</th>
                        <th className="py-2.5 font-medium">Status</th>
                        <th className="py-2.5 font-medium">Adaptive Req/s</th>
                        <th className="py-2.5 font-medium">Adaptive P95</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-800/60">
                      {dashboard.recent_runs.map((run: Experiment) => (
                        <tr key={run.id} className="transition-colors hover:bg-zinc-800/35">
                          <td className="py-2.5 font-medium text-sky-400">
                            <button
                              onClick={async () => {
                                const detail = await api.getExperiment(run.id);
                                setSelectedExperiment(detail);
                                setLiveIntervals(detail.intervals || []);
                                setPage('results');
                              }}
                              className="hover:underline"
                            >
                              {run.name} ({run.id})
                            </button>
                          </td>
                          <td className="py-2.5 text-zinc-300">{run.target_mode}</td>
                          <td className="py-2.5 text-zinc-200">{run.status}</td>
                          <td className="py-2.5 font-mono text-zinc-200">{Number(run.adaptive_metrics?.throughput_rps ?? 0).toFixed(2)}</td>
                          <td className="py-2.5 font-mono text-zinc-200">{Number(run.adaptive_metrics?.p95_response_time_ms ?? 0).toFixed(2)} ms</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}

        {/* PAGE 2: API Projects */}
        {page === 'projects' && (
          <div className="grid gap-5 lg:grid-cols-2">
            <div className="space-y-4 rounded-lg border border-zinc-800/90 bg-[#141417] p-5">
              <h2 className="text-sm font-semibold text-zinc-100">Create API Testing Project</h2>
              <label className="block text-xs text-zinc-400">
                Project Name
                <input value={projName} onChange={(e) => setProjName(e.target.value)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus:border-sky-500 focus:outline-none" />
              </label>
              <label className="block text-xs text-zinc-400">
                Specification Source
                <select value={projSource} onChange={(e) => setProjSource(e.target.value as any)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="sample_ecommerce">Sample E-Commerce OpenAPI (YAML)</option>
                  <option value="url">Import OpenAPI URL</option>
                </select>
              </label>
              {projSource === 'url' && (
                <label className="block text-xs text-zinc-400">
                  OpenAPI Specification URL
                  <input value={projSpecUrl} onChange={(e) => setProjSpecUrl(e.target.value)} placeholder="https://example.com/openapi.yaml" className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus:border-sky-500 focus:outline-none" />
                </label>
              )}
              <label className="block text-xs text-zinc-400">
                Default Target Base URL
                <input value={projBaseUrl} onChange={(e) => setProjBaseUrl(e.target.value)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus:border-sky-500 focus:outline-none" />
              </label>
              <button disabled={busy} onClick={handleCreateProject} className="rounded-md bg-sky-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-sky-500 disabled:opacity-50">
                {busy ? 'Analysing...' : 'Create & Analyse Project'}
              </button>
            </div>
            <div className="space-y-3 rounded-lg border border-zinc-800/90 bg-[#141417] p-5">
              <h2 className="text-sm font-semibold text-zinc-100">Saved Projects ({projects.length})</h2>
              {projects.length === 0 ? (
                <p className="text-xs text-zinc-500">No projects saved yet.</p>
              ) : (
                projects.map((p) => (
                  <div
                    key={p.id}
                    onClick={() => setSelectedProjectId(p.id)}
                    className={`cursor-pointer rounded-md border p-3 text-xs transition-colors ${
                      selectedProjectId === p.id ? 'border-sky-500/60 bg-sky-950/20' : 'border-zinc-800 bg-[#0e0e11] hover:border-zinc-700'
                    }`}
                  >
                    <div className="font-semibold text-zinc-100">{p.name}</div>
                    <div className="mt-0.5 text-zinc-400">{p.endpoint_count} endpoints · {p.schema_count} schemas · {p.dependency_count} dependencies</div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* PAGE 3: API Analysis */}
        {page === 'analysis' && (
          <div className="space-y-4">
            {!selectedProject ? (
              <p className="text-xs text-zinc-500">Select or create a project first.</p>
            ) : (
              <>
                <div className="grid gap-4 sm:grid-cols-3">
                  <StatCard label="Endpoints" value={selectedProject.endpoint_count} />
                  <StatCard label="Schemas" value={selectedProject.schema_count} />
                  <StatCard label="Dependencies" value={selectedProject.dependency_count} />
                </div>
                <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
                  <h2 className="mb-3 text-sm font-semibold text-zinc-100">Discovered Endpoints</h2>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-zinc-800 text-[11px] uppercase tracking-wider text-zinc-500">
                        <tr><th className="py-2.5 font-medium">Method</th><th className="py-2.5 font-medium">Path</th><th className="py-2.5 font-medium">Operation Kind</th><th className="py-2.5 font-medium">Auth</th></tr>
                      </thead>
                      <tbody className="divide-y divide-zinc-800/60">
                        {(selectedProject.analysis?.endpoints || []).map((ep: any) => (
                          <tr key={ep.operation_key} className="transition-colors hover:bg-zinc-800/35">
                            <td className="py-2.5 font-mono font-semibold text-teal-400">{ep.method}</td>
                            <td className="py-2.5 font-mono text-zinc-200">{ep.path}</td>
                            <td className="py-2.5 text-zinc-400">{ep.operation_kind}</td>
                            <td className="py-2.5 text-zinc-400">{ep.security?.auth_required ? 'Required' : 'Public'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {/* PAGE 4: Synthetic Data */}
        {page === 'datasets' && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-end gap-3 rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
              <label className="text-xs text-zinc-400">
                Profile
                <select value={dsProfile} onChange={(e) => setDsProfile(e.target.value as any)} className="mt-1.5 block rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-1.5 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="small">small</option>
                  <option value="medium">medium</option>
                  <option value="large">large</option>
                </select>
              </label>
              <label className="text-xs text-zinc-400">
                Seed
                <input type="number" value={dsSeed} onChange={(e) => setDsSeed(Number(e.target.value))} className="mt-1.5 block w-28 rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-1.5 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" />
              </label>
              <button disabled={busy || !selectedProjectId} onClick={handleGenerateDataset} className="rounded-md bg-sky-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-sky-500 disabled:opacity-50">
                Generate Synthetic Preview
              </button>
            </div>
            {datasetPreview && (
              <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4 text-xs">
                <div className="mb-3 font-semibold text-zinc-100">
                  Rows: {JSON.stringify(datasetPreview.row_counts)} · FK Errors: {datasetPreview.referential_integrity_errors?.length ?? 0}
                </div>
                <pre className="max-h-96 overflow-auto rounded-md border border-zinc-800/80 bg-[#0b0b0d] p-3 font-mono text-[11px] text-zinc-300">
                  {JSON.stringify(datasetPreview.preview, null, 2)}
                </pre>
              </div>
            )}
          </div>
        )}

        {/* PAGE 5: Behaviour Simulation */}
        {page === 'workflows' && (
          <div className="space-y-4">
            <button disabled={busy || !selectedProjectId} onClick={handleLoadWorkflows} className="rounded-md bg-sky-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-sky-500 disabled:opacity-50">
              Build Persona Workflow Plan
            </button>
            {workflowPlan && (
              <div className="grid gap-4 md:grid-cols-2">
                {workflowPlan.personas.map((p: any) => (
                  <div key={p.name} className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4 text-xs">
                    <div className="font-semibold text-teal-400">{p.name}</div>
                    <div className="mt-1 text-zinc-400">Abandon after: {p.abandon_after_state || 'none'}</div>
                    <div className="mt-2 rounded border border-zinc-800/80 bg-[#0b0b0d] p-2 font-mono text-[11px] text-zinc-200">
                      {(p.planned_steps || []).join(' → ') || 'No matching steps'}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* PAGE 6: Workload Testing */}
        {page === 'workload' && (
          <div className="max-w-3xl space-y-4 rounded-lg border border-zinc-800/90 bg-[#141417] p-5 text-xs">
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="text-zinc-400">
                Experiment Name
                <input value={expName} onChange={(e) => setExpName(e.target.value)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" />
              </label>
              <label className="text-zinc-400">
                Strategy
                <select value={strategy} onChange={(e) => setStrategy(e.target.value as any)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="fixed_vs_adaptive">Fixed vs Adaptive UCB1</option>
                  <option value="adaptive">Adaptive UCB1 Only</option>
                  <option value="fixed">Fixed Baseline Only</option>
                </select>
              </label>
              <label className="text-zinc-400">
                Target Mode
                <select value={targetMode} onChange={(e) => setTargetMode(e.target.value as any)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="demo_reference_api">Built-in Demo Reference API</option>
                  <option value="external_api">External Authorised API</option>
                </select>
              </label>
              <label className="text-zinc-400">
                Target Base URL
                <input value={expBaseUrl} onChange={(e) => setExpBaseUrl(e.target.value)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" />
              </label>
              <label className="text-zinc-400">
                Profile
                <select value={wlProfile} onChange={(e) => setWlProfile(e.target.value as any)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="baseline">baseline</option>
                  <option value="low">low</option>
                  <option value="medium">medium</option>
                  <option value="high">high</option>
                  <option value="custom">custom</option>
                </select>
              </label>
              <label className="text-zinc-400">
                API Key (session only, never stored)
                <input type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" />
              </label>
              <label className="text-zinc-400">Virtual Users (1–20)<input type="number" min={1} max={20} value={virtualUsers} onChange={(e) => setVirtualUsers(Number(e.target.value))} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" /></label>
              <label className="text-zinc-400">Max Concurrency (1–10)<input type="number" min={1} max={10} value={maxConcurrency} onChange={(e) => setMaxConcurrency(Number(e.target.value))} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" /></label>
              <label className="text-zinc-400">Max Intervals<input type="number" min={1} max={30} value={maxIntervals} onChange={(e) => setMaxIntervals(Number(e.target.value))} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" /></label>
              <label className="text-zinc-400">Max RPS (1–50)<input type="number" min={1} max={50} value={maxRps} onChange={(e) => setMaxRps(Number(e.target.value))} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" /></label>
              <label className="text-zinc-400">Duration Limit (s)<input type="number" min={1} max={300} value={durationSec} onChange={(e) => setDurationSec(Number(e.target.value))} className="mt-1.5 w-full rounded-md border border-zinc-800 bg-[#0b0b0d] px-3 py-2 text-sm text-zinc-100 focus:border-sky-500 focus:outline-none" /></label>
            </div>
            <label className="flex items-center gap-2 text-zinc-300">
              <input type="checkbox" checked={authorized} onChange={(e) => setAuthorized(e.target.checked)} className="rounded border-zinc-700 bg-[#0b0b0d] text-sky-500 focus:ring-sky-500" />
              I confirm I am authorised to test the configured target API.
            </label>
            <label className="flex items-center gap-2 text-zinc-300">
              <input type="checkbox" checked={allowDestructive} onChange={(e) => setAllowDestructive(e.target.checked)} className="rounded border-zinc-700 bg-[#0b0b0d] text-sky-500 focus:ring-sky-500" />
              Allow destructive DELETE requests (off by default).
            </label>
            <div className="flex gap-3 pt-1">
              <button onClick={handlePreflight} disabled={busy} className="rounded-md border border-zinc-700 bg-zinc-800/80 px-4 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-zinc-700/80">
                Run Preflight Check
              </button>
              <button onClick={handleStartExperiment} disabled={busy} className="flex items-center gap-1.5 rounded-md bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-emerald-500 disabled:opacity-50">
                <Play className="h-4 w-4" /> Start Experiment
              </button>
            </div>
            {preflightResult && (
              <div className={`rounded-md border p-3 ${preflightResult.ok ? 'border-emerald-500/30 bg-emerald-950/25 text-emerald-300' : 'border-rose-500/30 bg-rose-950/25 text-rose-300'}`}>
                {preflightResult.message}
              </div>
            )}
          </div>
        )}

        {/* PAGE 7: Live Monitoring */}
        {page === 'monitoring' && (
          <div className="space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
                <h3 className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">Latency Over Intervals (ms)</h3>
                <PlotlyChart
                  data={[
                    { x: adaptiveIntervals.map((i) => i.interval_index), y: adaptiveIntervals.map((i) => i.avg_response_time_ms), name: 'Adaptive Mean', type: 'scatter', mode: 'lines+markers' },
                    { x: adaptiveIntervals.map((i) => i.interval_index), y: adaptiveIntervals.map((i) => i.p95_response_time_ms), name: 'Adaptive P95', type: 'scatter', mode: 'lines+markers' },
                    { x: adaptiveIntervals.map((i) => i.interval_index), y: adaptiveIntervals.map((i) => i.p99_response_time_ms), name: 'Adaptive P99', type: 'scatter', mode: 'lines+markers' },
                  ]}
                  layout={{ yaxis: { title: 'ms' }, xaxis: { title: 'Interval' } }}
                />
              </div>
              <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
                <h3 className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">Throughput (req/s) &amp; Error Rate</h3>
                <PlotlyChart
                  data={[
                    { x: fixedIntervals.map((i) => i.interval_index), y: fixedIntervals.map((i) => i.throughput_rps), name: 'Fixed RPS', type: 'scatter', mode: 'lines+markers' },
                    { x: adaptiveIntervals.map((i) => i.interval_index), y: adaptiveIntervals.map((i) => i.throughput_rps), name: 'Adaptive RPS', type: 'scatter', mode: 'lines+markers' },
                  ]}
                  layout={{ yaxis: { title: 'req/s' }, xaxis: { title: 'Interval' } }}
                />
              </div>
            </div>
            <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
              <h3 className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">Adaptive Reward Progression</h3>
              <PlotlyChart
                data={[
                  { x: adaptiveIntervals.map((i) => `Int ${i.interval_index} (${i.arm_id})`), y: adaptiveIntervals.map((i) => i.reward), name: 'Reward', type: 'bar' },
                ]}
                layout={{ yaxis: { title: 'Reward [0..1]', range: [0, 1] } }}
              />
            </div>
          </div>
        )}

        {/* PAGE 8: Experiment Results */}
        {page === 'results' && (
          <div className="space-y-4">
            {!selectedExperiment ? (
              <p className="text-xs text-zinc-500">Run an experiment to view results.</p>
            ) : (
              <>
                <div className="grid gap-4 sm:grid-cols-4">
                  <StatCard label="Adaptive Requests" value={selectedExperiment.adaptive_metrics?.total_requests ?? 0} />
                  <StatCard label="Adaptive RPS" value={Number(selectedExperiment.adaptive_metrics?.throughput_rps ?? 0).toFixed(2)} />
                  <StatCard label="Adaptive P95" value={`${Number(selectedExperiment.adaptive_metrics?.p95_response_time_ms ?? 0).toFixed(2)} ms`} />
                  <StatCard label="Error Rate" value={`${(Number(selectedExperiment.adaptive_metrics?.error_rate ?? 0) * 100).toFixed(2)}%`} />
                </div>
                <div className="grid gap-4 lg:grid-cols-2">
                  <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
                    <h3 className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">Fixed vs Adaptive Comparison</h3>
                    <PlotlyChart
                      data={[
                        {
                          x: ['Avg Latency (ms)', 'P95 Latency (ms)', 'P99 Latency (ms)', 'Throughput (req/s)'],
                          y: [
                            selectedExperiment.fixed_metrics?.avg_response_time_ms ?? 0,
                            selectedExperiment.fixed_metrics?.p95_response_time_ms ?? 0,
                            selectedExperiment.fixed_metrics?.p99_response_time_ms ?? 0,
                            selectedExperiment.fixed_metrics?.throughput_rps ?? 0,
                          ],
                          name: 'Fixed Baseline',
                          type: 'bar',
                        },
                        {
                          x: ['Avg Latency (ms)', 'P95 Latency (ms)', 'P99 Latency (ms)', 'Throughput (req/s)'],
                          y: [
                            selectedExperiment.adaptive_metrics?.avg_response_time_ms ?? 0,
                            selectedExperiment.adaptive_metrics?.p95_response_time_ms ?? 0,
                            selectedExperiment.adaptive_metrics?.p99_response_time_ms ?? 0,
                            selectedExperiment.adaptive_metrics?.throughput_rps ?? 0,
                          ],
                          name: 'Adaptive UCB1',
                          type: 'bar',
                        },
                      ]}
                      layout={{ barmode: 'group' }}
                    />
                  </div>
                  <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4">
                    <h3 className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">UCB1 Arm Selection Frequency</h3>
                    <PlotlyChart
                      data={[
                        {
                          x: armCounts.map((a: any) => a.arm_id),
                          y: armCounts.map((a: any) => a.selections),
                          name: 'Selections',
                          type: 'bar',
                        },
                      ]}
                      layout={{ yaxis: { title: 'Count' } }}
                    />
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {/* PAGE 9: Reports */}
        {page === 'reports' && (
          <div className="space-y-4">
            <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4 text-xs">
              <h2 className="mb-3 text-sm font-semibold text-zinc-100">Download Experiment Reports</h2>
              {experiments.map((exp) => (
                <div key={exp.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800/70 py-2.5 last:border-b-0">
                  <div>
                    <span className="font-medium text-zinc-100">{exp.name}</span>
                    <span className="ml-2 font-mono text-zinc-500">({exp.id})</span>
                  </div>
                  <div className="flex gap-2">
                    <a href={`/api/v1/reports/${exp.id}?format=md`} className="rounded-md border border-zinc-700 bg-[#0e0e11] px-2.5 py-1 text-zinc-200 transition-colors hover:border-sky-500/60 hover:text-sky-300">Markdown</a>
                    <a href={`/api/v1/reports/${exp.id}?format=json`} className="rounded-md border border-zinc-700 bg-[#0e0e11] px-2.5 py-1 text-zinc-200 transition-colors hover:border-sky-500/60 hover:text-sky-300">JSON</a>
                    <a href={`/api/v1/reports/${exp.id}?format=csv`} className="rounded-md border border-zinc-700 bg-[#0e0e11] px-2.5 py-1 text-zinc-200 transition-colors hover:border-sky-500/60 hover:text-sky-300">CSV</a>
                  </div>
                </div>
              ))}
            </div>
            <div className="rounded-lg border border-zinc-800/90 bg-[#141417] p-4 text-xs">
              <h2 className="mb-3 text-sm font-semibold text-zinc-100">Compare Two Experiments</h2>
              <div className="flex flex-wrap gap-2">
                <select value={compareA} onChange={(e) => setCompareA(e.target.value)} className="rounded-md border border-zinc-800 bg-[#0b0b0d] px-2.5 py-1.5 text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="">Select A...</option>
                  {experiments.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.id})</option>)}
                </select>
                <select value={compareB} onChange={(e) => setCompareB(e.target.value)} className="rounded-md border border-zinc-800 bg-[#0b0b0d] px-2.5 py-1.5 text-zinc-100 focus:border-sky-500 focus:outline-none">
                  <option value="">Select B...</option>
                  {experiments.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.id})</option>)}
                </select>
                <button onClick={handleCompare} className="rounded-md bg-sky-600 px-3.5 py-1.5 font-medium text-white transition-colors hover:bg-sky-500">Compare</button>
              </div>
              {comparisonResult && (
                <pre className="mt-3 overflow-auto rounded-md border border-zinc-800/80 bg-[#0b0b0d] p-3 font-mono text-[11px] text-zinc-300">
                  {JSON.stringify(comparisonResult.delta_b_minus_a, null, 2)}
                </pre>
              )}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

