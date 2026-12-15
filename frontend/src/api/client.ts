import type {
  AlternativeDetail,
  CompareResponse,
  ProductDTO,
  ProjectDTO,
  ResilienceCompareRequest,
  ResilienceCompareResponse,
  ResilienceRequest,
  ResilienceScenarioOut,
  ShiftCalendarDTO,
  ShiftWindow,
  SimCompareRequest,
  SimCompareResponse,
  SimulationConfig,
  SimulationRun,
  Vsm4DiagramModel,
  Vsm4DiagramOut,
  VsmGraphDTO,
  VsmKpiResult,
} from '../types/vsm';

const BASE = '/api';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE}${url}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(text || `HTTP ${resp.status}`);
  }
  if (resp.status === 204) {
    return undefined as unknown as T;
  }
  return (await resp.json()) as T;
}

export const api = {
  listProjects: () => request<ProjectDTO[]>('/projects'),

  createProject: (payload: {
    name: string;
    description?: string;
    customer_demand_per_day: number;
    available_time_sec_per_day: number;
  }) =>
    request<ProjectDTO>('/projects', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  createSimvsmExampleProject: () =>
    request<ProjectDTO>('/projects/template/simvsm-example', { method: 'POST' }),

  createMultiproductBranchProject: () =>
    request<ProjectDTO>('/projects/template/multiproduct-branch', { method: 'POST' }),

  updateProject: (
    projectId: string,
    payload: {
      name?: string;
      description?: string;
      customer_demand_per_day?: number;
      available_time_sec_per_day?: number;
    },
  ) =>
    request<ProjectDTO>(`/projects/${projectId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  duplicateProject: (projectId: string, name?: string) =>
    request<ProjectDTO>(`/projects/${projectId}/duplicate`, {
      method: 'POST',
      body: JSON.stringify(name ? { name } : {}),
    }),

  exportProjectUrl: (projectId: string) => `${BASE}/projects/${projectId}/export`,

  importProject: (payload: unknown) =>
    request<ProjectDTO>('/projects/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteProject: (projectId: string) =>
    request<void>(`/projects/${projectId}`, { method: 'DELETE' }),

  getAlternative: (altId: string) => request<AlternativeDetail>(`/alternatives/${altId}`),

  createAlternative: (
    projectId: string,
    payload: {
      name: string;
      description?: string;
      is_main?: boolean;
      customer_demand_per_day?: number;
      available_time_sec_per_day?: number;
      graph?: VsmGraphDTO;
    },
  ) =>
    request<AlternativeDetail>(`/projects/${projectId}/alternatives`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAlternative: (
    altId: string,
    payload: {
      name?: string;
      description?: string;
      is_main?: boolean;
      customer_demand_per_day?: number;
      available_time_sec_per_day?: number;
      graph?: VsmGraphDTO;
    },
  ) =>
    request<AlternativeDetail>(`/alternatives/${altId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  cloneAlternative: (altId: string, payload: { name: string; description?: string }) =>
    request<AlternativeDetail>(`/alternatives/${altId}/clone`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteAlternative: (altId: string) =>
    request<void>(`/alternatives/${altId}`, { method: 'DELETE' }),

  calculateKpis: (payload: {
    customer_demand_per_day: number;
    available_time_sec_per_day: number;
    graph: VsmGraphDTO;
    shift_calendars?: Record<string, number>;
    products?: ProductDTO[];
  }) =>
    request<VsmKpiResult>('/kpis/calculate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  compareAlternatives: (projectId: string, baselineId?: string) =>
    request<CompareResponse>(`/projects/${projectId}/compare`, {
      method: 'POST',
      body: JSON.stringify({ baseline_id: baselineId ?? null }),
    }),

  compareSimulations: (projectId: string, payload: SimCompareRequest) =>
    request<SimCompareResponse>(`/projects/${projectId}/compare-simulations`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  exportJsonUrl: (altId: string) => `${BASE}/alternatives/${altId}/export/json`,
  exportExcelUrl: (altId: string) => `${BASE}/alternatives/${altId}/export/excel`,

  importExcel: async (altId: string, file: File): Promise<AlternativeDetail> => {
    const form = new FormData();
    form.append('file', file);
    const resp = await fetch(`${BASE}/alternatives/${altId}/import/excel`, {
      method: 'POST',
      body: form,
    });
    if (!resp.ok) {
      throw new Error(await resp.text());
    }
    return (await resp.json()) as AlternativeDetail;
  },

  // Phase 2: 班次日历、多产品族与离散事件仿真
  createShiftCalendar: (
    projectId: string,
    payload: { name: string; workdays_per_week: number; active_days?: number[]; shifts: ShiftWindow[] },
  ) =>
    request<ShiftCalendarDTO>(`/projects/${projectId}/shift-calendars`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateShiftCalendar: (
    calId: string,
    payload: { name?: string; workdays_per_week?: number; active_days?: number[]; shifts?: ShiftWindow[] },
  ) =>
    request<ShiftCalendarDTO>(`/shift-calendars/${calId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  deleteShiftCalendar: (calId: string) =>
    request<void>(`/shift-calendars/${calId}`, { method: 'DELETE' }),

  createProduct: (
    projectId: string,
    payload: { name: string; sku_code: string; daily_demand: number; mix_ratio: number },
  ) =>
    request<ProductDTO>(`/projects/${projectId}/products`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteProduct: (productId: string) =>
    request<void>(`/products/${productId}`, { method: 'DELETE' }),

  simulateAlternative: (altId: string, config: SimulationConfig) =>
    request<SimulationRun>(`/alternatives/${altId}/simulate`, {
      method: 'POST',
      body: JSON.stringify(config),
    }),

  listSimulations: (altId: string) =>
    request<SimulationRun[]>(`/alternatives/${altId}/simulations`),

  deleteSimulation: (runId: string) =>
    request<void>(`/simulations/${runId}`, { method: 'DELETE' }),

  // Phase 3: VSM 4.0 信息流图与韧性扰动分析
  getVsm4: (altId: string) => request<Vsm4DiagramOut>(`/alternatives/${altId}/vsm4`),

  saveVsm4: (altId: string, model: Vsm4DiagramModel) =>
    request<Vsm4DiagramOut>(`/alternatives/${altId}/vsm4`, {
      method: 'PUT',
      body: JSON.stringify(model),
    }),

  runResilience: (altId: string, payload: ResilienceRequest) =>
    request<ResilienceScenarioOut>(`/alternatives/${altId}/resilience`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  compareResilienceStrategies: (altId: string, payload: ResilienceCompareRequest) =>
    request<ResilienceCompareResponse>(`/alternatives/${altId}/resilience/compare-strategies`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listResilience: (altId: string) =>
    request<ResilienceScenarioOut[]>(`/alternatives/${altId}/resilience`),

  deleteResilience: (scenarioId: string) =>
    request<void>(`/resilience/${scenarioId}`, { method: 'DELETE' }),
};
