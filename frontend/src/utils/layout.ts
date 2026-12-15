import type { Edge, Node } from '@xyflow/react';
import type { VsmEdgeData, VsmNodeData } from '../types/vsm';

type ElkInstance = InstanceType<(typeof import('elkjs/lib/elk.bundled.js'))['default']>;
let elkPromise: Promise<ElkInstance> | null = null;

async function getElk(): Promise<ElkInstance> {
  if (!elkPromise) {
    elkPromise = import('elkjs/lib/elk.bundled.js').then((mod) => new mod.default());
  }
  return elkPromise;
}

const NODE_DIMENSIONS: Record<string, { width: number; height: number }> = {
  process: { width: 210, height: 158 },
  assembly_process: { width: 215, height: 162 },
  lead_process: { width: 175, height: 112 },
  inventory: { width: 132, height: 108 },
  supermarket: { width: 158, height: 104 },
  fifo_lane: { width: 162, height: 104 },
  supplier: { width: 175, height: 104 },
  customer: { width: 175, height: 104 },
  control: { width: 230, height: 74 },
  transport_node: { width: 165, height: 104 },
  internal_transport: { width: 165, height: 104 },
  heijunka: { width: 155, height: 86 },
  kaizen: { width: 148, height: 96 },
  comment: { width: 185, height: 90 },
  worker_pool: { width: 158, height: 84 },
};

const MATERIAL_KINDS = new Set(['push', 'pull', 'fifo', 'transport']);
const MAIN_CENTER_Y = 420;

/**
 * 经典 SimVSM 分层自动排版：
 * - 上层：生产控制中心（control）居中置顶，便于向各工序放射状直线下达排程
 * - 中层：供应商（左侧）与客户（右侧）分别与主干首尾节点垂直居中对齐
 * - 主干层：使用 elkjs layered 算法排出水平顺序，再统一对齐到主干中心线 MAIN_CENTER_Y，保证横向物料流完全水平笔直
 */
export async function autoLayoutVsm(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
): Promise<Node<VsmNodeData>[]> {
  const controlNodes = nodes.filter((n) => n.type === 'control');
  const supplierNodes = nodes.filter((n) => n.type === 'supplier');
  const customerNodes = nodes.filter((n) => n.type === 'customer');
  const mainNodes = nodes.filter(
    (n) =>
      n.type === 'process' ||
      n.type === 'assembly_process' ||
      n.type === 'lead_process' ||
      n.type === 'inventory' ||
      n.type === 'supermarket' ||
      n.type === 'fifo_lane' ||
      n.type === 'transport_node' ||
      n.type === 'internal_transport',
  );
  const annotationNodes = nodes.filter(
    (n) => n.type === 'heijunka' || n.type === 'kaizen' || n.type === 'comment' || n.type === 'worker_pool',
  );

  const mainIds = new Set(mainNodes.map((n) => n.id));
  const mainEdges = edges.filter(
    (e) =>
      MATERIAL_KINDS.has(e.data?.flowKind ?? 'push') &&
      mainIds.has(e.source) &&
      mainIds.has(e.target),
  );

  const posMap = new Map<string, { x: number; y: number }>();

  if (mainNodes.length > 0) {
    const elkGraph = {
      id: 'root',
      layoutOptions: {
        'elk.algorithm': 'layered',
        'elk.direction': 'RIGHT',
        'elk.spacing.nodeNode': '48',
        'elk.layered.spacing.nodeNodeBetweenLayers': '68',
        'elk.layered.nodePlacement.strategy': 'SIMPLE',
      },
      children: mainNodes.map((n) => {
        const dim = NODE_DIMENSIONS[n.type ?? 'process'] ?? { width: 180, height: 130 };
        return { id: n.id, width: dim.width, height: dim.height };
      }),
      edges: mainEdges.map((e) => ({
        id: e.id,
        sources: [e.source],
        targets: [e.target],
      })),
    };

    const elk = await getElk();
    const laid = await elk.layout(elkGraph);
    const mainById = new Map(mainNodes.map((n) => [n.id, n]));
    for (const child of laid.children ?? []) {
      const node = mainById.get(child.id);
      const dim = NODE_DIMENSIONS[node?.type ?? 'process'] ?? { width: 180, height: 130 };
      const x = Number.isFinite(child.x) ? Math.round((child.x ?? 0) + 60) : 60;
      posMap.set(child.id, {
        x,
        y: Math.round(MAIN_CENTER_Y - dim.height / 2),
      });
    }
  }

  let minCenterX = 126;
  let maxCenterX = 1200;
  if (mainNodes.length > 0) {
    const centers = mainNodes.map((n) => {
      const p = posMap.get(n.id) ?? n.position;
      const dim = NODE_DIMENSIONS[n.type ?? 'process'] ?? { width: 180, height: 130 };
      return p.x + dim.width / 2;
    });
    minCenterX = Math.min(...centers);
    maxCenterX = Math.max(...centers);
  }
  const streamCenterX = Math.round((minCenterX + maxCenterX) / 2);

  supplierNodes.forEach((n, idx) => {
    const dim = NODE_DIMENSIONS.supplier;
    posMap.set(n.id, {
      x: Math.max(20, Math.round(minCenterX - dim.width / 2)),
      y: 150 + idx * 120,
    });
  });
  customerNodes.forEach((n, idx) => {
    const dim = NODE_DIMENSIONS.customer;
    posMap.set(n.id, {
      x: Math.round(maxCenterX - dim.width / 2),
      y: 150 + idx * 120,
    });
  });
  controlNodes.forEach((n, idx) => {
    const dim = NODE_DIMENSIONS.control;
    posMap.set(n.id, {
      x: Math.round(streamCenterX - dim.width / 2 + idx * 260),
      y: 28,
    });
  });
  annotationNodes.forEach((n, idx) => {
    posMap.set(n.id, {
      x: Math.round(minCenterX + 120 + idx * 210),
      y: 195,
    });
  });

  return nodes.map((n) => ({
    ...n,
    position: posMap.get(n.id) ?? n.position,
  }));
}
