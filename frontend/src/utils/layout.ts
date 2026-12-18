import type { Edge, Node } from '@xyflow/react';
import type { EdgeRoutingMode, LayoutPreset, VsmEdgeData, VsmNodeData } from '../types/vsm';

type ElkInstance = InstanceType<(typeof import('elkjs/lib/elk.bundled.js'))['default']>;
let elkPromise: Promise<ElkInstance> | null = null;

async function getElk(): Promise<ElkInstance> {
  if (!elkPromise) {
    elkPromise = import('elkjs/lib/elk.bundled.js').then((mod) => new mod.default());
  }
  return elkPromise;
}

export const LAYOUT_PRESET_META: Record<
  LayoutPreset,
  {
    label: string;
    shortLabel: string;
    description: string;
    recommendedRouting: EdgeRoutingMode;
  }
> = {
  classic: {
    label: '经典 VSM 方式',
    shortLabel: '经典 VSM',
    description: '上层控制中心、左右供需锚点、中间主干对齐（推荐直连）',
    recommendedRouting: 'straight',
  },
  logistics_flow: {
    label: '物流走向方式',
    shortLabel: '物流走向',
    description: '全物料流正交分层左→右展开分流与汇合树（推荐直角折线）',
    recommendedRouting: 'orthogonal',
  },
  order_driven: {
    label: '订单驱动（反向拉动）',
    shortLabel: '订单驱动',
    description: '以客户交付为右端锚点逆向定层，支线按齐套交期右对齐（推荐圆角折线）',
    recommendedRouting: 'smoothstep',
  },
  product_swimlane: {
    label: '产品线泳道方式',
    shortLabel: '产品泳道',
    description: '按产品族或供料支线切分平行水平轨道，共享工位居中跨轨（推荐直角折线）',
    recommendedRouting: 'orthogonal',
  },
};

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
const MATERIAL_TYPES = new Set([
  'supplier',
  'customer',
  'transport_node',
  'internal_transport',
  'inventory',
  'supermarket',
  'fifo_lane',
  'process',
  'assembly_process',
  'lead_process',
]);
const MAIN_CENTER_Y = 420;

function getDim(node: Node<VsmNodeData>): { width: number; height: number } {
  const fallback = NODE_DIMENSIONS[node.type ?? 'process'] ?? { width: 180, height: 130 };
  return {
    width: node.measured?.width ?? fallback.width,
    height: node.measured?.height ?? fallback.height,
  };
}

function getMaterialEdges(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  scopeIds?: Set<string>,
): Edge<VsmEdgeData>[] {
  const idSet = scopeIds ?? new Set(nodes.filter((n) => MATERIAL_TYPES.has(n.type ?? '')).map((n) => n.id));
  return edges.filter(
    (e) =>
      MATERIAL_KINDS.has(e.data?.flowKind ?? 'push') &&
      idSet.has(e.source) &&
      idSet.has(e.target) &&
      e.source !== e.target,
  );
}

/**
 * 构建无环物料流 DAG（自动跳过造成环路的回流/返工边），返回拓扑序。
 */
function buildAcyclicMaterialOrder(
  matNodes: Node<VsmNodeData>[],
  matEdges: Edge<VsmEdgeData>[],
): { topoOrder: string[]; dagEdges: Array<{ source: string; target: string }> } {
  const ids = matNodes.map((n) => n.id);
  const posById = new Map(matNodes.map((n) => [n.id, n.position]));
  const adj = new Map<string, string[]>();
  for (const id of ids) adj.set(id, []);
  for (const e of matEdges) {
    adj.get(e.source)?.push(e.target);
  }

  // DFS 标记回边，剔除返工环路
  const state = new Map<string, 0 | 1 | 2>();
  const backEdges = new Set<string>();
  const visit = (u: string) => {
    state.set(u, 1);
    for (const v of adj.get(u) ?? []) {
      const st = state.get(v) ?? 0;
      if (st === 1) {
        backEdges.add(`${u}::${v}`);
      } else if (st === 0) {
        visit(v);
      }
    }
    state.set(u, 2);
  };
  const sortedIds = [...ids].sort((a, b) => (posById.get(a)?.x ?? 0) - (posById.get(b)?.x ?? 0));
  for (const id of sortedIds) {
    if ((state.get(id) ?? 0) === 0) visit(id);
  }

  const dagEdges: Array<{ source: string; target: string }> = [];
  const seen = new Set<string>();
  const indeg = new Map<string, number>();
  const dagAdj = new Map<string, string[]>();
  for (const id of ids) {
    indeg.set(id, 0);
    dagAdj.set(id, []);
  }
  for (const e of matEdges) {
    const key = `${e.source}::${e.target}`;
    if (backEdges.has(key) || seen.has(key)) continue;
    seen.add(key);
    dagEdges.push({ source: e.source, target: e.target });
    dagAdj.get(e.source)?.push(e.target);
    indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
  }

  const queue: string[] = ids.filter((id) => (indeg.get(id) ?? 0) === 0);
  const topoOrder: string[] = [];
  while (queue.length > 0) {
    const u = queue.shift()!;
    topoOrder.push(u);
    for (const v of dagAdj.get(u) ?? []) {
      const nextDeg = (indeg.get(v) ?? 1) - 1;
      indeg.set(v, nextDeg);
      if (nextDeg === 0) queue.push(v);
    }
  }
  for (const id of ids) {
    if (!topoOrder.includes(id)) topoOrder.push(id);
  }
  return { topoOrder, dagEdges };
}

function computeMaterialBounds(
  nodes: Node<VsmNodeData>[],
  posMap: Map<string, { x: number; y: number }>,
): { minX: number; maxX: number; minY: number; maxY: number; centerX: number } {
  const matNodes = nodes.filter((n) => MATERIAL_TYPES.has(n.type ?? '') && posMap.has(n.id));
  if (matNodes.length === 0) {
    return { minX: 60, maxX: 1100, minY: 200, maxY: 500, centerX: 580 };
  }
  let minX = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const n of matNodes) {
    const p = posMap.get(n.id)!;
    const dim = getDim(n);
    minX = Math.min(minX, p.x);
    maxX = Math.max(maxX, p.x + dim.width);
    minY = Math.min(minY, p.y);
    maxY = Math.max(maxY, p.y + dim.height);
  }
  return { minX, maxX, minY, maxY, centerX: Math.round((minX + maxX) / 2) };
}

function placeNonMaterialNodes(
  nodes: Node<VsmNodeData>[],
  posMap: Map<string, { x: number; y: number }>,
  opts?: { controlBiasRatio?: number },
): void {
  const bounds = computeMaterialBounds(nodes, posMap);
  const bias = opts?.controlBiasRatio ?? 0.5;
  const controlAnchorX = Math.round(bounds.minX + (bounds.maxX - bounds.minX) * bias);

  const controls = nodes.filter((n) => n.type === 'control');
  const heijunkas = nodes.filter((n) => n.type === 'heijunka');
  const pools = nodes.filter((n) => n.type === 'worker_pool');
  const notes = nodes.filter((n) => n.type === 'kaizen' || n.type === 'comment');

  controls.forEach((n, idx) => {
    const dim = getDim(n);
    posMap.set(n.id, {
      x: Math.round(controlAnchorX - dim.width / 2 + idx * 260),
      y: 28,
    });
  });

  heijunkas.forEach((n, idx) => {
    const dim = getDim(n);
    posMap.set(n.id, {
      x: Math.round(bounds.minX + 120 + idx * (dim.width + 40)),
      y: 36,
    });
  });

  const poolY = Math.max(540, Math.round(bounds.maxY + 52));
  pools.forEach((n, idx) => {
    posMap.set(n.id, {
      x: Math.round(bounds.minX + 80 + idx * 220),
      y: poolY,
    });
  });

  const noteY = Math.max(125, Math.round(bounds.minY - 115));
  notes.forEach((n, idx) => {
    posMap.set(n.id, {
      x: Math.round(bounds.minX + 180 + idx * 220),
      y: noteY,
    });
  });
}

async function layoutClassic(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
): Promise<Map<string, { x: number; y: number }>> {
  const supplierNodes = nodes.filter((n) => n.type === 'supplier');
  const customerNodes = nodes.filter((n) => n.type === 'customer');
  const mainNodes = nodes.filter(
    (n) => MATERIAL_TYPES.has(n.type ?? '') && n.type !== 'supplier' && n.type !== 'customer',
  );
  const mainIds = new Set(mainNodes.map((n) => n.id));
  const mainEdges = getMaterialEdges(nodes, edges, mainIds);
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
        const dim = getDim(n);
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
    const children = laid.children ?? [];
    const ys = children.map((c) => c.y ?? 0);
    const ySpan = ys.length > 0 ? Math.max(...ys) - Math.min(...ys) : 0;
    const minElkY = ys.length > 0 ? Math.min(...ys) : 0;
    const maxElkBottom =
      children.length > 0
        ? Math.max(...children.map((c) => (c.y ?? 0) + (c.height ?? 130)))
        : 130;
    const elkCenterY = (minElkY + maxElkBottom) / 2;
    const mainById = new Map(mainNodes.map((n) => [n.id, n]));

    for (const child of children) {
      const node = mainById.get(child.id);
      const dim = node ? getDim(node) : { width: 180, height: 130 };
      const x = Number.isFinite(child.x) ? Math.round((child.x ?? 0) + 60) : 60;
      const y =
        ySpan < 40
          ? Math.round(MAIN_CENTER_Y - dim.height / 2)
          : Math.round(MAIN_CENTER_Y + ((child.y ?? 0) - elkCenterY));
      posMap.set(child.id, { x, y: Math.max(150, y) });
    }
  }

  let minCenterX = 140;
  let maxCenterX = 1150;
  if (mainNodes.length > 0) {
    const centers = mainNodes.map((n) => {
      const p = posMap.get(n.id) ?? n.position;
      return p.x + getDim(n).width / 2;
    });
    minCenterX = Math.min(...centers);
    maxCenterX = Math.max(...centers);
  }

  supplierNodes.forEach((n, idx) => {
    const dim = getDim(n);
    posMap.set(n.id, {
      x: Math.max(20, Math.round(minCenterX - dim.width / 2)),
      y: 150 + idx * 135,
    });
  });
  customerNodes.forEach((n, idx) => {
    const dim = getDim(n);
    posMap.set(n.id, {
      x: Math.round(maxCenterX - dim.width / 2),
      y: 150 + idx * 135,
    });
  });

  placeNonMaterialNodes(nodes, posMap, { controlBiasRatio: 0.5 });
  return posMap;
}

async function layoutLogisticsFlow(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
): Promise<Map<string, { x: number; y: number }>> {
  const matNodes = nodes.filter((n) => MATERIAL_TYPES.has(n.type ?? ''));
  const matIds = new Set(matNodes.map((n) => n.id));
  const matEdges = getMaterialEdges(nodes, edges, matIds);
  const posMap = new Map<string, { x: number; y: number }>();

  if (matNodes.length > 0) {
    const elkGraph = {
      id: 'root',
      layoutOptions: {
        'elk.algorithm': 'layered',
        'elk.direction': 'RIGHT',
        'elk.edgeRouting': 'ORTHOGONAL',
        'elk.spacing.nodeNode': '64',
        'elk.layered.spacing.nodeNodeBetweenLayers': '88',
        'elk.layered.nodePlacement.strategy': 'NETWORK_SIMPLEX',
      },
      children: matNodes.map((n) => {
        const dim = getDim(n);
        return { id: n.id, width: dim.width, height: dim.height };
      }),
      edges: matEdges.map((e) => ({
        id: e.id,
        sources: [e.source],
        targets: [e.target],
      })),
    };

    const elk = await getElk();
    const laid = await elk.layout(elkGraph);
    for (const child of laid.children ?? []) {
      const x = Number.isFinite(child.x) ? Math.round((child.x ?? 0) + 60) : 60;
      const y = Number.isFinite(child.y) ? Math.round((child.y ?? 0) + 175) : 220;
      posMap.set(child.id, { x, y });
    }
  }

  placeNonMaterialNodes(nodes, posMap, { controlBiasRatio: 0.5 });
  return posMap;
}

function layoutOrderDriven(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
): Map<string, { x: number; y: number }> {
  const matNodes = nodes.filter((n) => MATERIAL_TYPES.has(n.type ?? ''));
  const matIds = new Set(matNodes.map((n) => n.id));
  const matEdges = getMaterialEdges(nodes, edges, matIds);
  const posMap = new Map<string, { x: number; y: number }>();
  if (matNodes.length === 0) {
    placeNonMaterialNodes(nodes, posMap, { controlBiasRatio: 0.62 });
    return posMap;
  }

  const { topoOrder, dagEdges } = buildAcyclicMaterialOrder(matNodes, matEdges);
  const nodeMap = new Map(matNodes.map((n) => [n.id, n]));
  const fwdAdj = new Map<string, string[]>();
  for (const id of topoOrder) fwdAdj.set(id, []);
  for (const e of dagEdges) fwdAdj.get(e.source)?.push(e.target);

  // 逆向定层：customer 与末端节点锚定最右侧（revLayer = 0），向上游逆推最大距离
  const revLayer = new Map<string, number>();
  for (let i = topoOrder.length - 1; i >= 0; i -= 1) {
    const u = topoOrder[i];
    const children = fwdAdj.get(u) ?? [];
    if (children.length === 0 || nodeMap.get(u)?.type === 'customer') {
      revLayer.set(u, 0);
    } else {
      let maxChild = 0;
      for (const v of children) {
        maxChild = Math.max(maxChild, (revLayer.get(v) ?? 0) + 1);
      }
      revLayer.set(u, maxChild);
    }
  }

  const maxRev = Math.max(0, ...revLayer.values());
  const cols = new Map<number, Node<VsmNodeData>[]>();
  for (const id of topoOrder) {
    const col = maxRev - (revLayer.get(id) ?? 0);
    const list = cols.get(col) ?? [];
    const node = nodeMap.get(id);
    if (node) list.push(node);
    cols.set(col, list);
  }

  const colGap = 250;
  const rowGap = 52;
  const colCenterY = new Map<string, number>();

  // 从最右列向左布局，每列节点按其下游平均 Y 排序，保证拉动路径垂直对齐
  for (let col = maxRev; col >= 0; col -= 1) {
    const colNodes = cols.get(col) ?? [];
    if (colNodes.length === 0) continue;
    colNodes.sort((a, b) => {
      const avgY = (nid: string) => {
        const targets = (fwdAdj.get(nid) ?? []).filter((tid) => colCenterY.has(tid));
        if (targets.length === 0) return nodeMap.get(nid)?.position.y ?? MAIN_CENTER_Y;
        return targets.reduce((acc, tid) => acc + (colCenterY.get(tid) ?? MAIN_CENTER_Y), 0) / targets.length;
      };
      return avgY(a.id) - avgY(b.id);
    });

    const totalH =
      colNodes.reduce((acc, n) => acc + getDim(n).height, 0) +
      Math.max(0, colNodes.length - 1) * rowGap;
    let curY = Math.max(160, Math.round(MAIN_CENTER_Y - totalH / 2));
    const colX = 60 + col * colGap;
    for (const n of colNodes) {
      const dim = getDim(n);
      posMap.set(n.id, { x: colX, y: curY });
      colCenterY.set(n.id, curY + dim.height / 2);
      curY += dim.height + rowGap;
    }
  }

  placeNonMaterialNodes(nodes, posMap, { controlBiasRatio: 0.62 });
  return posMap;
}

function getExplicitNodeProducts(node: Node<VsmNodeData>): string[] {
  const out: string[] = [];
  const entries = node.data.productEntries;
  if (Array.isArray(entries)) {
    for (const item of entries) {
      const pn = String(item?.productName ?? '').trim();
      if (pn && !out.includes(pn)) out.push(pn);
    }
  }
  const single = String(node.data.productName ?? '').trim();
  if (single && out.length === 0) {
    out.push(single);
  }
  return out;
}

function layoutProductSwimlane(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
): Map<string, { x: number; y: number }> {
  const matNodes = nodes.filter((n) => MATERIAL_TYPES.has(n.type ?? ''));
  const matIds = new Set(matNodes.map((n) => n.id));
  const matEdges = getMaterialEdges(nodes, edges, matIds);
  const posMap = new Map<string, { x: number; y: number }>();
  if (matNodes.length === 0) {
    placeNonMaterialNodes(nodes, posMap, { controlBiasRatio: 0.5 });
    return posMap;
  }

  const { topoOrder, dagEdges } = buildAcyclicMaterialOrder(matNodes, matEdges);
  const nodeMap = new Map(matNodes.map((n) => [n.id, n]));
  const fwdAdj = new Map<string, string[]>();
  const revAdj = new Map<string, string[]>();
  for (const id of topoOrder) {
    fwdAdj.set(id, []);
    revAdj.set(id, []);
  }
  for (const e of dagEdges) {
    fwdAdj.get(e.source)?.push(e.target);
    revAdj.get(e.target)?.push(e.source);
  }

  // 计算正向拓扑列
  const colMap = new Map<string, number>();
  for (const u of topoOrder) {
    const c = colMap.get(u) ?? 0;
    colMap.set(u, c);
    for (const v of fwdAdj.get(u) ?? []) {
      colMap.set(v, Math.max(colMap.get(v) ?? 0, c + 1));
    }
  }

  // 判断按产品名分轨还是按并行分支源头分轨
  const explicitSetByNode = new Map<string, Set<string>>();
  const allProducts: string[] = [];
  for (const n of matNodes) {
    const prods = getExplicitNodeProducts(n);
    if (prods.length > 0) {
      explicitSetByNode.set(n.id, new Set(prods));
      for (const p of prods) {
        if (!allProducts.includes(p)) allProducts.push(p);
      }
    }
  }

  const trackKeys: string[] = [];
  const nodeTracks = new Map<string, string>();

  if (allProducts.length >= 2) {
    trackKeys.push(...allProducts);
    for (const id of topoOrder) {
      const explicit = explicitSetByNode.get(id);
      if (explicit && explicit.size === 1) {
        nodeTracks.set(id, Array.from(explicit)[0]);
      } else if (explicit && explicit.size > 1) {
        nodeTracks.set(id, '__shared__');
      } else {
        const neighborTracks = new Set<string>();
        for (const pid of [...(revAdj.get(id) ?? []), ...(fwdAdj.get(id) ?? [])]) {
          const t = nodeTracks.get(pid);
          if (t && t !== '__shared__') neighborTracks.add(t);
        }
        nodeTracks.set(
          id,
          neighborTracks.size === 1 ? Array.from(neighborTracks)[0] : '__shared__',
        );
      }
    }
  } else {
    // 退化为按供料起点支线分轨：单源独占进对应轨道，多源汇合节点进共享中轨
    const roots = topoOrder.filter((id) => (revAdj.get(id)?.length ?? 0) === 0);
    const reachFrom = new Map<string, Set<string>>();
    for (const id of topoOrder) reachFrom.set(id, new Set());
    for (const r of roots) {
      const q = [r];
      const visited = new Set([r]);
      while (q.length > 0) {
        const cur = q.shift()!;
        reachFrom.get(cur)?.add(r);
        for (const nxt of fwdAdj.get(cur) ?? []) {
          if (!visited.has(nxt)) {
            visited.add(nxt);
            q.push(nxt);
          }
        }
      }
    }
    if (roots.length >= 2) {
      trackKeys.push(...roots);
      for (const id of topoOrder) {
        const set = reachFrom.get(id);
        if (set && set.size === 1) {
          nodeTracks.set(id, Array.from(set)[0]);
        } else {
          nodeTracks.set(id, '__shared__');
        }
      }
    } else {
      trackKeys.push('__default__');
      for (const id of topoOrder) nodeTracks.set(id, '__default__');
    }
  }

  const laneSpacing = 210;
  const baseLaneY = 200;
  const trackCenterY = new Map<string, number>();
  trackKeys.forEach((tk, idx) => {
    trackCenterY.set(tk, baseLaneY + idx * laneSpacing);
  });
  const sharedCenterY =
    trackKeys.length > 1
      ? baseLaneY + ((trackKeys.length - 1) * laneSpacing) / 2
      : baseLaneY;
  trackCenterY.set('__shared__', sharedCenterY);

  // 同轨同列避免重叠
  const slotCounts = new Map<string, number>();
  const colGap = 250;
  for (const id of topoOrder) {
    const node = nodeMap.get(id);
    if (!node) continue;
    const dim = getDim(node);
    const col = colMap.get(id) ?? 0;
    const tk = nodeTracks.get(id) ?? '__shared__';
    const slotKey = `${col}::${tk}`;
    const idxInSlot = slotCounts.get(slotKey) ?? 0;
    slotCounts.set(slotKey, idxInSlot + 1);

    const cy = (trackCenterY.get(tk) ?? sharedCenterY) + idxInSlot * 165;
    posMap.set(id, {
      x: 60 + col * colGap,
      y: Math.max(150, Math.round(cy - dim.height / 2)),
    });
  }

  placeNonMaterialNodes(nodes, posMap, { controlBiasRatio: 0.5 });
  return posMap;
}

/**
 * 按选定排版预设对 VSM 画布节点进行自动布局：
 * - classic：经典 SimVSM 三层布局（修复多分支垂直重叠）
 * - logistics_flow：全物料流左→右正交分层
 * - order_driven：客户右端锚点逆向拉动对齐
 * - product_swimlane：按产品族/供料支线切分水平泳道
 */
export async function autoLayoutVsm(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  preset: LayoutPreset = 'classic',
): Promise<Node<VsmNodeData>[]> {
  let posMap: Map<string, { x: number; y: number }>;
  if (preset === 'logistics_flow') {
    posMap = await layoutLogisticsFlow(nodes, edges);
  } else if (preset === 'order_driven') {
    posMap = layoutOrderDriven(nodes, edges);
  } else if (preset === 'product_swimlane') {
    posMap = layoutProductSwimlane(nodes, edges);
  } else {
    posMap = await layoutClassic(nodes, edges);
  }

  return nodes.map((n) => ({
    ...n,
    position: posMap.get(n.id) ?? n.position,
  }));
}
