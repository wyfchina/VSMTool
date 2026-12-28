import { create } from 'zustand';
import {
  addEdge,
  applyEdgeChanges,
  applyNodeChanges,
  reconnectEdge,
  type Connection,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
} from '@xyflow/react';
import { api, ApiError } from '../api/client';
import { useUiStore } from './useUiStore';
import type {
  AlternativeDetail,
  CompareResponse,
  EdgeRoutingMode,
  FieldEvidenceDTO,
  FlowKind,
  InfoEdgeRoutingPolicy,
  LayoutPreset,
  NodeType,
  ProjectDTO,
  ResilienceCompareRequest,
  ResilienceCompareResponse,
  ResilienceRequest,
  ResilienceScenarioOut,
  ShiftWindow,
  SimCompareResponse,
  SimulationConfig,
  SimulationRun,
  VerificationChecklistDTO,
  Vsm4DiagramModel,
  Vsm4DiagramOut,
  VsmEdgeData,
  VsmGraphDTO,
  VsmGraphMeta,
  VsmKpiResult,
  VsmNodeDTO,
  VsmNodeData,
} from '../types/vsm';
import { autoLayoutVsm, LAYOUT_PRESET_META } from '../utils/layout';
import { EDGE_ROUTING_META, getNodeFallbackSize, MATERIAL_FLOW_KINDS } from '../utils/edgeGeometry';

let kpiDebounceTimer: number | undefined;
let editHistoryTimer: number | undefined;
let editHistoryKey: string | null = null;
let lastKpiErrMsg = '';
let lastKpiErrAt = 0;

interface GraphSnapshot {
  nodes: Node<VsmNodeData>[];
  edges: Edge<VsmEdgeData>[];
  edgeRouting?: EdgeRoutingMode;
  infoEdgeRouting?: InfoEdgeRoutingPolicy;
  layoutPreset?: LayoutPreset;
  label?: string;
}

const MAX_HISTORY = 40;

export interface VsmState {
  projects: ProjectDTO[];
  currentProjectId: string | null;
  currentAlternative: AlternativeDetail | null;
  nodes: Node<VsmNodeData>[];
  edges: Edge<VsmEdgeData>[];
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  inspectorCollapsed: boolean;
  defaultEdgeFlowKind: FlowKind;
  edgeRouting: EdgeRoutingMode;
  infoEdgeRouting: InfoEdgeRoutingPolicy;
  layoutPreset: LayoutPreset;
  kpis: VsmKpiResult | null;
  compareData: CompareResponse | null;
  simulationRuns: SimulationRun[];
  currentSimulation: SimulationRun | null;
  simRunning: boolean;
  simJobId: string | null;
  simProgress: { completed: number; total: number; pct: number } | null;
  showSimOverlay: boolean;
  vsm4Data: Vsm4DiagramOut | null;
  vsm4Dirty: boolean;
  vsm4Loading: boolean;
  resilienceScenarios: ResilienceScenarioOut[];
  currentResilience: ResilienceScenarioOut | null;
  resilienceRunning: boolean;
  resilienceCompare: ResilienceCompareResponse | null;
  resilienceComparing: boolean;
  fieldEvidences: FieldEvidenceDTO[];
  verificationChecklist: VerificationChecklistDTO | null;
  highlightedEdgeId: string | null;
  showNodeParamTable: boolean;
  showParamDiff: boolean;
  baselineNodesMap: Record<string, VsmNodeDTO>;
  simCompareData: SimCompareResponse | null;
  simComparing: boolean;
  setHighlightedEdge: (id: string | null) => void;
  setShowNodeParamTable: (show: boolean) => void;
  setShowParamDiff: (show: boolean) => void;
  past: GraphSnapshot[];
  future: GraphSnapshot[];
  dirty: boolean;
  loading: boolean;
  /** 整图被加载动作替换的次数（切换项目/方案、导入图谱或 Excel），供画布在加载后做一次性适配 */
  graphLoadSeq: number;
  saving: boolean;
  error: string | null;
  toast: string | null;

  init: () => Promise<void>;
  selectProject: (projectId: string) => Promise<void>;
  selectAlternative: (altId: string) => Promise<void>;
  createProject: (name: string, demand: number, availSec: number, description?: string) => Promise<void>;
  updateProject: (
    projectId: string,
    patch: {
      name?: string;
      description?: string;
      customer_demand_per_day?: number;
      available_time_sec_per_day?: number;
      /** #34：为 true 时把新的默认日有效工时同步到该项目下所有已有方案 */
      sync_alternatives?: boolean;
    },
  ) => Promise<void>;
  duplicateProject: (projectId: string, name?: string) => Promise<void>;
  deleteProject: (projectId: string) => Promise<void>;
  importProjectJson: (payload: unknown) => Promise<void>;
  cloneCurrentAlternative: (name: string, description?: string) => Promise<void>;
  deleteCurrentAlternative: () => Promise<void>;
  saveCurrentAlternative: () => Promise<void>;

  updateAlternativeParams: (patch: {
    name?: string;
    description?: string;
    customer_demand_per_day?: number;
    available_time_sec_per_day?: number;
  }) => void;

  onNodesChange: (changes: NodeChange<Node<VsmNodeData>>[]) => void;
  onEdgesChange: (changes: EdgeChange<Edge<VsmEdgeData>>[]) => void;
  onConnect: (connection: Connection) => void;
  onReconnect: (oldEdge: Edge<VsmEdgeData>, newConnection: Connection) => void;
  setSelectedNode: (id: string | null) => void;
  setSelectedEdge: (id: string | null) => void;
  setInspectorCollapsed: (collapsed: boolean) => void;
  setDefaultEdgeFlowKind: (kind: FlowKind) => void;
  setEdgeRouting: (mode: EdgeRoutingMode) => void;
  setInfoEdgeRouting: (policy: InfoEdgeRoutingPolicy) => void;

  addNode: (type: NodeType, position?: { x: number; y: number }) => void;
  duplicateNode: (nodeId: string) => void;
  deleteNodeById: (nodeId: string, bridgeEdges?: boolean) => void;
  disconnectNodeEdges: (nodeId: string) => void;
  insertDownstreamNode: (sourceNodeId: string, newType: NodeType) => void;
  spliceNodeOntoEdge: (
    typeOrNodeId: string,
    edgeId: string,
    position: { x: number; y: number },
    isExistingNode?: boolean,
  ) => void;
  cycleMeasurementPoint: (nodeId: string) => void;
  convertNodeType: (nodeId: string, targetType: 'inventory' | 'supermarket') => void;
  createEdgeBetween: (sourceId: string, targetId: string, flowKind?: FlowKind) => void;
  updateNodeData: (nodeId: string, patch: Partial<VsmNodeData>) => void;
  updateEdgeData: (edgeId: string, patch: Partial<VsmEdgeData>) => void;
  updateEdgeEndpoints: (edgeId: string, patch: { source?: string; target?: string }) => void;
  reverseEdge: (edgeId: string) => void;
  deleteEdgeById: (edgeId: string) => void;
  deleteSelected: () => void;
  runAutoLayout: (preset?: LayoutPreset) => Promise<void>;
  alignSelectedNodesHorizontally: () => boolean;
  recordDragHistory: () => void;
  undo: () => void;
  redo: () => void;

  recalcKpis: () => Promise<void>;
  loadComparison: (baselineId?: string) => Promise<void>;
  loadSimComparison: (opts?: {
    baselineId?: string;
    useLatestSaved?: boolean;
    simDays?: number;
    replications?: number;
  }) => Promise<void>;
  importGraphJson: (payload: {
    customer_demand_per_day?: number;
    available_time_sec_per_day?: number;
    graph: VsmGraphDTO;
  }) => void;
  importExcelFile: (file: File) => Promise<void>;
  runSimulation: (config: SimulationConfig) => Promise<void>;
  cancelSimulation: () => Promise<void>;
  loadSimulations: (altId: string) => Promise<void>;
  selectSimulationRun: (runId: string) => void;
  deleteSimulationRun: (runId: string) => Promise<void>;
  rerunSimulation: (runId: string) => Promise<void>;
  setShowSimOverlay: (show: boolean) => void;
  createShiftCalendar: (
    name: string,
    workdays: number,
    shifts: ShiftWindow[],
    activeDays?: number[],
  ) => Promise<void>;
  updateShiftCalendar: (
    calId: string,
    payload: { name?: string; workdays_per_week?: number; active_days?: number[]; shifts?: ShiftWindow[] },
  ) => Promise<void>;
  deleteShiftCalendar: (calId: string) => Promise<void>;
  createSimvsmExampleProject: () => Promise<void>;
  createMultiproductBranchProject: () => Promise<void>;
  createProduct: (name: string, skuCode: string, dailyDemand: number, mixRatio: number) => Promise<void>;
  updateProduct: (
    productId: string,
    payload: { name?: string; sku_code?: string; daily_demand?: number; mix_ratio?: number },
  ) => Promise<void>;
  deleteProduct: (productId: string) => Promise<void>;
  loadVsm4: (altId?: string) => Promise<void>;
  setVsm4Model: (model: Vsm4DiagramModel) => void;
  saveVsm4: () => Promise<void>;
  loadResilience: (altId?: string) => Promise<void>;
  runResilience: (payload: ResilienceRequest) => Promise<void>;
  compareResilienceStrategies: (payload: ResilienceCompareRequest) => Promise<void>;
  selectResilienceScenario: (id: string) => void;
  deleteResilienceScenario: (id: string) => Promise<void>;
  rerunResilienceScenario: (id: string) => Promise<void>;
  loadFieldData: (altId?: string) => Promise<void>;
  importFieldCaptureFile: (file: File, intoCurrentProject?: boolean) => Promise<void>;
  deleteFieldEvidence: (evidenceId: string) => Promise<void>;
  clearToast: () => void;
}

const DEFAULT_NODE_DATA: Record<NodeType, VsmNodeData> = {
  supplier: {
    label: '新供应商',
    productName: '原材料',
    packagingSize: 500,
    restockingTimeSec: 3600,
    restockingTimePerOrder: false,
    deliveryFrequencyDays: 5,
    batchSize: 1000,
    reliabilityPct: 95,
  },
  customer: { label: '新客户', dailyDemand: 400, shiftCount: 1, packSize: 40 },
  process: {
    label: '新工序',
    productName: '标准在制品',
    isValueAdding: true,
    cycleTimeSec: 45,
    changeoverTimeSec: 600,
    setupMode: 'simple',
    batchSize: 200,
    transferQuantity: 1,
    bomMultiplier: 1,
    machines: 1,
    operators: 1,
    uptimePct: 92,
    availabilityBasis: 'processing_time',
    mttrSec: 1200,
    yieldPct: 98,
    scrapRatePct: 0,
    reworkRatePct: 0,
    reworkAtStation: false,
    exitStrategy: 'first_free',
    measurementPoint: 'none',
  },
  assembly_process: {
    label: '组装工序',
    productName: '成品',
    isValueAdding: true,
    cycleTimeSec: 60,
    changeoverTimeSec: 600,
    setupMode: 'simple',
    batchSize: 100,
    transferQuantity: 1,
    bomMultiplier: 2,
    machines: 1,
    operators: 2,
    uptimePct: 95,
    availabilityBasis: 'processing_time',
    mttrSec: 600,
    yieldPct: 99,
    scrapRatePct: 0,
    reworkRatePct: 0,
    reworkAtStation: false,
    exitStrategy: 'first_free',
    measurementPoint: 'none',
  },
  lead_process: {
    label: '外协 / 固化通过段',
    leadTimeMin: 60,
    maxConcurrency: 20,
    isValueAdding: true,
    measurementPoint: 'none',
  },
  inventory: {
    label: '工序缓冲仓',
    productName: '标准在制品',
    quantity: 300,
    delayTimeSec: 0,
    maxCapacity: -1,
    isFifo: false,
    measurementPoint: 'none',
  },
  supermarket: {
    label: '拉动超市',
    productName: '标准半成品',
    quantity: 200,
    maxCapacity: 400,
    maxStock: 400,
    safetyStock: 80,
    reorderPoint: 160,
    kanbanCards: 6,
    delayTimeSec: 0,
    stockCheckIntervalSec: 0,
    measurementPoint: 'none',
  },
  fifo_lane: {
    label: 'FIFO 先进先出通道',
    productName: '标准在制品',
    quantity: 20,
    maxCapacity: 50,
    delayTimeSec: 0,
    isFifo: true,
    measurementPoint: 'none',
  },
  control: {
    label: '生产控制中心',
    systemType: 'ERP',
    planningHorizon: '日/周排程',
    dispositionIntervalHours: 0,
    extraLotSize: 0,
  },
  transport_node: {
    label: '外部物流运输',
    transportationTimeMin: 30,
    wayBackTimeMin: 30,
    numberOfTransporters: 1,
    transitDays: 0.5,
    tripsPerDay: 1,
    vehicleCapacity: 1,
    useLoadingTimeout: true,
    loadingTimeoutMin: 0,
    minCarriersForDeparture: -1,
    exitStrategy: 'first_free',
    measurementPoint: 'none',
  },
  internal_transport: {
    label: '厂内物流搬运',
    transportationTimeMin: 10,
    wayBackTimeMin: 10,
    numberOfTransporters: 1,
    transitDays: 0.01,
    tripsPerDay: 8,
    vehicleCapacity: 1,
    useLoadingTimeout: false,
    loadingTimeoutMin: 0,
    minCarriersForDeparture: -1,
    exitStrategy: 'first_free',
    measurementPoint: 'none',
  },
  heijunka: { label: 'OXOX 均衡盒', intervalText: '每班 / 2h', pitchSec: 900 },
  kaizen: { label: 'KAIZEN 改善点', priority: '高', owner: '精益团队' },
  comment: { label: '现场批注', text: '点击编辑批注内容' },
  worker_pool: { label: '共享工人池', totalWorkers: 1 },
};

function toGraphDto(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  meta?: VsmGraphMeta,
): VsmGraphDTO {
  const dto: VsmGraphDTO = {
    nodes: nodes.map((n) => ({
      id: n.id,
      type: (n.type ?? 'process') as NodeType,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
      data: n.data,
    })),
    edges: edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      sourceHandle: e.sourceHandle ?? null,
      targetHandle: e.targetHandle ?? null,
      type: e.type ?? 'vsmEdge',
      data: e.data ?? { flowKind: 'push' },
    })),
  };
  if (meta) {
    dto.meta = meta;
  }
  return dto;
}

function resolveGraphMeta(raw?: VsmGraphMeta): {
  edgeRouting: EdgeRoutingMode;
  infoEdgeRouting: InfoEdgeRoutingPolicy;
  layoutPreset: LayoutPreset;
} {
  const edgeRouting: EdgeRoutingMode =
    raw?.edgeRouting === 'straight' ||
    raw?.edgeRouting === 'orthogonal' ||
    raw?.edgeRouting === 'smoothstep' ||
    raw?.edgeRouting === 'bezier'
      ? raw.edgeRouting
      : 'straight';
  const infoEdgeRouting: InfoEdgeRoutingPolicy =
    raw?.infoEdgeRouting === 'follow' || raw?.infoEdgeRouting === 'straight'
      ? raw.infoEdgeRouting
      : 'straight';
  const layoutPreset: LayoutPreset =
    raw?.layoutPreset === 'classic' ||
    raw?.layoutPreset === 'logistics_flow' ||
    raw?.layoutPreset === 'order_driven' ||
    raw?.layoutPreset === 'product_swimlane'
      ? raw.layoutPreset
      : 'classic';
  return { edgeRouting, infoEdgeRouting, layoutPreset };
}

function fromGraphDto(graph: VsmGraphDTO): {
  nodes: Node<VsmNodeData>[];
  edges: Edge<VsmEdgeData>[];
} {
  return {
    nodes: graph.nodes.map((n) => ({
      id: n.id,
      type: n.type,
      position: n.position,
      data: n.data,
    })),
    edges: graph.edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      sourceHandle: e.sourceHandle ?? undefined,
      targetHandle: e.targetHandle ?? undefined,
      type: 'vsmEdge',
      data: e.data ?? { flowKind: 'push' },
    })),
  };
}

export const useVsmStore = create<VsmState>((set, get) => {
  const scheduleRecalc = () => {
    window.clearTimeout(kpiDebounceTimer);
    kpiDebounceTimer = window.setTimeout(() => {
      void get().recalcKpis();
    }, 180);
  };

  const pushHistory = (label?: string) => {
    const { nodes, edges, past, edgeRouting, infoEdgeRouting, layoutPreset } = get();
    const snap: GraphSnapshot = {
      nodes: nodes.map((n) => ({ ...n, position: { ...n.position }, data: { ...n.data } })),
      edges: edges.map((e) => ({ ...e, data: e.data ? { ...e.data } : { flowKind: 'push' } })),
      edgeRouting,
      infoEdgeRouting,
      layoutPreset,
      label,
    };
    set({
      past: [...past.slice(-(MAX_HISTORY - 1)), snap],
      future: [],
    });
  };

  const pushCoalescedEditHistory = (key: string, label: string) => {
    if (editHistoryKey !== key) {
      pushHistory(label);
      editHistoryKey = key;
    }
    window.clearTimeout(editHistoryTimer);
    editHistoryTimer = window.setTimeout(() => {
      editHistoryKey = null;
    }, 600);
  };

  const guardUnsaved = async (
    actionLabel: string,
    mode: 'discard' | 'saved_snapshot',
  ): Promise<boolean> => {
    if (!get().dirty) return true;
    const choice = await useUiStore.getState().openUnsavedGuard({
      actionLabel,
      discardLabel: mode === 'saved_snapshot' ? '按已保存版本继续' : '放弃修改并继续',
    });
    if (choice === 'cancel') return false;
    if (choice === 'save') {
      await get().saveCurrentAlternative();
      return !get().dirty;
    }
    return true;
  };

  return {
    projects: [],
    currentProjectId: null,
    currentAlternative: null,
    nodes: [],
    edges: [],
    selectedNodeId: null,
    selectedEdgeId: null,
    inspectorCollapsed: false,
    defaultEdgeFlowKind: 'push',
    edgeRouting: 'straight',
    infoEdgeRouting: 'straight',
    layoutPreset: 'classic',
    kpis: null,
    compareData: null,
    simulationRuns: [],
    currentSimulation: null,
    simRunning: false,
    simJobId: null,
    simProgress: null,
    showSimOverlay: true,
    vsm4Data: null,
    vsm4Dirty: false,
    vsm4Loading: false,
    resilienceScenarios: [],
    currentResilience: null,
    resilienceRunning: false,
    resilienceCompare: null,
    resilienceComparing: false,
    fieldEvidences: [],
    verificationChecklist: null,
    highlightedEdgeId: null,
    showNodeParamTable: false,
    showParamDiff: false,
    baselineNodesMap: {},
    simCompareData: null,
    simComparing: false,
    past: [],
    future: [],
    dirty: false,
    loading: false,
    graphLoadSeq: 0,
    saving: false,
    error: null,
    toast: null,

    init: async () => {
      set({ loading: true, error: null });
      try {
        const projects = await api.listProjects();
        set({ projects });
        if (projects.length > 0) {
          await get().selectProject(projects[0].id);
        }
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    selectProject: async (projectId) => {
      const proj = get().projects.find((p) => p.id === projectId);
      set({
        currentProjectId: projectId,
        compareData: null,
        simCompareData: null,
        baselineNodesMap: {},
      });
      if (proj && proj.alternatives.length > 0) {
        const main = proj.alternatives.find((a) => a.is_main) ?? proj.alternatives[0];
        await get().selectAlternative(main.id);
      }
    },

    selectAlternative: async (altId) => {
      set({ loading: true, error: null });
      try {
        const alt = await api.getAlternative(altId);
        const { nodes, edges } = fromGraphDto(alt.graph);
        const meta = resolveGraphMeta(alt.graph.meta);
        const proj = get().projects.find((p) => p.id === alt.project_id);
        const mainAlt = proj?.alternatives.find((a) => a.is_main);
        let baseMap: Record<string, VsmNodeDTO> = {};
        if (mainAlt && mainAlt.id !== alt.id) {
          try {
            const baseDetail = await api.getAlternative(mainAlt.id);
            for (const bn of baseDetail.graph.nodes) {
              baseMap[bn.id] = bn;
            }
          } catch {
            baseMap = {};
          }
        }
        set({
          currentAlternative: alt,
          graphLoadSeq: get().graphLoadSeq + 1,
          nodes,
          edges,
          edgeRouting: meta.edgeRouting,
          infoEdgeRouting: meta.infoEdgeRouting,
          layoutPreset: meta.layoutPreset,
          baselineNodesMap: baseMap,
          selectedNodeId: null,
          selectedEdgeId: null,
          simulationRuns: [],
          currentSimulation: null,
          vsm4Data: null,
          vsm4Dirty: false,
          resilienceScenarios: [],
          currentResilience: null,
          resilienceCompare: null,
          fieldEvidences: [],
          verificationChecklist: null,
          past: [],
          future: [],
          dirty: false,
        });
        await Promise.all([
          get().recalcKpis(),
          get().loadSimulations(alt.id),
          get().loadVsm4(alt.id),
          get().loadResilience(alt.id),
          get().loadFieldData(alt.id),
        ]);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    createProject: async (name, demand, availSec, description) => {
      set({ loading: true, error: null });
      try {
        const created = await api.createProject({
          name,
          description: description ?? '',
          customer_demand_per_day: demand,
          available_time_sec_per_day: availSec,
        });
        const projects = await api.listProjects();
        set({ projects, toast: `已创建项目「${created.name}」` });
        await get().selectProject(created.id);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    updateProject: async (projectId, patch) => {
      set({ loading: true, error: null });
      try {
        const updated = await api.updateProject(projectId, patch);
        const projects = await api.listProjects();
        const proj = projects.find((p) => p.id === projectId);
        const syncedCount = patch.sync_alternatives ? (proj?.alternatives.length ?? 0) : 0;
        // #34：勾选同步后，已打开的方案工时可能已被后端一并更新，需刷新并重算 KPI
        const cur = get().currentAlternative;
        const syncedAlt =
          patch.sync_alternatives && cur && cur.project_id === projectId
            ? proj?.alternatives.find((a) => a.id === cur.id)
            : undefined;
        const altChanged =
          !!syncedAlt && syncedAlt.available_time_sec_per_day !== cur?.available_time_sec_per_day;
        if (altChanged && cur && syncedAlt) {
          set({
            currentAlternative: {
              ...cur,
              available_time_sec_per_day: syncedAlt.available_time_sec_per_day,
            },
          });
        }
        set({
          projects,
          toast: patch.sync_alternatives
            ? `已更新项目「${updated.name}」，并同步了 ${syncedCount} 个方案的日有效工时`
            : `已更新项目「${updated.name}」`,
        });
        if (altChanged) {
          await get().recalcKpis();
        }
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    duplicateProject: async (projectId, name) => {
      set({ loading: true, error: null });
      try {
        const dup = await api.duplicateProject(projectId, name);
        const projects = await api.listProjects();
        set({ projects, toast: `已复制项目「${dup.name}」` });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    deleteProject: async (projectId) => {
      set({ loading: true, error: null });
      try {
        await api.deleteProject(projectId);
        const projects = await api.listProjects();
        const wasCurrent = get().currentProjectId === projectId;
        if (wasCurrent) {
          if (projects.length > 0) {
            set({ projects, toast: '已删除项目' });
            await get().selectProject(projects[0].id);
          } else {
            set({
              projects,
              currentProjectId: null,
              currentAlternative: null,
              nodes: [],
              edges: [],
              kpis: null,
              compareData: null,
              simCompareData: null,
              simulationRuns: [],
              currentSimulation: null,
              vsm4Data: null,
              resilienceScenarios: [],
              currentResilience: null,
              resilienceCompare: null,
              fieldEvidences: [],
              verificationChecklist: null,
              dirty: false,
              toast: '已删除项目',
            });
          }
        } else {
          set({ projects, toast: '已删除项目' });
        }
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    importProjectJson: async (payload) => {
      set({ loading: true, error: null });
      try {
        const imported = await api.importProject(payload);
        const projects = await api.listProjects();
        set({ projects, toast: `已导入项目「${imported.name}」` });
        await get().selectProject(imported.id);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    cloneCurrentAlternative: async (name, description) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      if (!(await guardUnsaved('派生新方案', 'saved_snapshot'))) return;
      set({ loading: true, error: null });
      try {
        const cloned = await api.cloneAlternative(cur.id, { name, description });
        const projects = await api.listProjects();
        set({ projects, toast: `已基于当前方案派生「${cloned.name}」` });
        await get().selectAlternative(cloned.id);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    deleteCurrentAlternative: async () => {
      const cur = get().currentAlternative;
      const projId = get().currentProjectId;
      if (!cur || !projId) return;
      set({ loading: true, error: null });
      try {
        await api.deleteAlternative(cur.id);
        const projects = await api.listProjects();
        set({ projects, toast: `已删除方案「${cur.name}」` });
        await get().selectProject(projId);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    saveCurrentAlternative: async () => {
      const cur = get().currentAlternative;
      if (!cur) return;
      set({ saving: true, error: null });
      try {
        const updated = await api.updateAlternative(cur.id, {
          name: cur.name,
          description: cur.description,
          customer_demand_per_day: cur.customer_demand_per_day,
          available_time_sec_per_day: cur.available_time_sec_per_day,
          graph: toGraphDto(get().nodes, get().edges, {
            edgeRouting: get().edgeRouting,
            infoEdgeRouting: get().infoEdgeRouting,
            layoutPreset: get().layoutPreset,
          }),
        });
        const projects = await api.listProjects();
        set({
          currentAlternative: updated,
          projects,
          dirty: false,
          toast: `方案「${updated.name}」已保存`,
        });
        void get().loadFieldData(updated.id);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ saving: false });
      }
    },

    updateAlternativeParams: (patch) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      const curNodes = get().nodes;
      let nextNodes = curNodes;
      if (patch.customer_demand_per_day !== undefined) {
        const custNodes = curNodes.filter((n) => n.type === 'customer');
        if (custNodes.length === 1) {
          nextNodes = curNodes.map((n) =>
            n.type === 'customer'
              ? { ...n, data: { ...n.data, dailyDemand: patch.customer_demand_per_day } }
              : n,
          );
        }
      }
      set({
        currentAlternative: { ...cur, ...patch },
        nodes: nextNodes,
        dirty: true,
      });
      scheduleRecalc();
    },

    onNodesChange: (changes) => {
      set((state) => ({
        nodes: applyNodeChanges(changes, state.nodes),
        dirty:
          state.dirty ||
          changes.some((c) => c.type === 'position' || c.type === 'remove' || c.type === 'add'),
      }));
      if (changes.some((c) => c.type === 'remove' || (c.type === 'position' && !c.dragging))) {
        scheduleRecalc();
      }
    },

    onEdgesChange: (changes) => {
      set((state) => ({
        edges: applyEdgeChanges(changes, state.edges),
        dirty: state.dirty || changes.some((c) => c.type === 'remove' || c.type === 'add'),
      }));
      if (changes.some((c) => c.type === 'remove')) {
        scheduleRecalc();
      }
    },

    onConnect: (connection) => {
      pushHistory();
      const flowKind = get().defaultEdgeFlowKind;
      const newEdge: Edge<VsmEdgeData> = {
        id: `edge-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        source: connection.source,
        target: connection.target,
        sourceHandle: connection.sourceHandle ?? undefined,
        targetHandle: connection.targetHandle ?? undefined,
        type: 'vsmEdge',
        data: { flowKind, label: '' },
      };
      set((state) => ({
        edges: addEdge(newEdge, state.edges),
        selectedEdgeId: newEdge.id,
        selectedNodeId: null,
        dirty: true,
      }));
      scheduleRecalc();
    },

    onReconnect: (oldEdge, newConnection) => {
      pushHistory();
      set((state) => ({
        edges: reconnectEdge(oldEdge, newConnection, state.edges),
        selectedEdgeId: oldEdge.id,
        selectedNodeId: null,
        dirty: true,
      }));
      scheduleRecalc();
    },

    setSelectedNode: (id) => set({ selectedNodeId: id, selectedEdgeId: null }),
    setSelectedEdge: (id) => set({ selectedEdgeId: id, selectedNodeId: null }),
    setInspectorCollapsed: (collapsed) => set({ inspectorCollapsed: collapsed }),
    setDefaultEdgeFlowKind: (kind) => set({ defaultEdgeFlowKind: kind }),
    setEdgeRouting: (mode) => {
      if (get().edgeRouting === mode) return;
      pushHistory(`切换连线为${EDGE_ROUTING_META[mode].shortLabel}`);
      set({
        edgeRouting: mode,
        dirty: true,
        toast: `连线样式已切换为「${EDGE_ROUTING_META[mode].shortLabel}」`,
      });
    },
    setInfoEdgeRouting: (policy) => {
      if (get().infoEdgeRouting === policy) return;
      pushHistory('切换信息流连线策略');
      set({
        infoEdgeRouting: policy,
        dirty: true,
        toast:
          policy === 'straight'
            ? '信息流已设为默认保持直线/闪电'
            : '信息流已设为跟随画布连线样式',
      });
    },
    setHighlightedEdge: (id) => set({ highlightedEdgeId: id }),
    setShowNodeParamTable: (show) => set({ showNodeParamTable: show }),
    setShowParamDiff: (show) => {
      set({ showParamDiff: show });
      if (show) {
        const cur = get().currentAlternative;
        const proj = get().projects.find((p) => p.id === get().currentProjectId);
        const mainAlt = proj?.alternatives.find((a) => a.is_main);
        if (cur && mainAlt && mainAlt.id !== cur.id && Object.keys(get().baselineNodesMap).length === 0) {
          void api.getAlternative(mainAlt.id).then((baseDetail) => {
            const m: Record<string, VsmNodeDTO> = {};
            for (const bn of baseDetail.graph.nodes) m[bn.id] = bn;
            set({ baselineNodesMap: m });
          });
        }
      }
    },

    addNode: (type, position) => {
      pushHistory();
      const existing = get().nodes;
      const maxX = existing.length ? Math.max(...existing.map((n) => n.position.x)) : 80;
      const pos = position ?? {
        x: type === 'control' ? Math.max(360, maxX / 2) : maxX + 230,
        y: type === 'control' ? 40 : type === 'supplier' || type === 'customer' ? 170 : 330,
      };
      const id = `${type}-${Date.now().toString(36)}`;
      const newNode: Node<VsmNodeData> = {
        id,
        type,
        position: pos,
        data: { ...DEFAULT_NODE_DATA[type] },
      };
      set((state) => ({
        nodes: [...state.nodes, newNode],
        selectedNodeId: id,
        selectedEdgeId: null,
        dirty: true,
      }));
      scheduleRecalc();
    },

    duplicateNode: (nodeId) => {
      const src = get().nodes.find((n) => n.id === nodeId);
      if (!src) return;
      pushHistory();
      const newId = `${src.type ?? 'node'}-${Date.now().toString(36)}-${Math.floor(Math.random() * 100)}`;
      const cloned: Node<VsmNodeData> = {
        ...src,
        id: newId,
        position: { x: src.position.x + 48, y: src.position.y + 48 },
        data: { ...src.data, label: `${src.data.label ?? src.id} (副本)` },
      };
      set((state) => ({
        nodes: [...state.nodes, cloned],
        selectedNodeId: newId,
        selectedEdgeId: null,
        dirty: true,
        toast: `已复制「${src.data.label ?? src.id}」`,
      }));
      scheduleRecalc();
    },

    deleteNodeById: (nodeId, bridgeEdges = true) => {
      pushHistory();
      let bridged = false;
      set((state) => {
        const nextEdges = state.edges.filter((e) => e.source !== nodeId && e.target !== nodeId);
        if (bridgeEdges) {
          const inMat = state.edges.filter(
            (e) =>
              e.target === nodeId &&
              MATERIAL_FLOW_KINDS.has((e.data?.flowKind ?? 'push') as FlowKind),
          );
          const outMat = state.edges.filter(
            (e) =>
              e.source === nodeId &&
              MATERIAL_FLOW_KINDS.has((e.data?.flowKind ?? 'push') as FlowKind),
          );
          if (inMat.length === 1 && outMat.length === 1) {
            const src = inMat[0].source;
            const tgt = outMat[0].target;
            const exists = nextEdges.some((e) => e.source === src && e.target === tgt);
            if (src !== tgt && !exists) {
              bridged = true;
              nextEdges.push({
                id: `edge-bridge-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
                source: src,
                target: tgt,
                type: 'vsmEdge',
                data: {
                  flowKind: (outMat[0].data?.flowKind ?? inMat[0].data?.flowKind ?? 'push') as FlowKind,
                  label: '',
                },
              });
            }
          }
        }
        return {
          nodes: state.nodes.filter((n) => n.id !== nodeId),
          edges: nextEdges,
          selectedNodeId: state.selectedNodeId === nodeId ? null : state.selectedNodeId,
          dirty: true,
          toast: bridged ? '已删除节点并自动连接上下游' : '已删除节点',
        };
      });
      scheduleRecalc();
    },

    spliceNodeOntoEdge: (typeOrNodeId, edgeId, position, isExistingNode = false) => {
      const targetEdge = get().edges.find((e) => e.id === edgeId);
      if (!targetEdge) return;
      pushHistory();
      const fk: FlowKind = (targetEdge.data?.flowKind ?? 'push') as FlowKind;
      const e1Label = targetEdge.data?.label ?? '';
      let nodeId = typeOrNodeId;
      let nextNodes = get().nodes;

      if (isExistingNode) {
        nextNodes = nextNodes.map((n) =>
          n.id === nodeId ? { ...n, position } : n,
        );
      } else {
        const type = typeOrNodeId as NodeType;
        const dim = getNodeFallbackSize(type);
        nodeId = `${type}-${Date.now().toString(36)}-${Math.floor(Math.random() * 100)}`;
        const centeredPos = {
          x: Math.round(position.x - dim.width / 2),
          y: Math.round(position.y - dim.height / 2),
        };
        const created: Node<VsmNodeData> = {
          id: nodeId,
          type,
          position: centeredPos,
          data: { ...DEFAULT_NODE_DATA[type] },
        };
        nextNodes = [...nextNodes, created];
      }

      const now = Date.now();
      const edgeA: Edge<VsmEdgeData> = {
        id: `edge-sp1-${now}-${Math.floor(Math.random() * 1000)}`,
        source: targetEdge.source,
        target: nodeId,
        type: 'vsmEdge',
        data: { flowKind: fk, label: e1Label },
      };
      const edgeB: Edge<VsmEdgeData> = {
        id: `edge-sp2-${now}-${Math.floor(Math.random() * 1000)}`,
        source: nodeId,
        target: targetEdge.target,
        type: 'vsmEdge',
        data: { flowKind: fk, label: '' },
      };
      const nextEdges = [
        ...get().edges.filter((e) => e.id !== edgeId),
        edgeA,
        edgeB,
      ];
      set({
        nodes: nextNodes,
        edges: nextEdges,
        selectedNodeId: nodeId,
        selectedEdgeId: null,
        highlightedEdgeId: null,
        dirty: true,
        toast: '已将节点插入连线并自动连接上下游',
      });
      scheduleRecalc();
    },

    cycleMeasurementPoint: (nodeId) => {
      const node = get().nodes.find((n) => n.id === nodeId);
      if (!node) return;
      const cur = (node.data.measurementPoint ?? 'none') as 'none' | 'start' | 'end' | 'both';
      const order: ('none' | 'start' | 'end' | 'both')[] = ['none', 'start', 'end', 'both'];
      const next = order[(order.indexOf(cur) + 1) % order.length];
      const msgMap = {
        start: '已设为度量起点 ▶',
        end: '已设为度量终点 ◀',
        both: '已设为单节点度量起终点 ▶◀',
        none: '已清除该节点度量标记',
      };
      get().updateNodeData(nodeId, { measurementPoint: next });
      set({ toast: msgMap[next] });
    },

    disconnectNodeEdges: (nodeId) => {
      pushHistory();
      set((state) => ({
        edges: state.edges.filter((e) => e.source !== nodeId && e.target !== nodeId),
        selectedEdgeId: null,
        dirty: true,
        toast: '已断开该节点的所有连线',
      }));
      scheduleRecalc();
    },

    insertDownstreamNode: (sourceNodeId, newType) => {
      const src = get().nodes.find((n) => n.id === sourceNodeId);
      if (!src) return;
      pushHistory();
      const newId = `${newType}-${Date.now().toString(36)}-${Math.floor(Math.random() * 100)}`;
      const newNode: Node<VsmNodeData> = {
        id: newId,
        type: newType,
        position: { x: src.position.x + 260, y: src.position.y },
        data: { ...DEFAULT_NODE_DATA[newType] },
      };
      const defKind = get().defaultEdgeFlowKind;
      const flowKind: FlowKind =
        defKind === 'info_electronic' || defKind === 'info_manual' ? 'push' : defKind;
      const newEdge: Edge<VsmEdgeData> = {
        id: `edge-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        source: sourceNodeId,
        target: newId,
        type: 'vsmEdge',
        data: { flowKind, label: '' },
      };
      set((state) => ({
        nodes: [...state.nodes, newNode],
        edges: [...state.edges, newEdge],
        selectedNodeId: newId,
        selectedEdgeId: null,
        dirty: true,
      }));
      scheduleRecalc();
    },

    convertNodeType: (nodeId, targetType) => {
      pushHistory();
      set((state) => ({
        nodes: state.nodes.map((n) => {
          if (n.id !== nodeId) return n;
          if (targetType === 'supermarket') {
            return {
              ...n,
              type: 'supermarket',
              data: {
                ...n.data,
                safetyStock: n.data.safetyStock ?? 80,
                reorderPoint: n.data.reorderPoint ?? 160,
                kanbanCards: n.data.kanbanCards ?? 6,
              },
            };
          }
          return {
            ...n,
            type: 'inventory',
            data: {
              ...n.data,
              isFifo: n.data.isFifo ?? false,
            },
          };
        }),
        dirty: true,
        toast: targetType === 'supermarket' ? '已转换为拉动超市' : '已转换为普通库存/缓冲',
      }));
      scheduleRecalc();
    },

    createEdgeBetween: (sourceId, targetId, flowKind) => {
      if (sourceId === targetId) return;
      pushHistory();
      const kind = flowKind ?? get().defaultEdgeFlowKind;
      const newEdge: Edge<VsmEdgeData> = {
        id: `edge-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        source: sourceId,
        target: targetId,
        type: 'vsmEdge',
        data: { flowKind: kind, label: '' },
      };
      set((state) => ({
        edges: [...state.edges, newEdge],
        selectedEdgeId: newEdge.id,
        selectedNodeId: null,
        dirty: true,
      }));
      scheduleRecalc();
    },

    updateNodeData: (nodeId, patch) => {
      const key = `node:${nodeId}:${Object.keys(patch).sort().join(',')}`;
      pushCoalescedEditHistory(key, '修改节点参数');
      set((state) => ({
        nodes: state.nodes.map((n) =>
          n.id === nodeId ? { ...n, data: { ...n.data, ...patch } } : n,
        ),
        dirty: true,
      }));
      scheduleRecalc();
    },

    updateEdgeData: (edgeId, patch) => {
      const key = `edge:${edgeId}:${Object.keys(patch).sort().join(',')}`;
      pushCoalescedEditHistory(key, '修改连线参数');
      set((state) => ({
        edges: state.edges.map((e) =>
          e.id === edgeId
            ? { ...e, data: { flowKind: 'push', ...(e.data ?? {}), ...patch } }
            : e,
        ),
        dirty: true,
      }));
      scheduleRecalc();
    },

    updateEdgeEndpoints: (edgeId, patch) => {
      const targetEdge = get().edges.find((e) => e.id === edgeId);
      if (!targetEdge) return;
      const nextSource = patch.source ?? targetEdge.source;
      const nextTarget = patch.target ?? targetEdge.target;
      if (nextSource === nextTarget) {
        set({ error: '连线的源头与尾部不能为同一个节点' });
        return;
      }
      pushHistory();
      set((state) => ({
        edges: state.edges.map((e) =>
          e.id === edgeId
            ? {
                ...e,
                source: nextSource,
                target: nextTarget,
                sourceHandle: undefined,
                targetHandle: undefined,
              }
            : e,
        ),
        selectedEdgeId: edgeId,
        selectedNodeId: null,
        dirty: true,
      }));
      scheduleRecalc();
    },

    reverseEdge: (edgeId) => {
      pushHistory();
      set((state) => ({
        edges: state.edges.map((e) =>
          e.id === edgeId
            ? {
                ...e,
                source: e.target,
                target: e.source,
                sourceHandle: e.targetHandle,
                targetHandle: e.sourceHandle,
              }
            : e,
        ),
        selectedEdgeId: edgeId,
        selectedNodeId: null,
        dirty: true,
        toast: '已反转连线方向',
      }));
      scheduleRecalc();
    },

    deleteEdgeById: (edgeId) => {
      pushHistory();
      set((state) => ({
        edges: state.edges.filter((e) => e.id !== edgeId),
        selectedEdgeId: state.selectedEdgeId === edgeId ? null : state.selectedEdgeId,
        dirty: true,
      }));
      scheduleRecalc();
    },

    deleteSelected: () => {
      const { selectedNodeId, selectedEdgeId } = get();
      if (selectedNodeId) {
        get().deleteNodeById(selectedNodeId, true);
      } else if (selectedEdgeId) {
        get().deleteEdgeById(selectedEdgeId);
      }
    },

    runAutoLayout: async (preset) => {
      const targetPreset = preset ?? get().layoutPreset;
      const presetMeta = LAYOUT_PRESET_META[targetPreset];
      const recommended = presetMeta.recommendedRouting;
      pushHistory(presetMeta.label);
      const laid = await autoLayoutVsm(get().nodes, get().edges, targetPreset);
      set({
        nodes: laid,
        layoutPreset: targetPreset,
        edgeRouting: recommended,
        dirty: true,
        toast: `已完成「${presetMeta.label}」排版，连线已联动切换为${EDGE_ROUTING_META[recommended].shortLabel}`,
      });
      scheduleRecalc();
    },

    alignSelectedNodesHorizontally: () => {
      const nodes = get().nodes;
      const selected = nodes.filter((n) => n.selected);
      if (selected.length < 2) return false;
      pushHistory('水平对齐节点');
      const getHeight = (n: Node<VsmNodeData>) =>
        n.measured?.height ?? getNodeFallbackSize(n.type).height;
      const avgCenterY =
        selected.reduce((acc, n) => acc + n.position.y + getHeight(n) / 2, 0) / selected.length;
      const selectedIds = new Set(selected.map((n) => n.id));
      set({
        nodes: nodes.map((n) =>
          selectedIds.has(n.id)
            ? { ...n, position: { ...n.position, y: Math.round(avgCenterY - getHeight(n) / 2) } }
            : n,
        ),
        dirty: true,
        toast: `已将 ${selected.length} 个节点水平对齐`,
      });
      scheduleRecalc();
      return true;
    },

    recordDragHistory: () => {
      pushHistory('拖动节点');
    },

    undo: () => {
      const { past, future, nodes, edges, edgeRouting, infoEdgeRouting, layoutPreset } = get();
      if (past.length === 0) return;
      editHistoryKey = null;
      const prev = past[past.length - 1];
      const curSnap: GraphSnapshot = {
        nodes: nodes.map((n) => ({ ...n, position: { ...n.position }, data: { ...n.data } })),
        edges: edges.map((e) => ({ ...e, data: e.data ? { ...e.data } : { flowKind: 'push' } })),
        edgeRouting,
        infoEdgeRouting,
        layoutPreset,
        label: prev.label,
      };
      set({
        nodes: prev.nodes,
        edges: prev.edges,
        edgeRouting: prev.edgeRouting ?? edgeRouting,
        infoEdgeRouting: prev.infoEdgeRouting ?? infoEdgeRouting,
        layoutPreset: prev.layoutPreset ?? layoutPreset,
        past: past.slice(0, -1),
        future: [curSnap, ...future].slice(0, MAX_HISTORY),
        selectedNodeId: null,
        selectedEdgeId: null,
        dirty: true,
        toast: prev.label ? `已撤销「${prev.label}」` : '已撤销上一步画布操作',
      });
      scheduleRecalc();
    },

    redo: () => {
      const { past, future, nodes, edges, edgeRouting, infoEdgeRouting, layoutPreset } = get();
      if (future.length === 0) return;
      editHistoryKey = null;
      const next = future[0];
      const curSnap: GraphSnapshot = {
        nodes: nodes.map((n) => ({ ...n, position: { ...n.position }, data: { ...n.data } })),
        edges: edges.map((e) => ({ ...e, data: e.data ? { ...e.data } : { flowKind: 'push' } })),
        edgeRouting,
        infoEdgeRouting,
        layoutPreset,
        label: next.label,
      };
      set({
        nodes: next.nodes,
        edges: next.edges,
        edgeRouting: next.edgeRouting ?? edgeRouting,
        infoEdgeRouting: next.infoEdgeRouting ?? infoEdgeRouting,
        layoutPreset: next.layoutPreset ?? layoutPreset,
        past: [...past.slice(-(MAX_HISTORY - 1)), curSnap],
        future: future.slice(1),
        selectedNodeId: null,
        selectedEdgeId: null,
        dirty: true,
        toast: next.label ? `已重做「${next.label}」` : '已重做画布操作',
      });
      scheduleRecalc();
    },

    recalcKpis: async () => {
      const cur = get().currentAlternative;
      if (!cur) return;
      const proj = get().projects.find((p) => p.id === get().currentProjectId);
      const shiftCalendars: Record<string, number> = {};
      for (const cal of proj?.shift_calendars ?? []) {
        shiftCalendars[cal.id] = cal.daily_working_sec;
      }
      try {
        const res = await api.calculateKpis({
          customer_demand_per_day: cur.customer_demand_per_day,
          available_time_sec_per_day: cur.available_time_sec_per_day,
          graph: toGraphDto(get().nodes, get().edges, {
            edgeRouting: get().edgeRouting,
            infoEdgeRouting: get().infoEdgeRouting,
            layoutPreset: get().layoutPreset,
          }),
          shift_calendars: shiftCalendars,
          products: proj?.products ?? [],
        });
        set({ kpis: res });
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        const now = Date.now();
        if (msg !== lastKpiErrMsg || now - lastKpiErrAt > 10000) {
          lastKpiErrMsg = msg;
          lastKpiErrAt = now;
          set({ error: msg });
        }
      }
    },

    loadComparison: async (baselineId) => {
      const projId = get().currentProjectId;
      if (!projId) return;
      if (!(await guardUnsaved('加载多方案静态对比', 'saved_snapshot'))) return;
      try {
        const cmp = await api.compareAlternatives(projId, baselineId);
        set({ compareData: cmp });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    loadSimComparison: async (opts) => {
      const projId = get().currentProjectId;
      if (!projId) return;
      if (!(await guardUnsaved('运行多方案仿真对比', 'saved_snapshot'))) return;
      set({ simComparing: true, error: null });
      try {
        const simDays = opts?.simDays ?? 10;
        const reps = opts?.replications ?? 3;
        const res = await api.compareSimulations(projId, {
          baseline_id: opts?.baselineId ?? null,
          use_latest_saved: opts?.useLatestSaved ?? true,
          config: {
            sim_days: simDays,
            warmup_days: Math.max(0, Math.min(2, Math.floor(simDays * 0.2))),
            replications: reps,
            base_seed: 42,
            ct_cv: 0.1,
            mttr_min: 20,
            enable_breakdowns: true,
            enable_rework: false,
            enable_backorder: true,
          },
        });
        set({ simCompareData: res });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ simComparing: false });
      }
    },

    importGraphJson: (payload) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      const { nodes, edges } = fromGraphDto(payload.graph);
      const meta = resolveGraphMeta(payload.graph.meta);
      set({
        currentAlternative: {
          ...cur,
          customer_demand_per_day: payload.customer_demand_per_day ?? cur.customer_demand_per_day,
          available_time_sec_per_day:
            payload.available_time_sec_per_day ?? cur.available_time_sec_per_day,
        },
        graphLoadSeq: get().graphLoadSeq + 1,
        nodes,
        edges,
        edgeRouting: meta.edgeRouting,
        infoEdgeRouting: meta.infoEdgeRouting,
        layoutPreset: meta.layoutPreset,
        dirty: true,
        toast: '已导入 JSON 图谱（点击保存后写入数据库）',
      });
      scheduleRecalc();
    },

    importExcelFile: async (file) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      if (!(await guardUnsaved('从 Excel 更新参数', 'discard'))) return;
      set({ loading: true, error: null });
      try {
        const updated = await api.importExcel(cur.id, file);
        const { nodes, edges } = fromGraphDto(updated.graph);
        set({
          currentAlternative: updated,
          graphLoadSeq: get().graphLoadSeq + 1,
          nodes,
          edges,
          dirty: false,
          toast: '已从 Excel 更新工序与库存参数',
        });
        await Promise.all([get().recalcKpis(), get().loadFieldData(updated.id)]);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    runSimulation: async (config) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      if (!(await guardUnsaved('运行离散仿真', 'saved_snapshot'))) return;
      set({
        simRunning: true,
        simJobId: null,
        simProgress: { completed: 0, total: config.replications, pct: 0 },
        error: null,
      });
      let activeJobId: string | null = null;
      try {
        const started = await api.startAsyncSimulation(cur.id, config);
        activeJobId = started.job_id;
        set({
          simJobId: started.job_id,
          simProgress: {
            completed: started.completed_reps,
            total: started.total_reps,
            pct: started.progress_pct,
          },
        });

        let job = started;
        while (job.status === 'pending' || job.status === 'running') {
          await new Promise<void>((resolve) => {
            window.setTimeout(resolve, 350);
          });
          if (get().simJobId !== activeJobId) return;
          job = await api.getSimulationJob(activeJobId);
          set({
            simProgress: {
              completed: job.completed_reps,
              total: job.total_reps,
              pct: job.progress_pct,
            },
          });
        }

        if (job.status === 'completed' && job.run) {
          const run = job.run;
          set((state) => ({
            simulationRuns: [run, ...state.simulationRuns].slice(0, 20),
            currentSimulation: run,
            showSimOverlay: true,
            toast: `离散仿真完成（${config.sim_days}天 × ${config.replications}次蒙特卡洛）`,
          }));
        } else if (job.status === 'cancelled') {
          set({ toast: '已取消离散仿真任务' });
        } else {
          set({ error: job.error || '离散仿真执行失败' });
        }
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        if (!activeJobId || get().simJobId === activeJobId) {
          set({ simRunning: false, simJobId: null, simProgress: null });
        }
      }
    },

    cancelSimulation: async () => {
      const jobId = get().simJobId;
      if (!jobId) return;
      try {
        await api.cancelSimulationJob(jobId);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    loadSimulations: async (altId) => {
      try {
        const runs = await api.listSimulations(altId);
        set({
          simulationRuns: runs,
          currentSimulation: runs[0] ?? null,
        });
      } catch {
        // 静默忽略初次历史加载失败
      }
    },

    selectSimulationRun: (runId) => {
      const found = get().simulationRuns.find((r) => r.id === runId) ?? null;
      set({ currentSimulation: found });
    },

    deleteSimulationRun: async (runId) => {
      try {
        await api.deleteSimulation(runId);
        set((state) => {
          const next = state.simulationRuns.filter((r) => r.id !== runId);
          return {
            simulationRuns: next,
            currentSimulation:
              state.currentSimulation?.id === runId ? (next[0] ?? null) : state.currentSimulation,
            toast: '已删除仿真记录',
          };
        });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    rerunSimulation: async (runId) => {
      const altId = get().currentAlternative?.id;
      if (!altId) return;
      try {
        const created = await api.rerunSimulation(runId);
        const runs = await api.listSimulations(altId);
        set({
          simulationRuns: runs,
          currentSimulation: runs.find((r) => r.id === created.id) ?? created,
          toast: '已按当时输入快照重跑仿真',
        });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    setShowSimOverlay: (show) => set({ showSimOverlay: show }),
    createShiftCalendar: async (name, workdays, shifts, activeDays) => {
      const projId = get().currentProjectId;
      if (!projId) return;
      try {
        await api.createShiftCalendar(projId, {
          name,
          workdays_per_week: workdays,
          active_days: activeDays,
          shifts,
        });
        const projects = await api.listProjects();
        set({ projects, toast: `已新增班次日历「${name}」` });
        scheduleRecalc();
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    updateShiftCalendar: async (calId, payload) => {
      try {
        await api.updateShiftCalendar(calId, payload);
        const projects = await api.listProjects();
        set({ projects, toast: '已更新班次日历' });
        scheduleRecalc();
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    deleteShiftCalendar: async (calId) => {
      try {
        await api.deleteShiftCalendar(calId);
        const projects = await api.listProjects();
        set({ projects, toast: '已删除班次日历' });
        scheduleRecalc();
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          const ok = await useUiStore.getState().openConfirm({
            title: '班次日历正在被引用',
            description: `${e.message}。确认清除这些节点的日历引用并强制删除？`,
            confirmLabel: '清除引用并删除',
            destructive: true,
          });
          if (!ok) return;
          try {
            await api.deleteShiftCalendar(calId, true);
            const projects = await api.listProjects();
            const curAlt = get().currentAlternative;
            set({
              projects,
              nodes: get().nodes.map((n) =>
                n.data.shiftCalendarId === calId
                  ? { ...n, data: { ...n.data, shiftCalendarId: undefined } }
                  : n,
              ),
              toast: '已清除节点引用并删除班次日历',
            });
            if (curAlt) scheduleRecalc();
            return;
          } catch (err2) {
            set({ error: err2 instanceof Error ? err2.message : String(err2) });
            return;
          }
        }
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    createSimvsmExampleProject: async () => {
      set({ loading: true, error: null });
      try {
        const proj = await api.createSimvsmExampleProject();
        const projects = await api.listProjects();
        set({ projects, toast: `已加载「${proj.name}」示例项目（含3个方案与VSM 4.0）` });
        await get().selectProject(proj.id);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    createMultiproductBranchProject: async () => {
      set({ loading: true, error: null });
      try {
        const proj = await api.createMultiproductBranchProject();
        const projects = await api.listProjects();
        set({ projects, toast: `已加载「${proj.name}」（多产品分流 + 溢出 + 外部占用）` });
        await get().selectProject(proj.id);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    createProduct: async (name, skuCode, dailyDemand, mixRatio) => {
      const projId = get().currentProjectId;
      if (!projId) return;
      try {
        await api.createProduct(projId, {
          name,
          sku_code: skuCode,
          daily_demand: dailyDemand,
          mix_ratio: mixRatio,
        });
        const projects = await api.listProjects();
        set({ projects, toast: `已新增产品族「${name}」` });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    deleteProduct: async (productId) => {
      try {
        await api.deleteProduct(productId);
        const projects = await api.listProjects();
        set({ projects, toast: '已删除产品族' });
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          const ok = await useUiStore.getState().openConfirm({
            title: '产品族正在被引用',
            description: `${e.message}。确认清除相关节点引用并强制删除？`,
            confirmLabel: '清除引用并删除',
            destructive: true,
          });
          if (!ok) return;
          try {
            await api.deleteProduct(productId, true);
            const projects = await api.listProjects();
            set({ projects, toast: '已清除节点引用并删除产品族' });
            const curAlt = get().currentAlternative;
            if (curAlt && !get().dirty) {
              await get().selectAlternative(curAlt.id);
            } else {
              scheduleRecalc();
            }
            return;
          } catch (err2) {
            set({ error: err2 instanceof Error ? err2.message : String(err2) });
            return;
          }
        }
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    updateProduct: async (productId, payload) => {
      try {
        const updated = await api.updateProduct(productId, payload);
        const projects = await api.listProjects();
        set({ projects, toast: `已更新产品族「${updated.name}」` });
      } catch (e) {
        // 只有「仍被节点引用」的 409 才提示同步迁移；重名、键冲突等 409 直接报错，避免误导性重试
        const isRefConflict =
          e instanceof ApiError && e.status === 409 && e.message.includes('正被以下节点引用');
        if (isRefConflict) {
          const ok = await useUiStore.getState().openConfirm({
            title: '产品族正在被引用',
            description: `${e.message}。确认同步迁移这些节点的引用（产品名、明细与换型矩阵）？`,
            confirmLabel: '同步引用并保存',
          });
          if (!ok) return;
          try {
            const updated = await api.updateProduct(productId, payload, true);
            const projects = await api.listProjects();
            set({ projects, toast: `已更新产品族「${updated.name}」并同步节点引用` });
            const curAlt = get().currentAlternative;
            if (curAlt && !get().dirty) {
              await get().selectAlternative(curAlt.id);
            } else {
              scheduleRecalc();
            }
            return;
          } catch (err2) {
            set({ error: err2 instanceof Error ? err2.message : String(err2) });
            return;
          }
        }
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    loadVsm4: async (altId) => {
      const targetId = altId ?? get().currentAlternative?.id;
      if (!targetId) return;
      set({ vsm4Loading: true });
      try {
        const data = await api.getVsm4(targetId);
        set({ vsm4Data: data, vsm4Dirty: false });
      } catch {
        // 忽略初次加载异常
      } finally {
        set({ vsm4Loading: false });
      }
    },

    setVsm4Model: (model) => {
      const prev = get().vsm4Data;
      if (!prev) return;
      set({
        vsm4Data: { ...prev, model },
        vsm4Dirty: true,
      });
    },

    saveVsm4: async () => {
      const cur = get().currentAlternative;
      const vsm4 = get().vsm4Data;
      if (!cur || !vsm4) return;
      set({ vsm4Loading: true, error: null });
      try {
        const saved = await api.saveVsm4(cur.id, vsm4.model);
        set({
          vsm4Data: saved,
          vsm4Dirty: false,
          toast: `VSM 4.0 信息流图已保存（数字化成熟度 ${saved.summary.digital_maturity_pct}%）`,
        });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ vsm4Loading: false });
      }
    },

    loadResilience: async (altId) => {
      const targetId = altId ?? get().currentAlternative?.id;
      if (!targetId) return;
      try {
        const list = await api.listResilience(targetId);
        set({
          resilienceScenarios: list,
          currentResilience: list[0] ?? null,
        });
      } catch {
        // 忽略初次加载异常
      }
    },

    runResilience: async (payload) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      if (!(await guardUnsaved('运行韧性情景分析', 'saved_snapshot'))) return;
      set({ resilienceRunning: true, error: null });
      try {
        const created = await api.runResilience(cur.id, payload);
        set((state) => ({
          resilienceScenarios: [created, ...state.resilienceScenarios],
          currentResilience: created,
          toast: `韧性情景「${created.name}」评估完成（得分 ${created.result.resilience_score}）`,
        }));
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ resilienceRunning: false });
      }
    },

    compareResilienceStrategies: async (payload) => {
      const cur = get().currentAlternative;
      if (!cur) return;
      if (!(await guardUnsaved('对比韧性应对策略', 'saved_snapshot'))) return;
      set({ resilienceComparing: true, error: null });
      try {
        const res = await api.compareResilienceStrategies(cur.id, payload);
        const best = res.items.reduce(
          (acc, curItem) =>
            curItem.result.resilience_score > acc.result.resilience_score ? curItem : acc,
          res.items[0],
        );
        set({
          resilienceCompare: res,
          toast: best
            ? `应对策略对比完成：最优「${best.strategy_label}」（评分 ${best.result.resilience_score}）`
            : '应对策略对比完成',
        });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ resilienceComparing: false });
      }
    },

    selectResilienceScenario: (id) => {
      const found = get().resilienceScenarios.find((s) => s.id === id) ?? null;
      set({ currentResilience: found });
    },

    deleteResilienceScenario: async (id) => {
      try {
        await api.deleteResilience(id);
        set((state) => {
          const next = state.resilienceScenarios.filter((s) => s.id !== id);
          return {
            resilienceScenarios: next,
            currentResilience:
              state.currentResilience?.id === id ? (next[0] ?? null) : state.currentResilience,
            toast: '已删除韧性情景记录',
          };
        });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    rerunResilienceScenario: async (id) => {
      const altId = get().currentAlternative?.id;
      if (!altId) return;
      try {
        const created = await api.rerunResilience(id);
        const list = await api.listResilience(altId);
        set({
          resilienceScenarios: list,
          currentResilience: list.find((s) => s.id === created.id) ?? created,
          toast: '已按当时输入快照重跑韧性情景',
        });
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    loadFieldData: async (altId) => {
      const targetId = altId ?? get().currentAlternative?.id;
      if (!targetId) return;
      try {
        const [evidences, checklist] = await Promise.all([
          api.listEvidence(targetId),
          api.getVerificationChecklist(targetId),
        ]);
        if (get().currentAlternative?.id === targetId) {
          set({ fieldEvidences: evidences, verificationChecklist: checklist });
        }
      } catch {
        // 静默忽略，不阻塞主画布流程
      }
    },

    importFieldCaptureFile: async (file, intoCurrentProject = false) => {
      const curProjId = get().currentProjectId;
      if (get().dirty && !(await guardUnsaved('导入现场采集包', 'discard'))) return;
      set({ loading: true, error: null });
      try {
        const targetProjId = intoCurrentProject && curProjId ? curProjId : undefined;
        const res = await api.importFieldCapture(file, targetProjId);
        const projects = await api.listProjects();
        set({
          projects,
          currentProjectId: res.project_id,
          compareData: null,
          simCompareData: null,
          toast: `已导入现场采集包（${res.imported_cards} 张卡，${res.imported_photos} 张照片，${res.imported_audios} 段语音；待核实 ${res.checklist.total_items} 项）`,
        });
        await get().selectAlternative(res.alternative.id);
        useUiStore.getState().setFieldChecklistOpen(true);
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      } finally {
        set({ loading: false });
      }
    },

    deleteFieldEvidence: async (evidenceId) => {
      const cur = get().currentAlternative;
      try {
        await api.deleteEvidence(evidenceId);
        set((state) => ({
          fieldEvidences: state.fieldEvidences.filter((ev) => ev.id !== evidenceId),
          toast: '已删除现场证据附件',
        }));
        if (cur) {
          void get().loadFieldData(cur.id);
        }
      } catch (e) {
        set({ error: e instanceof Error ? e.message : String(e) });
      }
    },

    clearToast: () => set({ toast: null, error: null }),
  };
});
