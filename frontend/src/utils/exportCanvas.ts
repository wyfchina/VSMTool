import type { Edge, Node } from '@xyflow/react';
import type {
  EdgeRoutingMode,
  FlowKind,
  InfoEdgeRoutingPolicy,
  VsmEdgeData,
  VsmKpiResult,
  VsmNodeData,
} from '../types/vsm';
import { FLOW_STYLE_META } from '../components/edges/VsmEdge';
import { computeEdgePathFromBoxes, resolveEffectiveEdgeRouting } from './edgeGeometry';

const DIMS: Record<string, { w: number; h: number }> = {
  process: { w: 210, h: 158 },
  assembly_process: { w: 215, h: 162 },
  lead_process: { w: 175, h: 112 },
  inventory: { w: 132, h: 108 },
  supermarket: { w: 158, h: 104 },
  fifo_lane: { w: 162, h: 104 },
  supplier: { w: 175, h: 104 },
  customer: { w: 175, h: 104 },
  control: { w: 230, h: 74 },
  transport_node: { w: 165, h: 104 },
  internal_transport: { w: 165, h: 104 },
  heijunka: { w: 155, h: 86 },
  kaizen: { w: 148, h: 96 },
  comment: { w: 185, h: 90 },
  worker_pool: { w: 158, h: 84 },
};

function esc(s: unknown): string {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

const DS_LABELS: Record<string, string> = {
  system_export: '系统导出',
  stopwatch: '秒表实测',
  estimate: '经验估算',
};

function getExtraParamLines(n: Node<VsmNodeData>): string[] {
  const d = n.data ?? {};
  const lines: string[] = [];
  if (d.dataSource && d.dataSource in DS_LABELS) {
    lines.push(`来源: ${DS_LABELS[d.dataSource]}`);
  }
  if (n.type === 'process' || n.type === 'assembly_process') {
    lines.push(
      `可用 ${d.uptimePct ?? 100}% · 良率 ${d.yieldPct ?? 100}%`,
      `机台 ${d.machines ?? 1} 台 · 批量 ${d.batchSize ?? 1}`,
    );
    if (d.sharedWorkerGroup) {
      lines.push(`共享池占比 ${d.workingTimePortionPct ?? 50}%`);
    }
    return lines;
  }
  if (n.type === 'inventory' || n.type === 'supermarket' || n.type === 'fifo_lane') {
    lines.push(
      `上限 ${d.maxCapacity ?? '-'} · 安全 ${d.safetyStock ?? '-'}`,
      `补货点 ${d.reorderPoint ?? '-'}`,
    );
    return lines;
  }
  if (n.type === 'transport_node' || n.type === 'internal_transport') {
    lines.push(`设备 ${d.numberOfTransporters ?? 1} 台 · 容量 ${d.vehicleCapacity ?? 1}`);
    return lines;
  }
  if (n.type === 'supplier') {
    lines.push(`批量 ${d.batchSize ?? '-'} · 准交 ${d.reliabilityPct ?? 100}%`);
    return lines;
  }
  if (n.type === 'customer') {
    lines.push(`班次 ${d.shiftCount ?? 1} · 包装 ${d.packSize ?? '-'}`);
    return lines;
  }
  return lines;
}

function getBox(n: Node<VsmNodeData>, includeParamTable = false) {
  const d = DIMS[n.type ?? 'process'] ?? { w: 180, h: 110 };
  const extraH = includeParamTable && n.type !== 'kaizen' ? getExtraParamLines(n).length * 16 : 0;
  return { x: n.position.x, y: n.position.y, w: d.w, h: d.h + extraH };
}

export function buildVsmSvgString(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  kpis: VsmKpiResult | null,
  title: string,
  includeParamTable = false,
  edgeRouting: EdgeRoutingMode = 'straight',
  infoEdgeRouting: InfoEdgeRoutingPolicy = 'straight',
): string {
  if (nodes.length === 0) {
    return '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400"><text x="40" y="60">Empty VSM</text></svg>';
  }

  const nodeById = new Map(nodes.map((n) => [n.id, n]));
  const boxes = new Map(nodes.map((n) => [n.id, getBox(n, includeParamTable)]));
  const minX = Math.min(...Array.from(boxes.values()).map((b) => b.x)) - 60;
  const minY = Math.min(...Array.from(boxes.values()).map((b) => b.y)) - 60;
  const maxX = Math.max(...Array.from(boxes.values()).map((b) => b.x + b.w)) + 60;
  const maxY = Math.max(...Array.from(boxes.values()).map((b) => b.y + b.h)) + 120;
  const width = Math.max(960, Math.round(maxX - minX));
  const height = Math.max(540, Math.round(maxY - minY));

  const defs = Object.entries(FLOW_STYLE_META)
    .map(
      ([k, m]) =>
        `<marker id="exp-arrow-${k}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="${m.color}" /></marker>`,
    )
    .join('');

  const edgeSvg = edges
    .map((e) => {
      const sb = boxes.get(e.source);
      const tb = boxes.get(e.target);
      const sn = nodeById.get(e.source);
      const tn = nodeById.get(e.target);
      if (!sb || !tb || !sn || !tn) return '';
      const kind: FlowKind = e.data?.flowKind ?? 'push';
      const meta = FLOW_STYLE_META[kind] ?? FLOW_STYLE_META.push;
      const effectiveRouting = resolveEffectiveEdgeRouting(
        edgeRouting,
        infoEdgeRouting,
        meta.isInfo,
        e.data?.routing,
      );

      let fanIndex = 0;
      let fanTotal = 1;
      if (meta.isInfo && sn.type === 'control') {
        const siblings = edges
          .filter((sib) => {
            const sk = (sib.data?.flowKind ?? 'push') as FlowKind;
            return sib.source === e.source && (FLOW_STYLE_META[sk]?.isInfo ?? false);
          })
          .filter((sib) => {
            const sibT = nodeById.get(sib.target);
            return sibT ? sibT.position.y > sn.position.y + 45 : true;
          })
          .sort((a, b) => (nodeById.get(a.target)?.position.x ?? 0) - (nodeById.get(b.target)?.position.x ?? 0));
        const idx = siblings.findIndex((sib) => sib.id === e.id);
        if (idx >= 0) {
          fanIndex = idx;
          fanTotal = siblings.length;
        }
      }

      const geom = computeEdgePathFromBoxes(sb, tb, {
        sourceType: sn.type,
        targetType: tn.type,
        flowKind: kind,
        isInfoFlow: meta.isInfo,
        routing: effectiveRouting,
        fanIndex,
        fanTotal,
      });
      const dash = meta.strokeDasharray ? ` stroke-dasharray="${meta.strokeDasharray}"` : '';
      const lblText =
        e.data?.label ||
        (kind === 'transport' && e.data?.transitDays ? `在途 ${e.data.transitDays}天` : '');
      const lbl = lblText
        ? `<text x="${geom.labelX.toFixed(1)}" y="${(geom.labelY - 6).toFixed(1)}" text-anchor="middle" font-size="11" fill="${meta.color}">${esc(lblText)}</text>`
        : '';
      return `<path d="${geom.path}" fill="none" stroke="${meta.color}" stroke-width="${meta.strokeWidth}"${dash} marker-end="url(#exp-arrow-${kind})" />${lbl}`;
    })
    .join('\n');

  const nodeSvg = nodes
    .map((n) => {
      const b = boxes.get(n.id)!;
      const label = esc(n.data.label ?? n.id);
      if (n.type === 'kaizen') {
        return `<g transform="translate(${b.x},${b.y})">
          <polygon points="74,4 94,20 124,10 120,36 144,48 122,64 134,88 102,80 74,92 48,80 14,88 26,64 4,48 28,36 22,10 54,20" fill="#fde047" stroke="#ca8a04" stroke-width="2.5"/>
          <text x="74" y="44" text-anchor="middle" font-size="12" font-weight="700" fill="#713f12">KAIZEN</text>
          <text x="74" y="61" text-anchor="middle" font-size="11" fill="#713f12">${label}</text>
        </g>`;
      }
      if (n.type === 'inventory') {
        const extraLines = includeParamTable ? getExtraParamLines(n) : [];
        const extraSvg = extraLines
          .map(
            (ln, i) =>
              `<text x="66" y="${108 + i * 15}" text-anchor="middle" font-size="10" fill="#64748b">${esc(ln)}</text>`,
          )
          .join('');
        return `<g transform="translate(${b.x},${b.y})">
          <rect width="${b.w}" height="${b.h}" rx="8" fill="#fffbeb" stroke="#d97706" stroke-width="2"/>
          <polygon points="66,10 92,52 40,52" fill="#fef3c7" stroke="#d97706" stroke-width="2.5"/>
          <text x="66" y="44" text-anchor="middle" font-size="14" font-weight="700" fill="#78350f">${n.data.isFifo ? 'FIFO' : 'I'}</text>
          <text x="66" y="72" text-anchor="middle" font-size="11" font-weight="700" fill="#78350f">${label}</text>
          <text x="66" y="90" text-anchor="middle" font-size="11" fill="#0f172a">${esc(n.data.quantity ?? 0)} 件</text>
          ${extraSvg}
        </g>`;
      }
      const wpMetric =
        n.type === 'worker_pool'
          ? kpis?.worker_pool_metrics?.find((w) => w.pool_id === n.id)
          : undefined;
      const headerColor =
        n.type === 'worker_pool'
          ? wpMetric?.overloaded
            ? '#dc2626'
            : '#0d9488'
          : n.type === 'process'
            ? '#1e3a8a'
            : n.type === 'assembly_process'
              ? '#4338ca'
              : n.type === 'lead_process'
                ? '#0369a1'
                : n.type === 'supermarket'
                  ? '#047857'
                  : n.type === 'fifo_lane'
                    ? '#0284c7'
                    : n.type === 'supplier'
                      ? '#5b21b6'
                      : n.type === 'customer'
                        ? '#0f766e'
                        : n.type === 'transport_node' || n.type === 'internal_transport'
                          ? '#6d28d9'
                          : n.type === 'heijunka'
                            ? '#b45309'
                            : n.type === 'comment'
                              ? '#475569'
                              : '#334155';
      const detail =
        n.type === 'worker_pool'
          ? `定员 ${n.data.totalWorkers ?? 1} 人 · 负荷 ${wpMetric ? wpMetric.allocated_pct.toFixed(0) : 0}%`
          : n.type === 'process' || n.type === 'assembly_process'
            ? `CT ${n.data.cycleTimeSec ?? 0}s · CO ${n.data.changeoverTimeSec ?? 0}s · ${n.data.operators ?? 1}人`
            : n.type === 'lead_process'
              ? `通过时间 ${n.data.leadTimeMin ?? 60} 分钟`
              : n.type === 'supermarket' || n.type === 'fifo_lane'
                ? `库存 ${n.data.quantity ?? 0} 件`
                : n.type === 'transport_node' || n.type === 'internal_transport'
                  ? `耗时 ${n.data.transportationTimeMin ?? 30} 分钟`
                  : n.type === 'heijunka'
                    ? `OXOX · ${n.data.intervalText ?? ''}`
                    : n.type === 'comment'
                      ? String(n.data.text ?? '')
                      : '';
      const extraLines = includeParamTable ? getExtraParamLines(n) : [];
      const extraSvg = extraLines
        .map(
          (ln, i) =>
            `<text x="10" y="${74 + i * 15}" font-size="10" fill="#64748b">${esc(ln)}</text>`,
        )
        .join('');
      return `<g transform="translate(${b.x},${b.y})">
        <rect width="${b.w}" height="${b.h}" rx="8" fill="#ffffff" stroke="${headerColor}" stroke-width="2"/>
        <rect width="${b.w}" height="28" rx="6" fill="${headerColor}"/>
        <text x="10" y="18" font-size="12" font-weight="700" fill="#ffffff">${label}</text>
        <text x="10" y="54" font-size="11" fill="#334155">${esc(detail)}</text>
        ${extraSvg}
      </g>`;
    })
    .join('\n');

  const kpiFooter = kpis
    ? `<g transform="translate(${minX + 20},${maxY - 82})">
        <rect width="${width - 40}" height="52" rx="8" fill="#f8fafc" stroke="#cbd5e1"/>
        <text x="16" y="31" font-size="13" font-weight="700" fill="#0f172a">
          ${esc(title)}   |   Takt: ${kpis.takt_time_sec}s   |   PLT: ${kpis.total_lead_time_days.toFixed(2)}天   |   VA: ${kpis.total_va_sec.toFixed(1)}s (${kpis.va_ratio_pct.toFixed(2)}%)   |   Flow Grade: ${kpis.static_flow_grade ?? '-'}   |   WIP: ${kpis.total_wip_units}件
        </text>
      </g>`
    : '';

  return `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="${minX} ${minY} ${width} ${height}" width="${width}" height="${height}" style="background:#f8fafc;font-family:'Microsoft YaHei',sans-serif;">
  <defs>${defs}</defs>
  ${edgeSvg}
  ${nodeSvg}
  ${kpiFooter}
</svg>`;
}

export function exportVsmToSvg(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  kpis: VsmKpiResult | null,
  title: string,
  includeParamTable = false,
  edgeRouting: EdgeRoutingMode = 'straight',
  infoEdgeRouting: InfoEdgeRoutingPolicy = 'straight',
): void {
  const svg = buildVsmSvgString(
    nodes,
    edges,
    kpis,
    title,
    includeParamTable,
    edgeRouting,
    infoEdgeRouting,
  );
  const blob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${title || 'vsm'}.svg`;
  a.click();
  URL.revokeObjectURL(url);
}

export function exportVsmToPng(
  nodes: Node<VsmNodeData>[],
  edges: Edge<VsmEdgeData>[],
  kpis: VsmKpiResult | null,
  title: string,
  includeParamTable = false,
  edgeRouting: EdgeRoutingMode = 'straight',
  infoEdgeRouting: InfoEdgeRoutingPolicy = 'straight',
): void {
  const svg = buildVsmSvgString(
    nodes,
    edges,
    kpis,
    title,
    includeParamTable,
    edgeRouting,
    infoEdgeRouting,
  );
  const img = new Image();
  const svgBlob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(svgBlob);
  img.onload = () => {
    const scale = 2;
    const canvas = document.createElement('canvas');
    canvas.width = img.width * scale;
    canvas.height = img.height * scale;
    const ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.fillStyle = '#f8fafc';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.scale(scale, scale);
      ctx.drawImage(img, 0, 0);
      canvas.toBlob((pngBlob) => {
        if (!pngBlob) return;
        const pUrl = URL.createObjectURL(pngBlob);
        const a = document.createElement('a');
        a.href = pUrl;
        a.download = `${title || 'vsm'}.png`;
        a.click();
        URL.revokeObjectURL(pUrl);
      }, 'image/png');
    }
    URL.revokeObjectURL(url);
  };
  img.src = url;
}
