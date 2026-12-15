import type { ReactNode } from 'react';
import * as Tooltip from '@radix-ui/react-tooltip';
import { Handle, Position, type Node, type NodeProps } from '@xyflow/react';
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
  Sparkles,
  Timer,
  Truck,
  UserCheck,
  Users,
} from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';
import type { NodeType, VsmKpiResult, VsmNodeData } from '../../types/vsm';
import { computeNodeParamDiff } from '../../utils/paramDiff';

type VsmFlowNode = Node<VsmNodeData>;

function useIsTimelineHovered(nodeId: string): boolean {
  return useUiStore((s) => s.hoveredTimelineNodeId === nodeId);
}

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
  return `${metricCt ?? data.cycleTimeSec ?? 0}`;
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
    <div className="vsm-card-tags-row" title={`承接产品: ${products.join(' / ')}`}>
      {shown.map((p) => (
        <span key={p} className="vsm-micro-chip">
          {p}
        </span>
      ))}
      {rest > 0 && <span className="vsm-micro-chip">+{rest}</span>}
    </div>
  );
}

const DATA_SOURCE_META: Record<string, { label: string; cls: string }> = {
  system_export: { label: '系统导出', cls: 'is-system' },
  stopwatch: { label: '秒表实测', cls: 'is-stopwatch' },
  estimate: { label: '经验估算', cls: 'is-estimate' },
};

function DataSourceDot({ source, note }: { source?: string; note?: string }) {
  const meta = source && source in DATA_SOURCE_META ? DATA_SOURCE_META[source] : null;
  const titleText = meta
    ? note
      ? `参数来源：${meta.label}（${note}）`
      : `参数来源：${meta.label}`
    : '参数来源：未标注';
  return <span className={`vsm-ds-dot ${meta?.cls ?? ''}`} title={titleText} />;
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

function InventoryTriangleIcon({ isFifo }: { isFifo?: boolean }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
      <path d="M12 3 2.5 20h19z" strokeLinejoin="round" />
      {isFifo ? (
        <path d="M8.5 16h7" strokeLinecap="round" />
      ) : (
        <path d="M12 10v4M12 17h.01" strokeLinecap="round" />
      )}
    </svg>
  );
}

function resolveBufferWaitDays(
  kpis: VsmKpiResult | null,
  nodeId: string,
  qty: number,
  fallbackDemand: number,
): number {
  if (kpis?.stream_timelines) {
    for (const st of kpis.stream_timelines) {
      const seg = st.segments.find((s) => s.id === nodeId);
      if (seg) return seg.duration_days;
    }
  }
  const seg = kpis?.timeline_segments.find((s) => s.id === nodeId);
  if (seg) return seg.duration_days;
  return fallbackDemand > 0 ? qty / fallbackDemand : 0;
}

function getLoadColor(loadPct: number): string {
  if (loadPct > 100) return 'var(--color-bad)';
  if (loadPct >= 85) return 'var(--color-warn)';
  return 'var(--color-ok)';
}

function CardWithTooltip({
  title,
  rows,
  children,
}: {
  title: string;
  rows: [string, string][];
  children: ReactNode;
}) {
  return (
    <Tooltip.Root delayDuration={400}>
      <Tooltip.Trigger asChild>
        <div>{children}</div>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content className="vsm-node-tooltip" side="top" sideOffset={8}>
          <div className="vsm-node-tooltip-title">{title}</div>
          <div className="vsm-node-tooltip-grid">
            {rows.map(([k, v]) => (
              <span key={`${k}-k`}>{k}</span>
            )).flatMap((el, idx) => [el, <span key={`${idx}-v`}>{rows[idx][1]}</span>])}
          </div>
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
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
  const loadPct = metric?.load_ratio_pct ?? 0;
  const loadBarColor = getLoadColor(loadPct);
  const barWidthPct = Math.min(100, (Math.min(loadPct, 150) / 150) * 100);
  const ctText = formatNodeCycleLabel(data, metric?.cycle_time_sec);
  const isMultiProduct = Array.isArray(data.productEntries) && data.productEntries.length >= 2;
  const tlHovered = useIsTimelineHovered(id);

  const tooltipRows: [string, string][] = [
    ['循环时间 CT', isMultiProduct ? ctText : `${ctText} s`],
    ['换型时间 CO', `${data.changeoverTimeSec ?? 0} s (${((data.changeoverTimeSec ?? 0) / 60).toFixed(1)} min)`],
    ['可用率 / 良率', `${data.uptimePct ?? 100}% / ${data.yieldPct ?? 100}%`],
    ['批量 / 机台', `${data.batchSize ?? 1} 件 / ${data.machines ?? 1} 台`],
    ['节点节拍 TT', nodeTakt > 0 ? `${nodeTakt.toFixed(1)} s` : '-'],
    ['日产能 / EPEI', metric ? `${metric.daily_capacity.toFixed(1)} 件 · ${(metric.epei_days ?? 0).toFixed(2)} 天` : '-'],
    ['班次日历', calLabel],
  ];

  return (
    <div
      className={`vsm-card-v2 ${selected ? 'is-selected' : ''} ${
        tlHovered ? 'is-tl-highlight' : ''
      } ${exceedsTakt ? 'is-overload-border' : ''} ${isNonVa ? 'is-non-va' : ''}`}
    >
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      {exceedsTakt ? (
        <span className="vsm-float-pill is-right is-bad">超节拍</span>
      ) : isBottleneck ? (
        <span className="vsm-float-pill is-right is-warn">瓶颈</span>
      ) : null}

      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-process">
          <Factory size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>

      <CardWithTooltip title={String(data.label ?? '生产工序')} rows={tooltipRows}>
        <div>
          <div className="vsm-proc-metrics-v2">
            <div className="vsm-metric-cell-v2">
              <div className="vsm-metric-lbl-v2">CT</div>
              <div className="vsm-metric-val-v2">
                {ctText}
                {!isMultiProduct && <span className="vsm-metric-unit-v2">s</span>}
              </div>
            </div>
            <div className="vsm-metric-cell-v2">
              <div className="vsm-metric-lbl-v2">有效周期</div>
              <div className="vsm-metric-val-v2">
                {metric ? metric.effective_cycle_sec.toFixed(1) : '-'}
                {metric && <span className="vsm-metric-unit-v2">s</span>}
              </div>
            </div>
            <div className="vsm-metric-cell-v2">
              <div className="vsm-metric-lbl-v2">人数</div>
              <div className="vsm-metric-val-v2">
                {data.operators ?? 1}
                <span className="vsm-metric-unit-v2">人</span>
              </div>
            </div>
          </div>

          {metric ? (
            <div className="vsm-load-row" title={`节拍 ${nodeTakt.toFixed(1)}s · 日产能 ${metric.daily_capacity.toFixed(1)} 件`}>
              <div className="vsm-load-track">
                <div
                  className="vsm-load-fill"
                  style={{ width: `${barWidthPct}%`, background: loadBarColor }}
                />
                <div className="vsm-load-takt-mark" title="100% 节拍线" />
              </div>
              <span className="vsm-load-pct" style={{ color: loadBarColor }}>
                {loadPct.toFixed(1)}%
              </span>
            </div>
          ) : (
            <div className="vsm-card-subline">
              <span>未连入物料流（不计入时序图）</span>
            </div>
          )}
        </div>
      </CardWithTooltip>

      {(isNonVa || hasForeign) && (
        <div className="vsm-card-tags-row">
          {isNonVa && <span className="vsm-micro-chip">非增值 NVA</span>}
          {hasForeign && (
            <span className="vsm-micro-chip is-foreign" title="与其他产品共机，已扣除外部订单占用">
              共享{foreignPct > 0 ? ` +${foreignPct.toFixed(0)}%` : ''}
            </span>
          )}
        </div>
      )}

      <NodeProductTagsBar products={prodList} />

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
            <span>换型 / 批量</span>
            <span>
              {data.setupMode === 'matrix' ? '换型矩阵' : `${data.changeoverTimeSec ?? 0}s`} / {data.batchSize ?? 1}
            </span>
          </div>
          <div>
            <span>可用率 / 良率</span>
            <span>
              {data.uptimePct ?? 100}% / {data.yieldPct ?? 100}%
            </span>
          </div>
          <div>
            <span>机台 / 配比</span>
            <span>
              {data.machines ?? 1}台 / ×{data.bomMultiplier ?? 1}
            </span>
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

export function AssemblyProcessNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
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
  const foreignPct = metric?.foreign_load_pct ?? 0;
  const hasForeign = foreignPct > 0 || (data.foreignOrders?.length ?? 0) > 0;
  const prodList = resolveNodeProductsList(data, metric?.accepted_products);
  const nodeTakt = metric?.node_takt_time_sec ?? kpis?.takt_time_sec ?? 0;
  const loadPct = metric?.load_ratio_pct ?? 0;
  const loadBarColor = getLoadColor(loadPct);
  const barWidthPct = Math.min(100, (Math.min(loadPct, 150) / 150) * 100);
  const ctText = formatNodeCycleLabel(data, metric?.cycle_time_sec);
  const isMultiProduct = Array.isArray(data.productEntries) && data.productEntries.length >= 2;
  const tlHovered = useIsTimelineHovered(id);

  const tooltipRows: [string, string][] = [
    ['循环时间 CT', isMultiProduct ? ctText : `${ctText} s`],
    ['换型时间 CO', `${data.changeoverTimeSec ?? 0} s`],
    ['BOM 默认倍率', `×${data.bomMultiplier ?? 2}`],
    ['可用率 / 良率', `${data.uptimePct ?? 95}% / ${data.yieldPct ?? 99}%`],
    ['批量 / 机台', `${data.batchSize ?? 1} 件 / ${data.machines ?? 1} 台`],
    ['节点节拍 TT', nodeTakt > 0 ? `${nodeTakt.toFixed(1)} s` : '-'],
    ['班次日历', calLabel],
  ];

  return (
    <div
      className={`vsm-card-v2 ${selected ? 'is-selected' : ''} ${
        tlHovered ? 'is-tl-highlight' : ''
      } ${exceedsTakt ? 'is-overload-border' : ''}`}
    >
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <span className="vsm-float-pill is-left is-bom">合流 ×{data.bomMultiplier ?? 2}</span>
      {exceedsTakt ? (
        <span className="vsm-float-pill is-right is-bad">超节拍</span>
      ) : isBottleneck ? (
        <span className="vsm-float-pill is-right is-warn">瓶颈</span>
      ) : null}

      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-process">
          <GitMerge size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>

      <CardWithTooltip title={String(data.label ?? '组装工序')} rows={tooltipRows}>
        <div>
          <div className="vsm-proc-metrics-v2">
            <div className="vsm-metric-cell-v2">
              <div className="vsm-metric-lbl-v2">CT</div>
              <div className="vsm-metric-val-v2">
                {ctText}
                {!isMultiProduct && <span className="vsm-metric-unit-v2">s</span>}
              </div>
            </div>
            <div className="vsm-metric-cell-v2">
              <div className="vsm-metric-lbl-v2">有效周期</div>
              <div className="vsm-metric-val-v2">
                {metric ? metric.effective_cycle_sec.toFixed(1) : '-'}
                {metric && <span className="vsm-metric-unit-v2">s</span>}
              </div>
            </div>
            <div className="vsm-metric-cell-v2">
              <div className="vsm-metric-lbl-v2">人数</div>
              <div className="vsm-metric-val-v2">
                {data.operators ?? 2}
                <span className="vsm-metric-unit-v2">人</span>
              </div>
            </div>
          </div>

          {metric ? (
            <div className="vsm-load-row">
              <div className="vsm-load-track">
                <div
                  className="vsm-load-fill"
                  style={{ width: `${barWidthPct}%`, background: loadBarColor }}
                />
                <div className="vsm-load-takt-mark" />
              </div>
              <span className="vsm-load-pct" style={{ color: loadBarColor }}>
                {loadPct.toFixed(1)}%
              </span>
            </div>
          ) : (
            <div className="vsm-card-subline">
              <span>未连入物料流</span>
            </div>
          )}
        </div>
      </CardWithTooltip>

      {hasForeign && (
        <div className="vsm-card-tags-row">
          <span className="vsm-micro-chip is-foreign" title="与其他产品共机，已扣除外部订单占用">
            共享{foreignPct > 0 ? ` +${foreignPct.toFixed(0)}%` : ''}
          </span>
        </div>
      )}

      <NodeProductTagsBar products={prodList} />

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

export function InventoryNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const kpis = useVsmStore((s) => s.kpis);
  const demand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day ?? 400);
  const showSimOverlay = useVsmStore((s) => s.showSimOverlay);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const simBuf =
    showSimOverlay && currentSimulation
      ? currentSimulation.result.buffer_metrics.find((b) => b.node_id === id)
      : undefined;
  const qty = Number(data.quantity ?? 0);
  const days = resolveBufferWaitDays(kpis, id, qty, demand);
  const tlHovered = useIsTimelineHovered(id);

  return (
    <div className={`vsm-card-v2 is-inventory ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-card-head-v2">
        <span className={`vsm-node-badge-v2 ${data.isFifo ? 'is-fifo' : 'is-inventory'}`}>
          <InventoryTriangleIcon isFifo={Boolean(data.isFifo)} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-inv-body-v2">
        <div className="vsm-inv-days-v2">
          {days.toFixed(2)}
          <span>天</span>
        </div>
        <div className="vsm-inv-qty-v2">{qty.toLocaleString('zh-CN')} 件</div>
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
  const kpis = useVsmStore((s) => s.kpis);
  const demand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day ?? 400);
  const showSimOverlay = useVsmStore((s) => s.showSimOverlay);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const simBuf =
    showSimOverlay && currentSimulation
      ? currentSimulation.result.buffer_metrics.find((b) => b.node_id === id)
      : undefined;
  const qty = Number(data.quantity ?? 0);
  const days = resolveBufferWaitDays(kpis, id, qty, demand);
  const tlHovered = useIsTimelineHovered(id);

  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-supermarket">
          <Layers size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2" style={{ paddingBottom: 8 }}>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">库存 / 等待</div>
          <div className="vsm-metric-val-v2">
            {qty}
            <span className="vsm-metric-unit-v2">件 ({days.toFixed(1)}天)</span>
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">安全 / 看板</div>
          <div className="vsm-metric-val-v2">
            {data.safetyStock ?? 0}
            <span className="vsm-metric-unit-v2">/ {data.kanbanCards ?? 0}张</span>
          </div>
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
  const tlHovered = useIsTimelineHovered(id);
  return (
    <div className={`vsm-card-v2 is-supplier ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-supplier">
          <Building2 size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2">
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">送货周期</div>
          <div className="vsm-metric-val-v2">每{data.deliveryFrequencyDays ?? 7}天</div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">批量</div>
          <div className="vsm-metric-val-v2">{Number(data.batchSize ?? 1000).toLocaleString('zh-CN')}</div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">准交率</div>
          <div className="vsm-metric-val-v2">
            {data.reliabilityPct ?? 95}
            <span className="vsm-metric-unit-v2">%</span>
          </div>
        </div>
      </div>
      <div className="vsm-card-subline">
        <span>产品：{String(data.productName ?? '原材料')}</span>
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
  const kpis = useVsmStore((s) => s.kpis);
  const altDemand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const customerCount = useVsmStore((s) => s.nodes.filter((n) => n.type === 'customer').length);
  const shownDemand =
    customerCount > 1 ? (data.dailyDemand ?? 400) : (data.dailyDemand ?? altDemand ?? 400);
  const taktSec = kpis?.takt_time_sec ?? 0;
  const tlHovered = useIsTimelineHovered(id);

  return (
    <div className={`vsm-card-v2 is-customer ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-customer">
          <Users size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2" style={{ paddingBottom: 9 }}>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">日需求</div>
          <div className="vsm-metric-val-v2">
            {shownDemand}
            <span className="vsm-metric-unit-v2">件</span>
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">节拍 TT</div>
          <div className="vsm-metric-val-v2">
            {taktSec > 0 ? taktSec.toFixed(1) : '-'}
            {taktSec > 0 && <span className="vsm-metric-unit-v2">s</span>}
          </div>
        </div>
      </div>
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>班次</span>
            <span>{data.shiftCount ?? 1} 班/天</span>
          </div>
          <div>
            <span>包装批量</span>
            <span>{data.packSize ?? 40} 件</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function ControlNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-card-v2 is-wide ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-control">
          <Cpu size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
      </div>
      <div className="vsm-card-subline" style={{ paddingTop: 7 }}>
        <span className="vsm-micro-chip">{data.systemType ?? 'ERP'}</span>
        <span>{data.planningHorizon ?? '周计划 / 日排程'}</span>
      </div>
    </div>
  );
}

export function TransportNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const calLabel = useShiftCalendarLabel(data.shiftCalendarId as string | undefined);
  const tMin = data.transportationTimeMin;
  const tlHovered = useIsTimelineHovered(id);
  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-transport">
          <Truck size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2" style={{ paddingBottom: 9 }}>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">单程耗时</div>
          <div className="vsm-metric-val-v2">
            {tMin !== undefined ? `${tMin}分` : `${Number(data.transitDays ?? 0.5).toFixed(2)}天`}
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">车辆 / 容量</div>
          <div className="vsm-metric-val-v2">
            {data.numberOfTransporters ?? 1}辆 · {data.vehicleCapacity ?? 1}
          </div>
        </div>
      </div>
      {showNodeParamTable && (
        <div className="vsm-param-drawer">
          <div>
            <span>回程时间</span>
            <span>{data.wayBackTimeMin ?? 30} 分钟</span>
          </div>
          <div>
            <span>装载超时</span>
            <span>{data.useLoadingTimeout ? `是 (${data.loadingTimeoutMin ?? 0}分)` : '否'}</span>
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
        </div>
      )}
    </div>
  );
}

export function InternalTransportNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const tlHovered = useIsTimelineHovered(id);
  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-transport">
          <MoveHorizontal size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2" style={{ paddingBottom: 9 }}>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">搬运耗时</div>
          <div className="vsm-metric-val-v2">
            {data.transportationTimeMin ?? 10}
            <span className="vsm-metric-unit-v2">分</span>
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">车辆数</div>
          <div className="vsm-metric-val-v2">
            {data.numberOfTransporters ?? 1}
            <span className="vsm-metric-unit-v2">辆</span>
          </div>
        </div>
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

export function LeadProcessNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const ltMin = Number(data.leadTimeMin ?? 60);
  const isNonVa = data.isValueAdding === false;
  const tlHovered = useIsTimelineHovered(id);
  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''} ${isNonVa ? 'is-non-va' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-process">
          <Timer size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2" style={{ paddingBottom: 9 }}>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">固定耗时</div>
          <div className="vsm-metric-val-v2">
            {ltMin}
            <span className="vsm-metric-unit-v2">分</span>
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">并行容量</div>
          <div className="vsm-metric-val-v2">
            {data.maxConcurrency ?? 20}
            <span className="vsm-metric-unit-v2">批</span>
          </div>
        </div>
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

export function FifoLaneNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const qty = Number(data.quantity ?? 0);
  const cap = Number(data.maxCapacity ?? 50);
  const tlHovered = useIsTimelineHovered(id);
  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''} ${tlHovered ? 'is-tl-highlight' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <NodeMeasurementBadges point={data.measurementPoint as string | undefined} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-fifo">
          <ArrowRightLeft size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
        <DataSourceDot
          source={data.dataSource as string | undefined}
          note={data.dataSourceNote as string | undefined}
        />
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2" style={{ paddingBottom: 9 }}>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">当前在制</div>
          <div className="vsm-metric-val-v2">
            {qty}
            <span className="vsm-metric-unit-v2">件</span>
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">容量上限</div>
          <div className="vsm-metric-val-v2">{cap > 0 ? cap : '∞'}</div>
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
            <span>入库延期</span>
            <span>{data.delayTimeSec ?? 0}s</span>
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
  const allocPct = poolMetric ? poolMetric.allocated_pct : 0;
  const overloaded = poolMetric?.overloaded ?? false;
  const color = overloaded ? 'var(--color-bad)' : allocPct >= 85 ? 'var(--color-warn)' : 'var(--color-ok)';

  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''} ${overloaded ? 'is-overload-border' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      {overloaded && <span className="vsm-float-pill is-right is-bad">超负荷</span>}
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-customer">
          <UserCheck size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
      </div>
      <div className="vsm-proc-metrics-v2 is-cols-2">
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">定员</div>
          <div className="vsm-metric-val-v2">
            {headcount}
            <span className="vsm-metric-unit-v2">人</span>
          </div>
        </div>
        <div className="vsm-metric-cell-v2">
          <div className="vsm-metric-lbl-v2">分配负荷</div>
          <div className="vsm-metric-val-v2" style={{ color }}>
            {allocPct.toFixed(0)}
            <span className="vsm-metric-unit-v2">%</span>
          </div>
        </div>
      </div>
      <div className="vsm-card-subline">
        <span>
          {poolMetric && poolMetric.assigned_processes.length > 0
            ? `关联 ${poolMetric.assigned_processes.length} 道工序`
            : '尚未关联工序'}
        </span>
      </div>
    </div>
  );
}

export function HeijunkaNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-card-v2 is-compact ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-control">
          <CalendarRange size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
      </div>
      <div className="vsm-card-subline" style={{ paddingTop: 7 }}>
        <span className="vsm-micro-chip">OXOX</span>
        <span>
          {data.intervalText ?? '均衡排程'} · {data.pitchSec ?? 1800}s
        </span>
      </div>
    </div>
  );
}

export function KaizenNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-card-v2 is-kaizen ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <span className="vsm-float-pill is-right is-warn">KAIZEN · {data.priority ?? '高'}</span>
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-kaizen">
          <Sparkles size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
      </div>
      <div className="vsm-card-subline" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 2 }}>
        {data.owner ? <span>责任人：{String(data.owner)}</span> : null}
        {data.text ? <span style={{ color: 'var(--color-text-secondary)' }}>{String(data.text)}</span> : null}
      </div>
    </div>
  );
}

export function CommentNode({ id, data, selected }: NodeProps<VsmFlowNode>) {
  return (
    <div className={`vsm-card-v2 is-comment ${selected ? 'is-selected' : ''}`}>
      <Handles />
      <NodeWarningBadge nodeId={id} />
      <div className="vsm-card-head-v2">
        <span className="vsm-node-badge-v2 is-annotation">
          <MessageSquare size={15} />
        </span>
        <span className="vsm-card-title-v2" title={String(data.label ?? '')}>
          {data.label}
        </span>
      </div>
      <div className="vsm-card-subline">
        <span style={{ color: 'var(--color-text-secondary)', lineHeight: 1.4 }}>
          {String(data.text ?? '点击右侧输入现场备注')}
        </span>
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

export type PaletteGroupKey = 'material' | 'process' | 'buffer' | 'info' | 'annotation';

export interface PaletteItemDef {
  type: NodeType;
  label: string;
  shortLabel: string;
  hint: string;
  group: PaletteGroupKey;
  tone: string;
  icon: typeof Factory;
}

export const PALETTE_GROUPS: { key: PaletteGroupKey; label: string }[] = [
  { key: 'material', label: '物料流' },
  { key: 'process', label: '工序' },
  { key: 'buffer', label: '库存与缓冲' },
  { key: 'info', label: '信息流与资源' },
  { key: 'annotation', label: '标注' },
];

export const PALETTE_ITEMS: PaletteItemDef[] = [
  { type: 'supplier', label: '供应商', shortLabel: '供应商', hint: '外部供货源', group: 'material', tone: 'is-supplier', icon: Building2 },
  { type: 'customer', label: '客户', shortLabel: '客户', hint: '日需求与节拍', group: 'material', tone: 'is-customer', icon: Users },
  { type: 'transport_node', label: '外部物流', shortLabel: '外部物流', hint: '厂际运输(NVA)', group: 'material', tone: 'is-transport', icon: Truck },
  { type: 'internal_transport', label: '内部运输', shortLabel: '内部运输', hint: '叉车/AGV搬运', group: 'material', tone: 'is-transport', icon: MoveHorizontal },
  { type: 'process', label: '生产工序', shortLabel: '生产工序', hint: 'CT/CO/OEE/人数', group: 'process', tone: 'is-process', icon: Factory },
  { type: 'assembly_process', label: '组装工序', shortLabel: '组装工序', hint: 'BOM配比合流', group: 'process', tone: 'is-process', icon: GitMerge },
  { type: 'lead_process', label: '通过时间工序', shortLabel: '通过时间', hint: '烘烤/外协固定耗时', group: 'process', tone: 'is-process', icon: Timer },
  { type: 'inventory', label: '库存/缓冲', shortLabel: '库存', hint: '在制品等待(NVA)', group: 'buffer', tone: 'is-inventory', icon: AlertTriangle },
  { type: 'fifo_lane', label: 'FIFO 通道', shortLabel: 'FIFO通道', hint: '限容先进先出缓冲', group: 'buffer', tone: 'is-fifo', icon: ArrowRightLeft },
  { type: 'supermarket', label: '拉动超市', shortLabel: '拉动超市', hint: '安全库存与看板', group: 'buffer', tone: 'is-supermarket', icon: Layers },
  { type: 'control', label: '生产控制', shortLabel: '生产控制', hint: 'ERP/MES 排程', group: 'info', tone: 'is-control', icon: Cpu },
  { type: 'heijunka', label: '均衡箱 OXOX', shortLabel: '均衡看板', hint: '混流平准化看板', group: 'info', tone: 'is-control', icon: CalendarRange },
  { type: 'worker_pool', label: '共享工人池', shortLabel: '工人池', hint: '跨工序共享人员约束', group: 'info', tone: 'is-customer', icon: UserCheck },
  { type: 'kaizen', label: 'Kaizen 改善', shortLabel: '改善爆炸', hint: '持续改善爆破贴', group: 'annotation', tone: 'is-kaizen', icon: Sparkles },
  { type: 'comment', label: '注释备注', shortLabel: '批注', hint: '现场文字批注', group: 'annotation', tone: 'is-annotation', icon: MessageSquare },
];
