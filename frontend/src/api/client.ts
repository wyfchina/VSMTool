import type {
  AlternativeDetail,
  CompareResponse,
  FieldEvidenceDTO,
  FieldImportResponseDTO,
  FlowDiagnosticsDTO,
  FlowDiagnosticsRequest,
  InputSnapshotDetail,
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
  SimJob,
  SimulationConfig,
  SimulationRun,
  VerificationChecklistDTO,
  Vsm4DiagramModel,
  Vsm4DiagramOut,
  VsmGraphDTO,
  VsmKpiResult,
  WipSweepApplyRequest,
  WipSweepJobDTO,
  WipSweepRequest,
} from '../types/vsm';

const BASE = '/api';

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function parseErrorMessage(resp: Response): Promise<string> {
  const text = await resp.text();
  if (!text) return `请求失败（HTTP ${resp.status}）`;
  try {
    const parsed = JSON.parse(text) as { detail?: unknown };
    if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
      return parsed.detail;
    }
    if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
      const items = parsed.detail
        .slice(0, 3)
        .map((err: { loc?: unknown[]; msg?: string }) => {
          const loc = Array.isArray(err.loc) ? err.loc.slice(1).join('.') : '';
          return loc ? `${loc}: ${err.msg ?? '参数无效'}` : (err.msg ?? '参数无效');
        });
      return `参数校验失败：${items.join('；')}`;
    }
  } catch {
    // 非 JSON 响应则退回原文本
  }
  return text;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE}${url}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  if (!resp.ok) {
    throw new ApiError(await parseErrorMessage(resp), resp.status);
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
      /** #34：为 true 时把新的默认日有效工时同步到该项目下所有已有方案 */
      sync_alternatives?: boolean;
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
      throw new ApiError(await parseErrorMessage(resp), resp.status);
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

  deleteShiftCalendar: (calId: string, cascade = false) =>
    request<void>(`/shift-calendars/${calId}${cascade ? '?cascade=true' : ''}`, {
      method: 'DELETE',
    }),

  createProduct: (
    projectId: string,
    payload: { name: string; sku_code: string; daily_demand: number; mix_ratio: number },
  ) =>
    request<ProductDTO>(`/projects/${projectId}/products`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteProduct: (productId: string, cascade = false) =>
    request<void>(`/products/${productId}${cascade ? '?cascade=true' : ''}`, {
      method: 'DELETE',
    }),

  updateProduct: (
    productId: string,
    payload: { name?: string; sku_code?: string; daily_demand?: number; mix_ratio?: number },
    cascade = false,
  ) =>
    request<ProductDTO>(`/products/${productId}${cascade ? '?cascade=true' : ''}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  simulateAlternative: (altId: string, config: SimulationConfig) =>
    request<SimulationRun>(`/alternatives/${altId}/simulate`, {
      method: 'POST',
      body: JSON.stringify(config),
    }),

  startAsyncSimulation: (altId: string, config: SimulationConfig) =>
    request<SimJob>(`/alternatives/${altId}/simulate/async`, {
      method: 'POST',
      body: JSON.stringify(config),
    }),

  getSimulationJob: (jobId: string) => request<SimJob>(`/simulations/jobs/${jobId}`),

  cancelSimulationJob: (jobId: string) =>
    request<SimJob>(`/simulations/jobs/${jobId}/cancel`, { method: 'POST' }),

  listSimulations: (altId: string) =>
    request<SimulationRun[]>(`/alternatives/${altId}/simulations`),

  deleteSimulation: (runId: string) =>
    request<void>(`/simulations/${runId}`, { method: 'DELETE' }),

  // B 档可追溯性：查看结果当时的输入快照 / 按当时输入重跑
  getInputSnapshot: (snapshotId: string) =>
    request<InputSnapshotDetail>(`/input-snapshots/${snapshotId}`),

  rerunSimulation: (runId: string) =>
    request<SimulationRun>(`/simulations/${runId}/rerun`, { method: 'POST' }),

  rerunResilience: (scenarioId: string) =>
    request<ResilienceScenarioOut>(`/resilience/${scenarioId}/rerun`, { method: 'POST' }),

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

  // 现场采集 PWA 导入、证据与待核实清单
  importFieldCapture: async (file: File, projectId?: string): Promise<FieldImportResponseDTO> => {
    const form = new FormData();
    form.append('file', file);
    const qs = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
    const resp = await fetch(`${BASE}/field-capture/import${qs}`, {
      method: 'POST',
      body: form,
    });
    if (!resp.ok) {
      throw new ApiError(await parseErrorMessage(resp), resp.status);
    }
    return (await resp.json()) as FieldImportResponseDTO;
  },

  listEvidence: (altId: string) =>
    request<FieldEvidenceDTO[]>(`/alternatives/${altId}/evidence`),

  deleteEvidence: (evidenceId: string) =>
    request<void>(`/evidence/${evidenceId}`, { method: 'DELETE' }),

  getVerificationChecklist: (altId: string) =>
    request<VerificationChecklistDTO>(`/alternatives/${altId}/verification-checklist`),

  exportVerificationXlsxUrl: (altId: string) =>
    `${BASE}/alternatives/${altId}/verification-checklist/xlsx`,

  // 工厂物理学 V1.1：流动诊断（静态 T0/rb/W0 + 同边界仿真 WIP/CT + 适用性门禁）
  fetchFlowDiagnostics: (altId: string, payload: FlowDiagnosticsRequest = {}) =>
    request<FlowDiagnosticsDTO>(`/alternatives/${altId}/flow-diagnostics`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // 工厂物理学 V1.3 T3.2/T3.3：WIP 控投（CONWIP）扫描实验（异步作业 + 一键建方案）
  startWipSweepJob: (altId: string, payload: WipSweepRequest) =>
    request<WipSweepJobDTO>(`/alternatives/${altId}/wip-sweep/jobs`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getWipSweepJob: (jobId: string) => request<WipSweepJobDTO>(`/wip-sweep-jobs/${jobId}`),

  cancelWipSweepJob: (jobId: string) =>
    request<WipSweepJobDTO>(`/wip-sweep-jobs/${jobId}/cancel`, { method: 'POST' }),

  applyWipSweepCandidate: (altId: string, payload: WipSweepApplyRequest) =>
    request<AlternativeDetail>(`/alternatives/${altId}/wip-sweep/apply-candidate`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
