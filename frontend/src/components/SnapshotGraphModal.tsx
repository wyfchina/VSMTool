import { useEffect, useMemo, useState } from 'react';
import { X } from 'lucide-react';
import { api } from '../api/client';
import type { InputSnapshotDetail, VsmNodeDTO } from '../types/vsm';

const NODE_W = 150;
const NODE_H = 52;
const PAD = 40;

const NODE_TYPE_LABELS: Record<string, string> = {
  supplier: '供应商',
  customer: '客户',
  process: '工序',
  assembly_process: '装配工序',
  lead_process: '外协工序',
  inventory: '库存',
  supermarket: '超市',
  fifo_lane: 'FIFO',
  control: '生产控制',
  transport_node: '运输节点',
  internal_transport: '内部运输',
  heijunka: '平准化',
  kaizen: '改善点',
  comment: '备注',
  worker_pool: '人员池',
};

const NODE_COLORS: Record<string, string> = {
  process: '#2563eb',
  assembly_process: '#2563eb',
  lead_process: '#1d4ed8',
  inventory: '#d97706',
  supermarket: '#059669',
  fifo_lane: '#0284c7',
  supplier: '#0f766e',
  customer: '#0d9488',
  transport_node: '#475569',
  internal_transport: '#475569',
  control: '#4f46e5',
  heijunka: '#4f46e5',
  kaizen: '#ca8a04',
  comment: '#94a3b8',
  worker_pool: '#0d9488',
};

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function nodeLabel(node: VsmNodeDTO): string {
  const label = typeof node.data?.label === 'string' ? node.data.label : '';
  return label || node.id;
}

function keyParams(node: VsmNodeDTO): string {
  const d = node.data ?? ({} as VsmNodeDTO['data']);
  const parts: string[] = [];
  switch (node.type) {
    case 'process':
    case 'assembly_process':
      if (d.cycleTimeSec !== undefined) parts.push(`CT ${d.cycleTimeSec}s`);
      if (d.machines !== undefined) parts.push(`设备 ${d.machines}`);
      if (d.operators !== undefined) parts.push(`人员 ${d.operators}`);
      if (d.uptimePct !== undefined) parts.push(`稼动 ${d.uptimePct}%`);
      if (d.yieldPct !== undefined) parts.push(`良率 ${d.yieldPct}%`);
      break;
    case 'lead_process':
      if (d.leadTimeMin !== undefined) parts.push(`LT ${d.leadTimeMin} 分`);
      else if (d.leadTimeSec !== undefined) parts.push(`LT ${Math.round(Number(d.leadTimeSec) / 60)} 分`);
      if (d.maxConcurrency !== undefined) parts.push(`并发 ${d.maxConcurrency}`);
      break;
    case 'inventory':
    case 'supermarket':
    case 'fifo_lane':
      if (d.quantity !== undefined) parts.push(`库存 ${d.quantity}`);
      if (d.delayTimeSec !== undefined) parts.push(`延迟 ${d.delayTimeSec}s`);
      break;
    case 'supplier':
      if (d.deliveryFrequencyDays !== undefined) parts.push(`交付频次 ${d.deliveryFrequencyDays} 天`);
      if (d.reliabilityPct !== undefined) parts.push(`可靠性 ${d.reliabilityPct}%`);
      break;
    case 'customer':
      if (d.dailyDemand !== undefined) parts.push(`日需求 ${d.dailyDemand}`);
      break;
    case 'transport_node':
    case 'internal_transport':
      if (d.transitDays !== undefined) parts.push(`运输 ${d.transitDays} 天`);
      break;
    default:
      break;
  }
  if (d.productName) parts.push(`产品 ${d.productName}`);
  return parts.join(' · ') || '—';
}

function renderConfigValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

interface SnapshotGraphModalProps {
  snapshotId: string;
  onClose: () => void;
}

/** 输入快照只读预览：展示该结果生成当时的图谱、产品、班次与配置。 */
export function SnapshotGraphModal({ snapshotId, onClose }: SnapshotGraphModalProps) {
  const [detail, setDetail] = useState<InputSnapshotDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getInputSnapshot(snapshotId)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [snapshotId]);

  const nodes = detail?.graph.nodes ?? [];
  const edges = detail?.graph.edges ?? [];

  const layout = useMemo(() => {
    if (nodes.length === 0) return null;
    const minX = Math.min(...nodes.map((n) => n.position.x));
    const minY = Math.min(...nodes.map((n) => n.position.y));
    const maxX = Math.max(...nodes.map((n) => n.position.x)) + NODE_W;
    const maxY = Math.max(...nodes.map((n) => n.position.y)) + NODE_H;
    const positions = new Map<string, { x: number; y: number }>();
    for (const n of nodes) {
      positions.set(n.id, { x: n.position.x - minX + PAD, y: n.position.y - minY + PAD });
    }
    return {
      width: maxX - minX + PAD * 2,
      height: maxY - minY + PAD * 2,
      positions,
    };
  }, [nodes]);

  const shiftEntries = Object.entries(detail?.shift_calendars ?? {});

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title-row">
            <strong>结果当时的输入快照</strong>
            {detail && (
              <span className={`vsm-badge ${detail.graph_changed ? 'badge-warn' : 'badge-muted'}`}>
                {detail.graph_changed ? '当前画布已变更' : '与当前画布一致'}
              </span>
            )}
          </div>
          <button type="button" className="icon-btn-sm" onClick={onClose} title="关闭">
            <X size={14} />
          </button>
        </div>

        <div className="modal-body">
          {error && <div className="snapshot-error">加载输入快照失败：{error}</div>}
          {!detail && !error && <div className="muted-note">正在加载输入快照…</div>}

          {detail && (
            <>
              <p className="muted-note">
                只读预览：以下是该结果生成当时的输入，图谱、产品、班次与配置均按当时版本保存；当前画布可能已经不同。
              </p>

              <div className="snapshot-meta-grid">
                <div>
                  <span>输入版本</span>
                  <code>{detail.input_hash}</code>
                </div>
                <div>
                  <span>图谱哈希</span>
                  <code>{detail.graph_hash}</code>
                </div>
                <div>
                  <span>生成时间</span>
                  <span>{new Date(detail.created_at).toLocaleString()}</span>
                </div>
                <div>
                  <span>日客户需求</span>
                  <span>{detail.customer_demand_per_day} 件/天</span>
                </div>
                <div>
                  <span>日有效工时</span>
                  <span>{(detail.available_time_sec_per_day / 3600).toFixed(2)} 小时</span>
                </div>
                <div>
                  <span>班次日历覆盖</span>
                  <span>
                    {detail.daily_working_sec_override == null
                      ? '无'
                      : `${(detail.daily_working_sec_override / 3600).toFixed(2)} 小时`}
                  </span>
                </div>
              </div>

              <h4 className="snapshot-section-title">
                当时图谱（{nodes.length} 节点 / {edges.length} 连线）
              </h4>
              {layout ? (
                <div className="snapshot-graph-wrap">
                  <svg
                    viewBox={`0 0 ${layout.width} ${layout.height}`}
                    preserveAspectRatio="xMidYMid meet"
                    className="snapshot-graph-svg"
                  >
                    <defs>
                      <marker
                        id="snapshot-arrow"
                        viewBox="0 0 10 10"
                        refX="9"
                        refY="5"
                        markerWidth="7"
                        markerHeight="7"
                        orient="auto-start-reverse"
                      >
                        <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#64748b" />
                      </marker>
                    </defs>
                    {edges.map((edge) => {
                      const s = layout.positions.get(edge.source);
                      const t = layout.positions.get(edge.target);
                      if (!s || !t) return null;
                      return (
                        <line
                          key={edge.id}
                          x1={s.x + NODE_W / 2}
                          y1={s.y + NODE_H / 2}
                          x2={t.x + NODE_W / 2}
                          y2={t.y + NODE_H / 2}
                          stroke="#64748b"
                          strokeWidth={1.5}
                          strokeDasharray={edge.data?.flowKind === 'push' ? undefined : '5 4'}
                          markerEnd="url(#snapshot-arrow)"
                        />
                      );
                    })}
                    {nodes.map((node) => {
                      const pos = layout.positions.get(node.id);
                      if (!pos) return null;
                      const color = NODE_COLORS[node.type] ?? '#7c3aed';
                      return (
                        <g key={node.id} transform={`translate(${pos.x}, ${pos.y})`}>
                          <rect
                            width={NODE_W}
                            height={NODE_H}
                            rx={8}
                            fill="#ffffff"
                            stroke={color}
                            strokeWidth={1.6}
                          />
                          <rect width={4} height={NODE_H} rx={2} fill={color} />
                          <text x={12} y={20} fontSize={12} fontWeight={600} fill="#0f172a">
                            {truncate(nodeLabel(node), 16)}
                          </text>
                          <text x={12} y={38} fontSize={10} fill="#64748b">
                            {NODE_TYPE_LABELS[node.type] ?? node.type}
                          </text>
                        </g>
                      );
                    })}
                  </svg>
                </div>
              ) : (
                <div className="muted-note">该快照的图谱为空。</div>
              )}

              <h4 className="snapshot-section-title">节点参数</h4>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>节点</th>
                    <th>类型</th>
                    <th>关键参数</th>
                  </tr>
                </thead>
                <tbody>
                  {nodes.map((node) => (
                    <tr key={node.id}>
                      <td>{nodeLabel(node)}</td>
                      <td>{NODE_TYPE_LABELS[node.type] ?? node.type}</td>
                      <td>{keyParams(node)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              <h4 className="snapshot-section-title">当时配置</h4>
              <table className="data-table">
                <tbody>
                  {Object.entries(detail.config).map(([key, value]) => (
                    <tr key={key}>
                      <td>{key}</td>
                      <td>{renderConfigValue(value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {detail.products.length > 0 && (
                <>
                  <h4 className="snapshot-section-title">产品族</h4>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>名称</th>
                        <th>SKU</th>
                        <th>日需求</th>
                        <th>混线权重</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.products.map((p) => (
                        <tr key={p.id}>
                          <td>{p.name}</td>
                          <td>{p.sku_code || '—'}</td>
                          <td>{p.daily_demand}</td>
                          <td>{p.mix_ratio}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}

              {shiftEntries.length > 0 && (
                <>
                  <h4 className="snapshot-section-title">班次日历</h4>
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>日历 ID</th>
                        <th>每日有效工时</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shiftEntries.map(([calId, seconds]) => (
                        <tr key={calId}>
                          <td>{calId}</td>
                          <td>{(seconds / 3600).toFixed(2)} 小时</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </>
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn-secondary" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
