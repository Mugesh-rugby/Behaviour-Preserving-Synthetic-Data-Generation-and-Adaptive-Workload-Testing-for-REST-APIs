export interface Project {
  id: string;
  name: string;
  description: string;
  base_url: string;
  spec_source: string;
  endpoint_count: number;
  schema_count: number;
  dependency_count: number;
  auth_schemes: { name: string; type: string; category: string }[];
  created_at: string;
  analysis?: {
    endpoints: any[];
    schemas: any[];
    dependencies: any[];
    security_schemes: any[];
  };
}

export interface Experiment {
  id: string;
  project_id: string | null;
  name: string;
  status: string;
  strategy: string;
  target_mode: string;
  base_url: string;
  stop_reason: string;
  config: Record<string, any>;
  dataset_summary: Record<string, any>;
  workflow_summary: Record<string, any>;
  fixed_metrics: Record<string, any>;
  adaptive_metrics: Record<string, any>;
  ucb1_history: {
    exploration_c?: number;
    selections?: any[];
    arm_summary?: any[];
  };
  comparison: Record<string, any>;
  intervals?: any[];
  error_message?: string | null;
  created_at: string;
  completed_at?: string | null;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options?.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      message = data.message || data.detail || message;
    } catch {
      // ignore non-json error body
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getDashboard: () => request<any>('/api/v1/dashboard'),
  listProjects: () => request<Project[]>('/api/v1/projects'),
  getProject: (id: string) => request<Project>(`/api/v1/projects/${id}`),
  createProject: (body: any) =>
    request<Project>('/api/v1/projects', { method: 'POST', body: JSON.stringify(body) }),
  generateDataset: (projectId: string, profile: string, seed: number) =>
    request<any>(`/api/v1/projects/${projectId}/synthetic-data`, {
      method: 'POST',
      body: JSON.stringify({ profile, seed }),
    }),
  getWorkflows: (projectId: string) =>
    request<any>(`/api/v1/projects/${projectId}/workflows`, { method: 'POST' }),
  preflight: (body: { project_id: string; base_url: string; target_mode: string }) =>
    request<any>('/api/v1/experiments/preflight', { method: 'POST', body: JSON.stringify(body) }),
  runExperiment: (body: any) =>
    request<Experiment>('/api/v1/experiments/run', { method: 'POST', body: JSON.stringify(body) }),
  stopExperiment: (id: string) =>
    request<any>(`/api/v1/experiments/${id}/stop`, { method: 'POST' }),
  listExperiments: () => request<Experiment[]>('/api/v1/experiments'),
  getExperiment: (id: string) => request<Experiment>(`/api/v1/experiments/${id}`),
  compareExperiments: (a: string, b: string) =>
    request<any>(`/api/v1/experiments/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`),
};

