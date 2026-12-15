import { Handle, Position, type NodeProps, type Node } from '@xyflow/react';
import {
  AlertTriangle,
  ArrowRightLeft,
  Building2,
  CalendarRange,
  Cpu,
  Factory,
  GitMerge,
  Layers,
  MessageSquare,
  MoveHorizontal,
  Package,
  Sparkles,
  Timer,
  Truck,
  UserCheck,
  Users,
} from 'lucide-react';
import type { VsmNodeData } from '../../types/vsm';
import { useVsmStore } from '../../store/useVsmStore';
import { computeNodeParamDiff } from '../../utils/paramDiff';

type VsmFlowNode = Node<VsmNodeData>;

function NodeMeasurementBadges({ point }: { point?: string }) {
  if (!point || point === 'none') return null;
  const isStart = point === 'start' || point === 'both';
  const isEnd = point === 'end' || point === 'both';
  return (
    <>
      {isStart && (
        <span className="vsm-measure-flag is-start" title="度量起点 ▶">
          ▶
        </span>
      )}
      {isEnd && (
        <span className="vsm-measure-flag is-end" title="度量终点 ◀">
          ◀
        </span>
      )}
    </>
  );
}

function useShiftCalendarLabel(calId?: string): string {
  return useVsmStore((s) => {
    if (!calId) return '默认班次';
    const proj = s.projects.find((p) => p.id === s.currentProjectId);
    return proj?.shift_calendars.find((c) => c.id === calId)?.name ?? '默认班次';
  });
}

const EXIT_STRATEGY_ZH: Record<string, string> = {
  first_free: '第一个空闲继承者',
  cyclic: '循环轮询',
  lowest_usage: '最低占用',
  start_with_1: '从继承者1开始',
};

function formatNodeCycleLabel(data: VsmNodeData, metricCt?: number): string {
  const entries = data.productEntries;
  if (Array.isArray(entries) && entries.length >= 2) {
    const cts = entries.map((r) => Math.round(Number(r.cycleTimeSec ?? data.cycleTimeSec ?? 0)));
    return `${cts.join('/')}s`;
  }
  return `${metricCt ?? data.cycleTimeSec ?? 0}s`;
}

function resolveNodeProductsList(data: VsmNodeData, acceptedProducts?: string[]): string[] {
  if (acceptedProducts && acceptedProducts.length > 0) {
    return acceptedProducts;
  }
  if (Array.isArray(data.productEntries) && data.productEntries.length > 0) {
    const seen: string[] = [];
    for (const r of data.productEntries) {
      const pn = String(r.productName ?? '').trim();
      if (pn && !seen.includes(pn)) seen.push(pn);
    }
    if (seen.length > 0) return seen;
  }
  if (typeof data.productName === 'string' && data.productName.trim()) {
    return [data.productName.trim()];
  }
  return [];
}

function NodeProductTagsBar({ products }: { products: string[] }) {
  if (products.length === 0) return null;
  const shown = products.slice(0, 3);
  const rest = products.length - shown.length;
  return (
    <div className="vsm-prod-tags" title={`承接产品: ${products.join(' / ')}`}>
      {shown.map((p) => (
        <span key={p} className="vsm-prod-chip">
          {p}
        </span>
      ))}
      {rest > 0 && <span className="vsm-prod-chip is-more">+{rest}</span>}
    </div>
  );
}

const DATA_SOURCE_META: Record<string, { label: string; cls: string }> = {
  system_export: { label: '系统导出', cls: 'is-system' },
  stopwatch: { label: '秒表实测', cls: 'is-stopwatch' },
  estimate: { label: '经验估算', cls: 'is-estimate' },
};

function DataSourceBadge({
  source,
  note,
  compact = false,
}: {
  source?: string;
  note?: string;
  compact?: boolean;
}) {
  if (!source || !(source in DATA_SOURCE_META)) return null;
  const meta = DATA_SOURCE_META[source];
  return (
    <span
      className={`vsm-ds-tag ${meta.cls} ${compact ? 'is-compact' : ''}`}
      title={note ? `参数来源：${meta.label}（${note}）` : `参数来源：${meta.label}`}
    >
      {meta.label}
    </span>
  );
}

function NodeWarningBadge({ nodeId }: { nodeId: string }) {
  const warnings = useVsmStore((s) => s.kpis?.warnings);
  const showParamDiff = useVsmStore((s) => s.showParamDiff);
  const baselineNodesMap = useVsmStore((s) => s.baselineNodesMap);
  const node = useVsmStore((s) => s.nodes.find((n) => n.id === nodeId));
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);

  const nodeWarnings = warnings?.filter((w) => w.node_id === nodeId) ?? [];
  const hasError = nodeWarnings.some((w) => w.severity === 'error');
  const title = nodeWarnings.map((w) => w.message).join('\n');

  let diffEl = null;
  if (showParamDiff && node && Object.keys(baselineNodesMap).length > 0) {
    const proj = projects.find((p) => p.id === currentProjectId);
    const calNames: Record<string, string> = {};
    for (const c of proj?.shift_calendars ?? []) calNames[c.id] = c.name;
    const diff = computeNodeParamDiff(nodeId, node.type, node.data, baselineNodesMap, calNames);
    if (diff.status === 'added') {
      diffEl = (
        <span className="vsm-diff-tag is-added" title="相对于基线方案新增此节点">
          + 新增
        </span>
      );
    } else if (diff.status === 'modified') {
      const tip = diff.changes.map((c) => `${c.label}: ${c.before} → ${c.after}`).join('\n');
      const first = diff.changes[0];
      diffEl = (
        <span className="vsm-diff-tag is-modified" title={tip}>
          Δ {first.label}: {first.before}→{first.after}
          {diff.changes.length > 1 ? ` (+${diff.changes.length - 1})` : ''}
        </span>
      );
    }
  }

  return (
    <>
      {diffEl}
      {nodeWarnings.length > 0 && (
        <span
          className={`vsm-node-warn-badge ${hasError ? 'is-error' : 'is-warning'}`}
          title={title}
        >
          <AlertTriangle size={11} />
        </span>
      )}
    </>
  );
}

function Handles() {
  return (
    <>
      <Handle type="source" position={Position.Left} id="left" className="vsm-handle" />
      <Handle type="source" position={Position.Right} id="right" className="vsm-handle" />
      <Handle type="source" position={Position.Top} id="top" className="vsm-handle vsm-handle-info" />
      <Handle type="source" position={Position.Bottom} id="bottom" className="vsm-handle vsm-handle-info" />
    </>
  );
}

export function ProcessNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const kpis = useVsmStore((s) => s.kpis);
  const showSimOverlay = useVsmStore((s) => s.showSimOverlay);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const calLabel = useShiftCalendarLabel(data.shiftCalendarId as string | undefined);
  const metric = kpis?.process_metrics.find((m) => m.node_id === id);
  const simMetric =
    showSimOverlay && currentSimulation
      ? currentSimulation.result.process_metrics.find((m) => m.node_id === id)
      : undefined;
  const isBottleneck = kpis?.bottleneck_node_id === id;
  const exceedsTakt = metric?.exceeds_takt ?? false;
  const isNonVa = data.isValueAdding === false;
  const foreignPct = metric?.foreign_load_pct ?? 0;
  const hasForeign = foreignPct > 0 || (data.foreignOrders?.length ?? 0) > 0;
  const prodList = resolveNodeProductsList(data, metric?.accepted_products);
  const nodeTakt = metric?.node_takt_time_sec ?? kpis?.takt_time_sec ?? 0;
  const taktDiffers =
    kpis && nodeTakt > 0 && Math.abs(nodeTakt - kpis.takt_time_sec) > 0.5;

  return (
    <div
      className={`vsm-node vsm-node-process ${selected ? 'is-selected' : ''} ${
        exceedsTakt ? 'is-overload' : isBottleneck ? 'is-bottleneck' : ''
      } ${isNonVa ? 'is-non-va' : ''}`}
    >
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header process-header">
        <Factory size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
        {isNonVa && <span className="vsm-badge badge-muted">非增值</span>}
        {hasForeign && (
          <span className="vsm-badge badge-foreign" title="与其他产品共机，已扣除外部订单占用">
            共享{foreignPct > 0 ? ` +${foreignPct.toFixed(0)}%` : ''}
          </span>
        )}
        {exceedsTakt ? (
          <span className="vsm-badge badge-danger">超节拍</span>
        ) : isBottleneck ? (
          <span className="vsm-badge badge-warn">瓶颈</span>
        ) : null}
      </div>
      <div className="vsm-data-grid">
        <div className="vsm-kv">
          <span>周期 CT</span>
          <strong>{formatNodeCycleLabel(data, metric?.cycle_time_sec)}</strong>
        </div>
        <div className="vsm-kv">
          <span>换型 CO</span>
          <strong>{data.changeoverTimeSec ?? 0}s</strong>
        </div>
        <div className="vsm-kv">
          <span>可用率</span>
          <strong>{data.uptimePct ?? 100}%</strong>
        </div>
        <div className="vsm-kv">
          <span>良率</span>
          <strong>{data.yieldPct ?? 100}%</strong>
        </div>
        <div className="vsm-kv">
          <span>批量/机台</span>
          <strong>
            {data.batchSize ?? 1} / {data.machines ?? 1}台
          </strong>
        </div>
        <div className="vsm-kv">
          <span>人数</span>
          <strong>{data.operators ?? 1}人</strong>
        </div>
      </div>
      <NodeProductTagsBar products={prodList} />
      {metric ? (
        <div className="vsm-node-footer">
          <span>
            {taktDiffers ? (
              <>
                <b className="text-accent">TT {nodeTakt.toFixed(1)}s</b> ·{' '}
              </>
            ) : null}
            有效 {metric.effective_cycle_sec}s · EPEI {(metric.epei_days ?? 0).toFixed(2)}天
          </span>
          <span className={exceedsTakt ? 'text-danger' : 'text-ok'}>
            负荷 {metric.load_ratio_pct.toFixed(0)}%
          </span>
        </div>
      ) : (
        <div className="vsm-node-footer">
          <span className="text-muted">未连入物料流（不计入时序图）</span>
        </div>
      )}
      {simMetric && (
        <div className="vsm-sim-badge-bar">
          <span>DES 加工 {simMetric.working_pct.toFixed(0)}%</span>
          <span>阻 {simMetric.blocked_pct.toFixed(0)}%</span>
          <span>饥 {simMetric.starved_pct.toFixed(0)}%</span>
        </div>
      )}
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>产品</span>
            <span>{String(data.productName ?? '-')}</span>
          </div>
          <div>
            <span>增值 / 配比</span>
            <span>
              {isNonVa ? '否' : '是'} / ×{data.bomMultiplier ?? 1}
            </span>
          </div>
          <div>
            <span>换型模式</span>
            <span>{data.setupMode === 'matrix' ? '换型矩阵' : `${data.changeoverTimeSec ?? 0}s`}</span>
          </div>
          <div>
            <span>可用率基准</span>
            <span>{data.availabilityBasis === 'operating_time' ? '运行时间' : '加工时间'}</span>
          </div>
          <div>
            <span>MTTR / 返工</span>
            <span>
              {data.mttrSec ?? 0}s / {data.reworkRatePct ?? 0}%
            </span>
          </div>
          <div>
            <span>班次日历</span>
            <span>{calLabel}</span>
          </div>
          {data.sharedWorkerGroup && (
            <div>
              <span>共享池占比</span>
              <span>{data.workingTimePortionPct ?? 50}%</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function InventoryNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const demand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day ?? 400);
  const showSimOverlay = useVsmStore((s) => s.showSimOverlay);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const simBuf =
    showSimOverlay && currentSimulation
      ? currentSimulation.result.buffer_metrics.find((b) => b.node_id === id)
      : undefined;
  const qty = Number(data.quantity ?? 0);
  const days = demand > 0 ? qty / demand : 0;

  return (
    <div className={`vsm-node vsm-node-inventory ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-triangle-wrap">
        <svg viewBox="0 0 80 68" className="vsm-triangle-svg">
          <polygon
            points="40,4 76,64 4,64"
            fill={data.isFifo ? '#e0f2fe' : '#fef3c7'}
            stroke={data.isFifo ? '#0284c7' : '#d97706'}
            strokeWidth="3"
          />
          <text x="40" y="50" textAnchor="middle" fontSize="18" fontWeight="700" fill="#78350f">
            {data.isFifo ? 'FIFO' : 'I'}
          </text>
        </svg>
      </div>
      <div className="vsm-inv-label">
        {data.label}{' '}
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-inv-metrics">
        <strong>{qty} 件</strong>
        <span>{days.toFixed(2)} 天</span>
      </div>
      <NodeProductTagsBar products={resolveNodeProductsList(data)} />
      {simBuf && (
        <div className="vsm-sim-buf-badge">
          DES 均 {simBuf.avg_wip} / 峰 {simBuf.max_wip}
        </div>
      )}
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>产品</span>
            <span>{String(data.productName ?? '-')}</span>
          </div>
          <div>
            <span>入库延期</span>
            <span>{data.delayTimeSec ?? 0}s</span>
          </div>
          <div>
            <span>容量上限</span>
            <span>{(data.maxCapacity ?? -1) < 0 ? '无限' : data.maxCapacity}</span>
          </div>
          <div>
            <span>退出策略</span>
            <span>{EXIT_STRATEGY_ZH[String(data.exitStrategy ?? 'first_free')] ?? '第一个空闲'}</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function SupermarketNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const demand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day ?? 400);
  const showSimOverlay = useVsmStore((s) => s.showSimOverlay);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const simBuf =
    showSimOverlay && currentSimulation
      ? currentSimulation.result.buffer_metrics.find((b) => b.node_id === id)
      : undefined;
  const qty = Number(data.quantity ?? 0);
  const days = demand > 0 ? qty / demand : 0;

  return (
    <div className={`vsm-node vsm-node-supermarket ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header sm-header">
        <Layers size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-sm-body">
        <div className="vsm-sm-shelves" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
        <div className="vsm-sm-stats">
          <div>
            <strong>{qty} 件</strong> ({days.toFixed(2)}天)
          </div>
          <div>安全库存: {data.safetyStock ?? 0}</div>
          <div>看板: {data.kanbanCards ?? 0} 张</div>
        </div>
      </div>
      {simBuf && (
        <div className="vsm-sim-buf-badge">
          DES 均 {simBuf.avg_wip} / 看板 {simBuf.kanban_triggers}次
        </div>
      )}
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>产品</span>
            <span>{String(data.productName ?? '-')}</span>
          </div>
          <div>
            <span>再订购 / 上限</span>
            <span>
              {data.reorderPoint ?? 0} / {data.maxStock ?? data.maxCapacity ?? '-'}
            </span>
          </div>
          <div>
            <span>检查间隔 / 延期</span>
            <span>
              {data.stockCheckIntervalSec ?? 0}s / {data.delayTimeSec ?? 0}s
            </span>
          </div>
          <div>
            <span>退出策略</span>
            <span>{EXIT_STRATEGY_ZH[String(data.exitStrategy ?? 'first_free')] ?? '第一个空闲'}</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function SupplierNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const calLabel = useShiftCalendarLabel(data.shiftCalendarId as string | undefined);
  return (
    <div className={`vsm-node vsm-node-external ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-node-header ext-header">
        <Building2 size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-ext-body">
        <div>产品: {String(data.productName ?? '原材料')}</div>
        <div>送货周期: 每 {data.deliveryFrequencyDays ?? 7} 天</div>
        <div>送货批量: {data.batchSize ?? 1000} 件</div>
        <div>准交率: {data.reliabilityPct ?? 95}%</div>
      </div>
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>包装批量</span>
            <span>{data.packagingSize ?? data.batchSize ?? 500}</span>
          </div>
          <div>
            <span>补货时间</span>
            <span>{data.restockingTimeSec ?? 3600}s</span>
          </div>
          <div>
            <span>按订单补货</span>
            <span>{data.restockingTimePerOrder ? '是' : '否'}</span>
          </div>
          <div>
            <span>班次日历</span>
            <span>{calLabel}</span>
          </div>
          {data.sharedWorkerGroup && (
            <div>
              <span>共享池占比</span>
              <span>{data.workingTimePortionPct ?? 50}%</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function CustomerNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const altDemand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day);
  const customerCount = useVsmStore(
    (s) => s.nodes.filter((n) => n.type === 'customer').length,
  );
  const shownDemand =
    customerCount > 1
      ? (data.dailyDemand ?? 400)
      : (data.dailyDemand ?? altDemand ?? 400);
  return (
    <div className={`vsm-node vsm-node-external customer-node ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-node-header cust-header">
        <Users size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-ext-body">
        <div>日需求: {shownDemand} 件/天</div>
        <div>班次: {data.shiftCount ?? 1} 班/天</div>
        <div>包装批量: {data.packSize ?? 40} 件</div>
      </div>
    </div>
  );
}

export function ControlNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-node vsm-node-control ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-node-header ctrl-header">
        <Cpu size={14} />
        <span className="vsm-node-title">{data.label}</span>
      </div>
      <div className="vsm-ctrl-body">
        <span className="vsm-pill">{data.systemType ?? 'ERP'}</span>
        <span>{data.planningHorizon ?? '周计划 / 日排程'}</span>
      </div>
    </div>
  );
}

export function TransportNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const calLabel = useShiftCalendarLabel(data.shiftCalendarId as string | undefined);
  const tMin = data.transportationTimeMin;
  return (
    <div className={`vsm-node vsm-node-transport ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header transport-header">
        <Truck size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-ext-body">
        <div>
          单程耗时: {tMin !== undefined ? `${tMin} 分钟` : `${Number(data.transitDays ?? 0.5).toFixed(2)} 天`}
        </div>
        <div>车辆数量: {data.numberOfTransporters ?? 1} 辆</div>
        <div>载具容量: {data.vehicleCapacity ?? 1}</div>
      </div>
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>回程时间</span>
            <span>{data.wayBackTimeMin ?? 30} 分钟</span>
          </div>
          <div>
            <span>装载超时</span>
            <span>
              {data.useLoadingTimeout ? `是 (${data.loadingTimeoutMin ?? 0}分)` : '否'}
            </span>
          </div>
          <div>
            <span>最少发车载具</span>
            <span>{(data.minCarriersForDeparture ?? -1) < 0 ? '不限制' : data.minCarriersForDeparture}</span>
          </div>
          <div>
            <span>退出策略</span>
            <span>{EXIT_STRATEGY_ZH[String(data.exitStrategy ?? 'first_free')] ?? '第一个空闲'}</span>
          </div>
          <div>
            <span>班次日历</span>
            <span>{calLabel}</span>
          </div>
          {data.sharedWorkerGroup && (
            <div>
              <span>共享池占比</span>
              <span>{data.workingTimePortionPct ?? 50}%</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function HeijunkaNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-node vsm-node-heijunka ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-heijunka-oxox">
        <span>O</span>
        <span>X</span>
        <span>O</span>
        <span>X</span>
      </div>
      <div className="vsm-heijunka-body">
        <div className="vsm-heijunka-title">{data.label}</div>
        <div className="vsm-heijunka-sub">
          {data.intervalText ?? '均衡排程'} · {data.pitchSec ?? 1800}s
        </div>
      </div>
    </div>
  );
}

export function KaizenNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-node vsm-node-kaizen ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-kaizen-burst">
        <div className="vsm-kaizen-tag">
          <Sparkles size={12} /> KAIZEN ({data.priority ?? '高'})
        </div>
        <div className="vsm-kaizen-title">{data.label}</div>
        {data.owner ? <div className="vsm-kaizen-owner">责任人: {String(data.owner)}</div> : null}
        {data.text ? <div className="vsm-kaizen-text">{String(data.text)}</div> : null}
      </div>
    </div>
  );
}

export function CommentNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-node vsm-node-comment ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-comment-header">
        <MessageSquare size={12} />
        <span>{data.label}</span>
      </div>
      <div className="vsm-comment-body">{String(data.text ?? '点击右侧输入现场备注')}</div>
    </div>
  );
}

export function AssemblyProcessNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const kpis = useVsmStore((s) => s.kpis);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const calLabel = useShiftCalendarLabel(data.shiftCalendarId as string | undefined);
  const metric = kpis?.process_metrics.find((m) => m.node_id === id);
  const isBottleneck = kpis?.bottleneck_node_id === id;
  const exceedsTakt = metric?.exceeds_takt ?? false;
  const foreignPct = metric?.foreign_load_pct ?? 0;
  const hasForeign = foreignPct > 0 || (data.foreignOrders?.length ?? 0) > 0;
  const prodList = resolveNodeProductsList(data, metric?.accepted_products);
  const nodeTakt = metric?.node_takt_time_sec ?? kpis?.takt_time_sec ?? 0;
  const taktDiffers =
    kpis && nodeTakt > 0 && Math.abs(nodeTakt - kpis.takt_time_sec) > 0.5;
  return (
    <div
      className={`vsm-node vsm-node-assembly ${selected ? 'is-selected' : ''} ${
        exceedsTakt ? 'is-overload' : isBottleneck ? 'is-bottleneck' : ''
      }`}
    >
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header assembly-header">
        <GitMerge size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
        <span className="vsm-badge badge-bom">BOM ×{data.bomMultiplier ?? 2}</span>
        {hasForeign && (
          <span className="vsm-badge badge-foreign" title="与其他产品共机，已扣除外部订单占用">
            共享{foreignPct > 0 ? ` +${foreignPct.toFixed(0)}%` : ''}
          </span>
        )}
        {exceedsTakt ? <span className="vsm-badge badge-danger">超节拍</span> : null}
      </div>
      <div className="vsm-data-grid">
        <div className="vsm-kv">
          <span>周期 CT</span>
          <strong>{formatNodeCycleLabel(data, metric?.cycle_time_sec)}</strong>
        </div>
        <div className="vsm-kv">
          <span>换型 CO</span>
          <strong>{data.changeoverTimeSec ?? 0}s</strong>
        </div>
        <div className="vsm-kv">
          <span>可用率</span>
          <strong>{data.uptimePct ?? 95}%</strong>
        </div>
        <div className="vsm-kv">
          <span>人数/机台</span>
          <strong>
            {data.operators ?? 2}人 / {data.machines ?? 1}台
          </strong>
        </div>
      </div>
      <NodeProductTagsBar products={prodList} />
      {metric ? (
        <div className="vsm-node-footer">
          <span>
            {taktDiffers ? (
              <>
                <b className="text-accent">TT {nodeTakt.toFixed(1)}s</b> ·{' '}
              </>
            ) : null}
            有效 {metric.effective_cycle_sec}s
          </span>
          <span className={exceedsTakt ? 'text-danger' : 'text-ok'}>
            负荷 {metric.load_ratio_pct.toFixed(0)}%
          </span>
        </div>
      ) : (
        <div className="vsm-node-footer">
          <span className="text-muted">未连入物料流</span>
        </div>
      )}
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>班次日历</span>
            <span>{calLabel}</span>
          </div>
          <div>
            <span>返工/良率</span>
            <span>
              {data.reworkRatePct ?? 0}% / {data.yieldPct ?? 99}%
            </span>
          </div>
        </div>
      )}
    </div>
  );
}

export function LeadProcessNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const ltMin = Number(data.leadTimeMin ?? 60);
  const isNonVa = data.isValueAdding === false;
  return (
    <div className={`vsm-node vsm-node-leadproc ${selected ? 'is-selected' : ''} ${isNonVa ? 'is-non-va' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header leadproc-header">
        <Timer size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
        <span className="vsm-badge badge-muted">{isNonVa ? 'NVA' : '通过段'}</span>
      </div>
      <div className="vsm-ext-body">
        <div>固定通过时间: {ltMin} 分钟</div>
        <div>最大并行容量: {data.maxConcurrency ?? 20} 批/件</div>
      </div>
      <NodeProductTagsBar products={resolveNodeProductsList(data)} />
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>计入类型</span>
            <span>{isNonVa ? '非增值 NVA' : '增值 VA'}</span>
          </div>
          <div>
            <span>折合秒数</span>
            <span>{Math.round(ltMin * 60)}s</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function InternalTransportNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  return (
    <div className={`vsm-node vsm-node-inttransport ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header inttransport-header">
        <MoveHorizontal size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-ext-body">
        <div>搬运耗时: {data.transportationTimeMin ?? 10} 分钟</div>
        <div>车辆数量: {data.numberOfTransporters ?? 1} 辆</div>
      </div>
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>回程耗时</span>
            <span>{data.wayBackTimeMin ?? 10} 分钟</span>
          </div>
          <div>
            <span>载具容量</span>
            <span>{data.vehicleCapacity ?? 1}</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function FifoLaneNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const qty = Number(data.quantity ?? 0);
  const cap = Number(data.maxCapacity ?? 50);
  return (
    <div className={`vsm-node vsm-node-fifo ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-node-header fifo-header">
        <ArrowRightLeft size={14} />
        <span className="vsm-node-title">{data.label}</span>
        <DataSourceBadge source={data.dataSource as string | undefined} note={data.dataSourceNote as string | undefined} compact />
      </div>
      <div className="vsm-fifo-rail" aria-hidden="true">
        <span>FIFO</span>
        <span className="fifo-bars">||||</span>
        <span>MAX {cap > 0 ? cap : '∞'}</span>
      </div>
      <div className="vsm-ext-body">
        <div>当前在制: {qty} 件</div>
        <div>
          入库延期: {data.delayTimeSec ?? 0}s
          {data.exitStrategy === 'start_with_1' ? ' · 优先后继1' : ''}
        </div>
      </div>
      <NodeProductTagsBar products={resolveNodeProductsList(data)} />
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>存储产品</span>
            <span>{String(data.productName ?? '-')}</span>
          </div>
          <div>
            <span>退出策略</span>
            <span>{EXIT_STRATEGY_ZH[String(data.exitStrategy ?? 'first_free')] ?? '第一个空闲'}</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function WorkerPoolNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const kpis = useVsmStore((s) => s.kpis);
  const poolMetric = kpis?.worker_pool_metrics?.find((w) => w.pool_id === id);
  const headcount = Number(data.totalWorkers ?? 1);
  const overloaded = poolMetric?.overloaded ?? false;
  return (
    <div
      className={`vsm-node vsm-node-worker-pool ${overloaded ? 'overloaded' : ''} ${
        selected ? 'is-selected' : ''
      }`}
    >
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-node-header worker-pool-header">
        <UserCheck size={14} />
        <span className="vsm-node-title">{data.label}</span>
        {overloaded && <span className="vsm-badge badge-danger">超负荷</span>}
      </div>
      <div className="vsm-ext-body">
        <div>定员人数: {headcount} 人</div>
        <div>
          分配负荷:{' '}
          <strong className={overloaded ? 'text-danger' : 'text-ok'}>
            {poolMetric ? `${poolMetric.allocated_pct.toFixed(0)}%` : '0%'}
          </strong>
          {poolMetric && poolMetric.assigned_processes.length > 0
            ? ` (${poolMetric.assigned_processes.length}道工序)`
            : ''}
        </div>
      </div>
    </div>
  );
}

export const vsmNodeTypes = {
  process: ProcessNode,
  assembly_process: AssemblyProcessNode,
  lead_process: LeadProcessNode,
  inventory: InventoryNode,
  supermarket: SupermarketNode,
  fifo_lane: FifoLaneNode,
  supplier: SupplierNode,
  customer: CustomerNode,
  control: ControlNode,
  transport_node: TransportNode,
  internal_transport: InternalTransportNode,
  heijunka: HeijunkaNode,
  kaizen: KaizenNode,
  comment: CommentNode,
  worker_pool: WorkerPoolNode,
};

export const PALETTE_ITEMS: { type: VsmFlowNode['type']; label: string; hint: string; icon: typeof Factory }[] = [
  { type: 'supplier', label: '供应商', hint: '外部供货源', icon: Building2 },
  { type: 'transport_node', label: '外部物流', hint: '厂际运输(NVA)', icon: Truck },
  { type: 'internal_transport', label: '内部运输', hint: '叉车/AGV搬运', icon: MoveHorizontal },
  { type: 'process', label: '生产工序', hint: 'CT/CO/OEE/人数', icon: Factory },
  { type: 'assembly_process', label: '组装工序', hint: 'BOM配比合流', icon: GitMerge },
  { type: 'lead_process', label: '通过时间工序', hint: '烘烤/外协固定耗时', icon: Timer },
  { type: 'inventory', label: '库存/缓冲', hint: '在制品等待(NVA)', icon: Package },
  { type: 'fifo_lane', label: 'FIFO 通道', hint: '限容先进先出缓冲', icon: ArrowRightLeft },
  { type: 'supermarket', label: '拉动超市', hint: '安全库存与看板', icon: Layers },
  { type: 'customer', label: '客户', hint: '日需求与节拍', icon: Users },
  { type: 'control', label: '生产控制', hint: 'ERP/MES 排程', icon: Cpu },
  { type: 'worker_pool', label: '共享工人池', hint: '跨工序共享人员约束', icon: UserCheck },
  { type: 'heijunka', label: '均衡箱 OXOX', hint: '混流平准化看板', icon: CalendarRange },
  { type: 'kaizen', label: 'Kaizen 改善', hint: '持续改善爆破贴', icon: Sparkles },
  { type: 'comment', label: '注释备注', hint: '现场文字批注', icon: MessageSquare },
];
