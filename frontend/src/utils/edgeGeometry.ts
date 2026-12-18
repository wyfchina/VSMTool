import type { Edge, InternalNode, Node } from '@xyflow/react';
import type {
  EdgeRoutingMode,
  EdgeRoutingOverride,
  FlowKind,
  InfoEdgeRoutingPolicy,
  VsmEdgeData,
  VsmNodeData,
} from '../types/vsm';

export const MATERIAL_NODE_TYPES = new Set([
  'supplier',
  'transport_node',
  'internal_transport',
  'process',
  'assembly_process',
  'lead_process',
  'inventory',
  'supermarket',
  'fifo_lane',
  'customer',
]);

export const MATERIAL_FLOW_KINDS = new Set<FlowKind>(['push', 'pull', 'fifo', 'transport']);

export interface Point {
  x: number;
  y: number;
}

export interface StraightEdgeGeometry {
  sx: number;
  sy: number;
  tx: number;
  ty: number;
  angleDeg: number;
  labelX: number;
  labelY: number;
}

export interface NodeBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface ComputedEdgePath extends StraightEdgeGeometry {
  path: string;
}

export const EDGE_ROUTING_META: Record<
  EdgeRoutingMode,
  { label: string; shortLabel: string; hint: string }
> = {
  straight: { label: '直连（经典直线）', shortLabel: '直连', hint: '紧绷直线，电子信息流保留闪电折角' },
  orthogonal: { label: '直角折线（90° 正交）', shortLabel: '直角折线', hint: '90° 正交走线，回流边自动下方绕行' },
  smoothstep: { label: '圆角折线（平滑拐角）', shortLabel: '圆角折线', hint: '带圆角过渡的正交走线，回流边下方绕行' },
  bezier: { label: '平滑曲线（贝塞尔）', shortLabel: '曲线', hint: '三次贝塞尔平滑连线，适合高密度连线' },
};

export function resolveEffectiveEdgeRouting(
  globalRouting: EdgeRoutingMode,
  infoPolicy: InfoEdgeRoutingPolicy,
  isInfoFlow: boolean,
  override?: EdgeRoutingOverride,
): EdgeRoutingMode {
  if (override && override !== 'inherit') {
    return override;
  }
  if (isInfoFlow && infoPolicy === 'straight') {
    return 'straight';
  }
  return globalRouting;
}

const FALLBACK_DIMS: Record<string, { width: number; height: number }> = {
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

function getNodeBox(node: InternalNode): { x: number; y: number; w: number; h: number } {
  const fallback = FALLBACK_DIMS[node.type ?? 'process'] ?? { width: 180, height: 110 };
  const w = node.measured?.width ?? fallback.width;
  const h = node.measured?.height ?? fallback.height;
  const x = node.internals.positionAbsolute.x;
  const y = node.internals.positionAbsolute.y;
  return { x, y, w, h };
}

/**
 * 计算从矩形 box 中心射向目标点 target 的射线与矩形边界的交点（带留白，避免箭头刺入边框）。
 */
function intersectRectBorder(
  box: { x: number; y: number; w: number; h: number },
  target: Point,
  pad = 2,
): Point {
  const cx = box.x + box.w / 2;
  const cy = box.y + box.h / 2;
  const dx = target.x - cx;
  const dy = target.y - cy;

  if (Math.abs(dx) < 1e-6 && Math.abs(dy) < 1e-6) {
    return { x: cx, y: cy };
  }

  const hw = box.w / 2 + pad;
  const hh = box.h / 2 + pad;

  const scaleX = Math.abs(dx) > 1e-6 ? hw / Math.abs(dx) : Number.POSITIVE_INFINITY;
  const scaleY = Math.abs(dy) > 1e-6 ? hh / Math.abs(dy) : Number.POSITIVE_INFINITY;
  const t = Math.min(scaleX, scaleY);

  return {
    x: cx + dx * t,
    y: cy + dy * t,
  };
}

/**
 * SimVSM 风格直连几何计算：
 * 1. 控制中心向下发出的信息流（dy > 45）：在控制中心底边均匀扇形展开，直连目标节点顶边中点。
 * 2. 向上反馈给控制中心的信息流（dy < -45）：从源节点顶边中点直连控制中心底边。
 * 3. 同行物料流（垂直中心差 < 65px）：强制左右边框中点水平直连，保证主干道平直清晰。
 * 4. 同列上下连线（水平中心差 < 75px）：强制底/顶中点垂直直连（如供应商 -> 原料仓、成品仓 -> 客户）。
 * 5. 其它任意位置关系：自动计算双矩形边框精确交点，始终保持紧绷直线，不绕弯。
 */
export function computeSimVsmEdgeGeometry(
  sourceNode: InternalNode,
  targetNode: InternalNode,
  isInfoFlow: boolean,
  fanIndex = 0,
  fanTotal = 1,
): StraightEdgeGeometry {
  return computeStraightGeometryFromBoxes(
    getNodeBox(sourceNode),
    getNodeBox(targetNode),
    sourceNode.type,
    targetNode.type,
    isInfoFlow,
    fanIndex,
    fanTotal,
  );
}

function computeStraightGeometryFromBoxes(
  s: NodeBox,
  t: NodeBox,
  sourceType: string | undefined,
  targetType: string | undefined,
  isInfoFlow: boolean,
  fanIndex = 0,
  fanTotal = 1,
): StraightEdgeGeometry {
  const sc = { x: s.x + s.w / 2, y: s.y + s.h / 2 };
  const tc = { x: t.x + t.w / 2, y: t.y + t.h / 2 };

  const dx = tc.x - sc.x;
  const dy = tc.y - sc.y;

  let p1: Point;
  let p2: Point;

  if (isInfoFlow && sourceType === 'control' && dy > 45) {
    const ratio = fanTotal > 1 ? (fanIndex + 1) / (fanTotal + 1) : 0.5;
    const spreadStart = s.x + s.w * 0.18;
    const spreadWidth = s.w * 0.64;
    p1 = { x: spreadStart + spreadWidth * ratio, y: s.y + s.h + 2 };
    p2 = { x: tc.x, y: t.y - 3 };
  } else if (isInfoFlow && targetType === 'control' && dy < -45) {
    p1 = { x: sc.x, y: s.y - 2 };
    const ratio = fanTotal > 1 ? (fanIndex + 1) / (fanTotal + 1) : 0.5;
    p2 = { x: t.x + t.w * (0.2 + 0.6 * ratio), y: t.y + t.h + 3 };
  } else if (!isInfoFlow && Math.abs(dy) < 65 && Math.abs(dx) > 40) {
    if (dx > 0) {
      p1 = { x: s.x + s.w + 2, y: sc.y };
      p2 = { x: t.x - 3, y: tc.y };
    } else {
      p1 = { x: s.x - 2, y: sc.y };
      p2 = { x: t.x + t.w + 3, y: tc.y };
    }
  } else if (Math.abs(dx) < 75 && Math.abs(dy) > 40) {
    if (dy > 0) {
      p1 = { x: sc.x, y: s.y + s.h + 2 };
      p2 = { x: tc.x, y: t.y - 3 };
    } else {
      p1 = { x: sc.x, y: s.y - 2 };
      p2 = { x: tc.x, y: t.y + t.h + 3 };
    }
  } else {
    p1 = intersectRectBorder(s, tc, 2);
    p2 = intersectRectBorder(t, sc, 3);
  }

  const vx = p2.x - p1.x;
  const vy = p2.y - p1.y;
  let angleDeg = (Math.atan2(vy, vx) * 180) / Math.PI;
  if (angleDeg > 90) angleDeg -= 180;
  if (angleDeg < -90) angleDeg += 180;

  return {
    sx: p1.x,
    sy: p1.y,
    tx: p2.x,
    ty: p2.y,
    angleDeg,
    labelX: (p1.x + p2.x) / 2,
    labelY: (p1.y + p2.y) / 2,
  };
}

function dedupeWaypoints(pts: Point[]): Point[] {
  const out: Point[] = [];
  for (const pt of pts) {
    const prev = out[out.length - 1];
    if (!prev || Math.hypot(pt.x - prev.x, pt.y - prev.y) > 0.5) {
      out.push(pt);
    }
  }
  return out;
}

function buildPolylinePath(rawPts: Point[], smooth: boolean): string {
  const pts = dedupeWaypoints(rawPts);
  if (pts.length === 0) return '';
  if (pts.length === 1) return `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
  if (!smooth || pts.length === 2) {
    return pts
      .map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
      .join(' ');
  }

  const parts: string[] = [`M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`];
  for (let i = 1; i < pts.length - 1; i += 1) {
    const prev = pts[i - 1];
    const cur = pts[i];
    const next = pts[i + 1];
    const dx1 = prev.x - cur.x;
    const dy1 = prev.y - cur.y;
    const dx2 = next.x - cur.x;
    const dy2 = next.y - cur.y;
    const d1 = Math.hypot(dx1, dy1);
    const d2 = Math.hypot(dx2, dy2);
    const r = Math.min(8, d1 / 2, d2 / 2);
    if (r < 1) {
      parts.push(`L ${cur.x.toFixed(1)} ${cur.y.toFixed(1)}`);
      continue;
    }
    const cross = Math.abs((dx1 / d1) * (dy2 / d2) - (dy1 / d1) * (dx2 / d2));
    if (cross < 0.05) {
      parts.push(`L ${cur.x.toFixed(1)} ${cur.y.toFixed(1)}`);
      continue;
    }
    const p1x = cur.x + (dx1 / d1) * r;
    const p1y = cur.y + (dy1 / d1) * r;
    const p2x = cur.x + (dx2 / d2) * r;
    const p2y = cur.y + (dy2 / d2) * r;
    parts.push(`L ${p1x.toFixed(1)} ${p1y.toFixed(1)}`);
    parts.push(`Q ${cur.x.toFixed(1)} ${cur.y.toFixed(1)} ${p2x.toFixed(1)} ${p2y.toFixed(1)}`);
  }
  const last = pts[pts.length - 1];
  parts.push(`L ${last.x.toFixed(1)} ${last.y.toFixed(1)}`);
  return parts.join(' ');
}

export function computeEdgePathFromBoxes(
  s: NodeBox,
  t: NodeBox,
  options: {
    sourceType?: string;
    targetType?: string;
    flowKind: FlowKind;
    isInfoFlow: boolean;
    routing: EdgeRoutingMode;
    fanIndex?: number;
    fanTotal?: number;
  },
): ComputedEdgePath {
  const {
    sourceType,
    targetType,
    flowKind,
    isInfoFlow,
    routing,
    fanIndex = 0,
    fanTotal = 1,
  } = options;

  if (routing === 'straight') {
    const geom = computeStraightGeometryFromBoxes(
      s,
      t,
      sourceType,
      targetType,
      isInfoFlow,
      fanIndex,
      fanTotal,
    );
    const path =
      flowKind === 'info_electronic'
        ? buildLightningPath(geom.sx, geom.sy, geom.tx, geom.ty)
        : `M ${geom.sx.toFixed(1)} ${geom.sy.toFixed(1)} L ${geom.tx.toFixed(1)} ${geom.ty.toFixed(1)}`;
    return { ...geom, path };
  }

  const sc = { x: s.x + s.w / 2, y: s.y + s.h / 2 };
  const tc = { x: t.x + t.w / 2, y: t.y + t.h / 2 };
  const dx = tc.x - sc.x;
  const dy = tc.y - sc.y;

  const isControlDown = isInfoFlow && sourceType === 'control' && dy > 45;
  const isControlUp = isInfoFlow && targetType === 'control' && dy < -45;
  const isBackwardRework = !isInfoFlow && dx < -20 && Math.abs(dy) < 180;
  const isVerticalMain = !isControlDown && !isControlUp && !isBackwardRework && Math.abs(dx) < 75 && Math.abs(dy) > 40;

  let sx: number;
  let sy: number;
  let tx: number;
  let ty: number;
  let mode: 'hvh' | 'vhv' | 'bypass_bottom';

  if (isControlDown) {
    const ratio = fanTotal > 1 ? (fanIndex + 1) / (fanTotal + 1) : 0.5;
    sx = s.x + s.w * (0.18 + 0.64 * ratio);
    sy = s.y + s.h + 2;
    tx = tc.x;
    ty = t.y - 3;
    mode = 'vhv';
  } else if (isControlUp) {
    const ratio = fanTotal > 1 ? (fanIndex + 1) / (fanTotal + 1) : 0.5;
    sx = sc.x;
    sy = s.y - 2;
    tx = t.x + t.w * (0.2 + 0.6 * ratio);
    ty = t.y + t.h + 3;
    mode = 'vhv';
  } else if (isBackwardRework) {
    sx = sc.x;
    sy = s.y + s.h + 2;
    tx = tc.x;
    ty = t.y + t.h + 3;
    mode = 'bypass_bottom';
  } else if (isVerticalMain || Math.abs(dy) > Math.abs(dx) * 1.45) {
    sx = sc.x;
    tx = tc.x;
    if (dy >= 0) {
      sy = s.y + s.h + 2;
      ty = t.y - 3;
    } else {
      sy = s.y - 2;
      ty = t.y + t.h + 3;
    }
    mode = 'vhv';
  } else {
    sy = sc.y;
    ty = tc.y;
    if (dx >= 0) {
      sx = s.x + s.w + 2;
      tx = t.x - 3;
    } else {
      sx = s.x - 2;
      tx = t.x + t.w + 3;
    }
    mode = 'hvh';
  }

  let path: string;
  let labelX: number;
  let labelY: number;

  if (routing === 'bezier') {
    if (mode === 'bypass_bottom') {
      const bypassY = Math.max(s.y + s.h, t.y + t.h) + 56;
      const c1x = sx;
      const c1y = bypassY;
      const c2x = tx;
      const c2y = bypassY;
      path = `M ${sx.toFixed(1)} ${sy.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${tx.toFixed(1)} ${ty.toFixed(1)}`;
      labelX = 0.125 * sx + 0.375 * c1x + 0.375 * c2x + 0.125 * tx;
      labelY = 0.125 * sy + 0.375 * c1y + 0.375 * c2y + 0.125 * ty;
    } else if (mode === 'vhv') {
      const offset = Math.max(36, Math.abs(ty - sy) * 0.48);
      const dir = ty >= sy ? 1 : -1;
      const c1x = sx;
      const c1y = sy + dir * offset;
      const c2x = tx;
      const c2y = ty - dir * offset;
      path = `M ${sx.toFixed(1)} ${sy.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${tx.toFixed(1)} ${ty.toFixed(1)}`;
      labelX = (sx + tx) / 2;
      labelY = (sy + ty) / 2;
    } else {
      const offset = Math.max(36, Math.abs(tx - sx) * 0.48);
      const dir = tx >= sx ? 1 : -1;
      const c1x = sx + dir * offset;
      const c1y = sy;
      const c2x = tx - dir * offset;
      const c2y = ty;
      path = `M ${sx.toFixed(1)} ${sy.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${tx.toFixed(1)} ${ty.toFixed(1)}`;
      labelX = (sx + tx) / 2;
      labelY = (sy + ty) / 2;
    }
  } else {
    const smooth = routing === 'smoothstep';
    let pts: Point[];
    if (mode === 'bypass_bottom') {
      const bypassY = Math.max(s.y + s.h, t.y + t.h) + 42;
      pts = [
        { x: sx, y: sy },
        { x: sx, y: bypassY },
        { x: tx, y: bypassY },
        { x: tx, y: ty },
      ];
      labelX = (sx + tx) / 2;
      labelY = bypassY;
    } else if (mode === 'vhv') {
      const midY = (sy + ty) / 2;
      pts = [
        { x: sx, y: sy },
        { x: sx, y: midY },
        { x: tx, y: midY },
        { x: tx, y: ty },
      ];
      labelX = (sx + tx) / 2;
      labelY = midY;
    } else {
      const midX = (sx + tx) / 2;
      pts = [
        { x: sx, y: sy },
        { x: midX, y: sy },
        { x: midX, y: ty },
        { x: tx, y: ty },
      ];
      labelX = midX;
      labelY = (sy + ty) / 2;
    }
    path = buildPolylinePath(pts, smooth);
  }

  return {
    path,
    sx,
    sy,
    tx,
    ty,
    angleDeg: 0,
    labelX,
    labelY,
  };
}

export function computeVsmEdgePath(
  sourceNode: InternalNode,
  targetNode: InternalNode,
  options: {
    flowKind: FlowKind;
    isInfoFlow: boolean;
    routing: EdgeRoutingMode;
    fanIndex?: number;
    fanTotal?: number;
  },
): ComputedEdgePath {
  return computeEdgePathFromBoxes(getNodeBox(sourceNode), getNodeBox(targetNode), {
    sourceType: sourceNode.type,
    targetType: targetNode.type,
    ...options,
  });
}

/**
 * 经典 VSM 电子信息流闪电直线（SimVSM 风格）：
 * 整体为直接连接起终点的直线，仅在中点处带一个锐利折角闪电符号（Z 字折返），无圆弧曲线。
 */
export function buildLightningPath(sx: number, sy: number, tx: number, ty: number): string {
  const dx = tx - sx;
  const dy = ty - sy;
  const len = Math.hypot(dx, dy);
  if (len < 70) {
    return `M ${sx} ${sy} L ${tx} ${ty}`;
  }

  const ux = dx / len;
  const uy = dy / len;
  const nx = -uy;
  const ny = ux;

  const mx = (sx + tx) / 2;
  const my = (sy + ty) / 2;

  const stepAlong = Math.min(22, len * 0.12);
  const offsetPerp = 11;

  const pA = {
    x: mx - ux * (stepAlong * 0.45) + nx * offsetPerp,
    y: my - uy * (stepAlong * 0.45) + ny * offsetPerp,
  };
  const pB = {
    x: mx + ux * (stepAlong * 0.45) - nx * offsetPerp,
    y: my + uy * (stepAlong * 0.45) - ny * offsetPerp,
  };

  return `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${pA.x.toFixed(1)} ${pA.y.toFixed(1)} L ${pB.x.toFixed(1)} ${pB.y.toFixed(1)} L ${tx.toFixed(1)} ${ty.toFixed(1)}`;
}

export function getNodeFallbackSize(type?: string): { width: number; height: number } {
  return FALLBACK_DIMS[type ?? 'process'] ?? { width: 180, height: 110 };
}

/**
 * 判断画布坐标 point 是否落在某条物料流连线附近，用于在拖放节点时自动拆线插入。
 */
export function findNearestMaterialEdge(
  point: Point,
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  excludeNodeId?: string,
  thresholdPx = 38,
): Edge<VsmEdgeData> | null {
  const centers = new Map<string, Point>();
  for (const n of nodes) {
    const dim = getNodeFallbackSize(n.type);
    const w = n.measured?.width ?? dim.width;
    const h = n.measured?.height ?? dim.height;
    centers.set(n.id, { x: n.position.x + w / 2, y: n.position.y + h / 2 });
  }

  let bestEdge: Edge<VsmEdgeData> | null = null;
  let bestDist = thresholdPx;

  for (const e of edges) {
    const fk = (e.data?.flowKind ?? 'push') as FlowKind;
    if (!MATERIAL_FLOW_KINDS.has(fk)) continue;
    if (excludeNodeId && (e.source === excludeNodeId || e.target === excludeNodeId)) continue;
    const a = centers.get(e.source);
    const b = centers.get(e.target);
    if (!a || !b) continue;

    const abx = b.x - a.x;
    const aby = b.y - a.y;
    const lenSq = abx * abx + aby * aby;
    if (lenSq < 1e-3) continue;

    const rawT = ((point.x - a.x) * abx + (point.y - a.y) * aby) / lenSq;
    if (rawT < 0.08 || rawT > 0.92) continue;
    const px = a.x + rawT * abx;
    const py = a.y + rawT * aby;
    const d = Math.hypot(point.x - px, point.y - py);
    if (d < bestDist) {
      bestDist = d;
      bestEdge = e;
    }
  }
  return bestEdge;
}
