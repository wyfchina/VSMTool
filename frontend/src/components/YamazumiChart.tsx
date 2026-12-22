import { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { useVsmStore } from '../store/useVsmStore';
import {
  DELIVERABLE_LABEL,
  DELIVERABLE_NOTE,
  capacityBasisHint,
  capacityBasisLabel,
} from '../utils/capacityBasis';

const PRODUCT_PALETTE = ['#2563eb', '#0d9488', '#d97706', '#7c3aed', '#e11d48', '#0284c7'];

const DS_BADGE: Record<string, { text: string; cls: string }> = {
  system_export: { text: '系统导出', cls: 'is-system' },
  stopwatch: { text: '秒表实测', cls: 'is-stopwatch' },
  estimate: { text: '经验估算', cls: 'is-estimate' },
};

const SPLIT_STORAGE_KEY = 'vsmtool:yamazumi-split-pct';
const DEFAULT_LEFT_PCT = 48;

function loadSplitPct(): number {
  try {
    const raw = window.localStorage.getItem(SPLIT_STORAGE_KEY);
    if (!raw) return DEFAULT_LEFT_PCT;
    const parsed = Number(raw);
    if (Number.isFinite(parsed)) {
      return Math.min(75, Math.max(25, parsed));
    }
  } catch {
    // 忽略存储受限异常
  }
  return DEFAULT_LEFT_PCT;
}

export function YamazumiChart() {
  const chartRef = useRef<HTMLDivElement>(null);
  const splitRef = useRef<HTMLDivElement>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [chartMode, setChartMode] = useState<'component' | 'load_pct' | 'product_weighted'>('component');
  const [leftPct, setLeftPct] = useState<number>(() => loadSplitPct());
  const [draggingSplit, setDraggingSplit] = useState(false);
  const kpis = useVsmStore((s) => s.kpis);
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);

  const projectProducts = useMemo(
    () => projects.find((p) => p.id === currentProjectId)?.products ?? [],
    [projects, currentProjectId],
  );

  const productKeys = useMemo(() => {
    const keys: string[] = [];
    for (const m of kpis?.process_metrics ?? []) {
      for (const pk of Object.keys(m.product_ct_breakdown ?? {})) {
        if (!keys.includes(pk)) keys.push(pk);
      }
    }
    if (keys.length === 0 && projectProducts.length >= 2) {
      for (const p of projectProducts) keys.push(p.name);
    }
    return keys;
  }, [kpis, projectProducts]);

  const hasMultiProductBreakdown = productKeys.length >= 2;
  const activeMode =
    chartMode === 'product_weighted' && !hasMultiProductBreakdown ? 'component' : chartMode;

  useEffect(() => {
    if (!chartRef.current) return;
    if (!instanceRef.current) {
      instanceRef.current = echarts.init(chartRef.current);
    }
    const chart = instanceRef.current;

    if (!kpis || kpis.process_metrics.length === 0) {
      chart.clear();
      return;
    }

    const labels = kpis.process_metrics.map((m) => m.label);
    const hasForeign = kpis.process_metrics.some((m) => (m.foreign_load_pct ?? 0) > 0);
    const nodeTakts = kpis.process_metrics.map((m) =>
      m.node_takt_time_sec && m.node_takt_time_sec > 0 ? m.node_takt_time_sec : kpis.takt_time_sec,
    );
    const taktDiffers =
      nodeTakts.length >= 2 && Math.max(...nodeTakts) - Math.min(...nodeTakts) > 0.5;

    if (activeMode === 'load_pct') {
      const pctOf = (sec: number, idx: number) => {
        const t = nodeTakts[idx] || kpis.takt_time_sec;
        return t > 0 ? Number(((sec / t) * 100).toFixed(2)) : 0;
      };
      const netPct = kpis.process_metrics.map((m, i) => pctOf(m.net_process_sec, i));
      const coPct = kpis.process_metrics.map((m, i) => pctOf(m.changeover_per_unit_sec, i));
      const lossPct = kpis.process_metrics.map((m, i) => pctOf(m.loss_sec, i));
      const foreignPct = kpis.process_metrics.map((m) => Number((m.foreign_load_pct ?? 0).toFixed(2)));
      const maxPct = Math.max(
        115,
        ...kpis.process_metrics.map((m) => m.load_ratio_pct * 1.1),
      );
      const legendItems = [
        '净增值加工 (%)',
        '换型分摊 (%)',
        '停机与良率损失 (%)',
        ...(hasForeign ? ['外部订单占用 (%)'] : []),
      ];
      const series: echarts.SeriesOption[] = [
        {
          name: '净增值加工 (%)',
          type: 'bar',
          stack: 'load',
          barMaxWidth: 52,
          itemStyle: { color: '#2563eb' },
          data: netPct,
          markLine: {
            symbol: ['none', 'none'],
            lineStyle: { color: '#dc2626', width: 2.5, type: 'dashed' },
            label: {
              formatter: '100% 满载节拍基线',
              position: 'insideEndTop',
              color: '#dc2626',
              fontWeight: 700,
            },
            data: [{ yAxis: 100 }],
          },
        },
        {
          name: '换型分摊 (%)',
          type: 'bar',
          stack: 'load',
          barMaxWidth: 52,
          itemStyle: { color: '#f59e0b' },
          data: coPct,
        },
        {
          name: '停机与良率损失 (%)',
          type: 'bar',
          stack: 'load',
          barMaxWidth: 52,
          itemStyle: { color: '#ef4444' },
          data: lossPct,
        },
      ];
      if (hasForeign) {
        series.push({
          name: '外部订单占用 (%)',
          type: 'bar',
          stack: 'load',
          barMaxWidth: 52,
          itemStyle: { color: '#64748b' },
          data: foreignPct,
        });
      }
      chart.setOption(
        {
          tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            valueFormatter: (v: unknown) => `${Number(v).toFixed(1)}%`,
          },
          legend: { top: 4, left: 0, right: 0, type: 'scroll', data: legendItems },
          grid: { left: 56, right: 24, top: 56, bottom: 68 },
          xAxis: {
            type: 'category',
            data: labels,
            axisLabel: {
              interval: 0,
              fontSize: 11,
              rotate: labels.length >= 4 ? 22 : 0,
              width: 92,
              overflow: 'truncate',
              ellipsis: '…',
            },
          },
          yAxis: { type: 'value', name: '负荷率(%)', nameGap: 14, max: Math.ceil(maxPct) },
          series,
        },
        true,
      );
    } else if (activeMode === 'product_weighted' && hasMultiProductBreakdown) {
      const weightByProduct: Record<string, number> = {};
      const totalMix = projectProducts.reduce((acc, p) => acc + Math.max(0.01, p.mix_ratio), 0);
      for (const pk of productKeys) {
        const found = projectProducts.find((p) => p.name === pk || p.sku_code === pk);
        if (found && totalMix > 0) {
          weightByProduct[pk] = Math.max(0.01, found.mix_ratio) / totalMix;
        } else {
          weightByProduct[pk] = 1 / productKeys.length;
        }
      }

      const series: echarts.SeriesOption[] = productKeys.map((pk, idx) => {
        const w = weightByProduct[pk] ?? 1 / productKeys.length;
        const pctLabel = Math.round(w * 100);
        return {
          name: `${pk} (${pctLabel}%)`,
          type: 'bar',
          stack: 'prod_ct',
          barMaxWidth: 52,
          itemStyle: { color: PRODUCT_PALETTE[idx % PRODUCT_PALETTE.length] },
          data: kpis.process_metrics.map((m) => {
            const rawCt = m.product_ct_breakdown?.[pk] ?? m.cycle_time_sec;
            const mach = Math.max(1, m.machines);
            return Number(((rawCt / mach) * w).toFixed(2));
          }),
          ...(idx === 0
            ? {
                markLine: {
                  symbol: ['none', 'none'],
                  lineStyle: { color: '#dc2626', width: 2.5, type: 'dashed' },
                  label: {
                    formatter: `客户节拍 Takt = ${kpis.takt_time_sec}s`,
                    position: 'insideEndTop',
                    color: '#dc2626',
                    fontWeight: 700,
                  },
                  data: [{ yAxis: kpis.takt_time_sec }],
                },
              }
            : {}),
        };
      });

      const maxVal = Math.max(
        kpis.takt_time_sec * 1.15,
        ...kpis.process_metrics.map((m) => m.effective_cycle_sec * 1.15),
      );

      chart.setOption(
        {
          tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            valueFormatter: (v: unknown) => `${Number(v).toFixed(2)} 秒(加权)`,
          },
          legend: { top: 4, left: 0, right: 0, type: 'scroll' },
          grid: { left: 56, right: 24, top: 56, bottom: 68 },
          xAxis: {
            type: 'category',
            data: labels,
            axisLabel: {
              interval: 0,
              fontSize: 11,
              rotate: labels.length >= 4 ? 22 : 0,
              width: 92,
              overflow: 'truncate',
              ellipsis: '…',
            },
          },
          yAxis: { type: 'value', name: '加权周期(s)', nameGap: 14, max: Math.ceil(maxVal) },
          series,
        },
        true,
      );
    } else {
      const netData = kpis.process_metrics.map((m) => m.net_process_sec);
      const coData = kpis.process_metrics.map((m) => m.changeover_per_unit_sec);
      const lossData = kpis.process_metrics.map((m) => m.loss_sec);
      const foreignSecData = kpis.process_metrics.map((m) =>
        Number((m.foreign_equiv_sec_per_unit ?? 0).toFixed(2)),
      );
      const maxBarSec = kpis.process_metrics.map(
        (m) => m.effective_cycle_sec + (m.foreign_equiv_sec_per_unit ?? 0),
      );
      const maxVal = Math.max(
        kpis.takt_time_sec * 1.15,
        ...nodeTakts.map((t) => t * 1.15),
        ...maxBarSec.map((v) => v * 1.15),
      );

      const legendData = [
        '净增值加工 (CT/机台)',
        '单件换型分摊 (CO/批量)',
        '停机与良率损失',
        ...(hasForeign ? ['外部订单占用 (折算)'] : []),
        ...(taktDiffers ? ['工序专属节拍 TT(P)'] : []),
      ];

      const series: echarts.SeriesOption[] = [
        {
          name: '净增值加工 (CT/机台)',
          type: 'bar',
          stack: 'ct',
          barMaxWidth: 52,
          itemStyle: { color: '#2563eb' },
          data: netData,
          ...(taktDiffers
            ? {}
            : {
                markLine: {
                  symbol: ['none', 'none'],
                  lineStyle: { color: '#dc2626', width: 2.5, type: 'dashed' },
                  label: {
                    formatter: `客户节拍 Takt = ${kpis.takt_time_sec}s`,
                    position: 'insideEndTop',
                    color: '#dc2626',
                    fontWeight: 700,
                  },
                  data: [{ yAxis: kpis.takt_time_sec }],
                },
              }),
        },
        {
          name: '单件换型分摊 (CO/批量)',
          type: 'bar',
          stack: 'ct',
          barMaxWidth: 52,
          itemStyle: { color: '#f59e0b' },
          data: coData,
        },
        {
          name: '停机与良率损失',
          type: 'bar',
          stack: 'ct',
          barMaxWidth: 52,
          itemStyle: { color: '#ef4444' },
          data: lossData,
        },
      ];

      if (hasForeign) {
        series.push({
          name: '外部订单占用 (折算)',
          type: 'bar',
          stack: 'ct',
          barMaxWidth: 52,
          itemStyle: { color: '#64748b' },
          data: foreignSecData,
        });
      }
      if (taktDiffers) {
        series.push({
          name: '工序专属节拍 TT(P)',
          type: 'line',
          step: 'middle',
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: { color: '#dc2626', width: 2.5, type: 'dashed' },
          itemStyle: { color: '#dc2626' },
          data: nodeTakts.map((t) => Number(t.toFixed(1))),
        });
      }

      chart.setOption(
        {
          tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'shadow' },
            valueFormatter: (v: unknown) => `${Number(v).toFixed(2)} 秒/件`,
          },
          legend: {
            top: 4,
            left: 0,
            right: 0,
            type: 'scroll',
            data: legendData,
          },
          grid: { left: 56, right: 24, top: 56, bottom: 68 },
          xAxis: {
            type: 'category',
            data: labels,
            axisLabel: {
              interval: 0,
              fontSize: 11,
              rotate: labels.length >= 4 ? 22 : 0,
              width: 92,
              overflow: 'truncate',
              ellipsis: '…',
            },
          },
          yAxis: {
            type: 'value',
            name: '秒/件',
            nameGap: 14,
            max: Math.ceil(maxVal),
          },
          series,
        },
        true,
      );
    }

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined' && chartRef.current) {
      observer = new ResizeObserver(() => chart.resize());
      observer.observe(chartRef.current);
    }
    return () => {
      window.removeEventListener('resize', handleResize);
      observer?.disconnect();
    };
  }, [kpis, activeMode, hasMultiProductBreakdown, productKeys, projectProducts]);

  const handleSplitterPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const container = splitRef.current;
    if (!container) return;
    e.preventDefault();
    const prevSelect = document.body.style.userSelect;
    const prevCursor = document.body.style.cursor;
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'col-resize';
    setDraggingSplit(true);

    let latestPct = leftPct;
    const updateFromClientX = (clientX: number) => {
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0) return;
      const pct = Math.min(75, Math.max(25, ((clientX - rect.left) / rect.width) * 100));
      latestPct = Number(pct.toFixed(1));
      setLeftPct(latestPct);
    };

    const onMove = (ev: PointerEvent) => updateFromClientX(ev.clientX);
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      document.body.style.userSelect = prevSelect;
      document.body.style.cursor = prevCursor;
      setDraggingSplit(false);
      try {
        window.localStorage.setItem(SPLIT_STORAGE_KEY, String(latestPct));
      } catch {
        // 忽略存储受限异常
      }
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  };

  const handleSplitterDoubleClick = () => {
    setLeftPct(DEFAULT_LEFT_PCT);
    try {
      window.localStorage.setItem(SPLIT_STORAGE_KEY, String(DEFAULT_LEFT_PCT));
    } catch {
      // 忽略存储受限异常
    }
  };

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, []);

  const loading = useVsmStore((s) => s.loading);
  const nodeCount = useVsmStore((s) => s.nodes.length);

  // 单品种（未建产品族）时后端用占位品种名 __default__，明细表不展示（主指标已含需求满足率）
  const productRows = (kpis?.product_capacity ?? []).filter((p) => p.product_name !== '__default__');

  if (!kpis) {
    if (loading || nodeCount > 0) {
      return (
        <div className="panel-skeleton-shell">
          <div className="vsm-skeleton" style={{ width: '35%', height: 24 }} />
          <div className="vsm-skeleton" style={{ width: '100%', height: 340 }} />
          <div className="vsm-skeleton" style={{ width: '100%', height: 180 }} />
        </div>
      );
    }
    return (
      <div className="panel-empty">
        <h3>暂无工序节拍数据</h3>
        <p className="muted-note">请先在价值流画布中添加并连接供应商、工序与客户，即可自动生成山积图。</p>
      </div>
    );
  }

  return (
    <div className="analytics-panel">
      {(kpis.formula_deviations?.length ?? 0) > 0 && (
        <div className="deviation-banner-list">
          {kpis.formula_deviations!.map((dev) => (
            <div key={dev.code} className={`deviation-banner is-${dev.severity}`}>
              <strong>{dev.title}：</strong>
              <span>{dev.estimated_bias_range}</span>
              <small>（{dev.trigger_reason}）</small>
            </div>
          ))}
        </div>
      )}
      <div ref={splitRef} className="yamazumi-split">
        <div className="card-block yamazumi-pane-left" style={{ flexBasis: `${leftPct}%` }}>
          <div className="card-header yamazumi-header-row">
            <div>
              <h3>节拍山积图（Yamazumi）</h3>
              <span className="card-sub">
                线平衡率 <strong>{kpis.line_balance_efficiency_pct.toFixed(1)}%</strong> · 瓶颈工序{' '}
                <strong>{kpis.bottleneck_label ?? '-'}</strong>（{kpis.bottleneck_effective_ct_sec}s）
              </span>
            </div>
            <div className="yamazumi-mode-switch" role="group" aria-label="山积图拆解模式">
              <button
                type="button"
                className={`tl-mode-btn ${activeMode === 'component' ? 'is-active' : ''}`}
                onClick={() => setChartMode('component')}
              >
                耗时 (秒)
              </button>
              <button
                type="button"
                className={`tl-mode-btn ${activeMode === 'load_pct' ? 'is-active' : ''}`}
                onClick={() => setChartMode('load_pct')}
              >
                负荷率 (%)
              </button>
              {hasMultiProductBreakdown && (
                <button
                  type="button"
                  className={`tl-mode-btn ${activeMode === 'product_weighted' ? 'is-active' : ''}`}
                  onClick={() => setChartMode('product_weighted')}
                >
                  多产品加权
                </button>
              )}
            </div>
          </div>
          <div ref={chartRef} className="chart-box" />
        </div>

        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="左右分栏拖动条（双击重置比例）"
          title="左右拖动调整宽度，双击恢复默认比例"
          className={`yamazumi-splitter ${draggingSplit ? 'is-dragging' : ''}`}
          onPointerDown={handleSplitterPointerDown}
          onDoubleClick={handleSplitterDoubleClick}
        />

        <div className="card-block yamazumi-pane-right">
          <div className="card-header">
            <h3>工序负荷与产能明细</h3>
            <span className="card-sub">
              {DELIVERABLE_LABEL} <strong>{kpis.theoretical_daily_capacity} 件/天</strong>
              {capacityBasisLabel(kpis.capacity_basis) && (
                <span className="vsm-badge badge-muted" title={capacityBasisHint(kpis.capacity_basis)}>
                  {capacityBasisLabel(kpis.capacity_basis)}
                </span>
              )}
              （需求满足率 {kpis.takt_attainment_pct.toFixed(1)}%）
            </span>
          </div>
          <div className="capacity-mix-foot">{DELIVERABLE_NOTE}</div>
          {productRows.length > 0 && (
            <div className="capacity-mix-block">
              <div className="capacity-mix-title">分品种可交付量与缺口（件/天）</div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>品种</th>
                      <th>日需求</th>
                      <th>可交付</th>
                      <th>满足率</th>
                      <th>缺口</th>
                      <th>卡点</th>
                    </tr>
                  </thead>
                  <tbody>
                    {productRows.map((p) => (
                      <tr key={p.product_name} className={p.gap > 0 ? 'row-danger' : ''}>
                        <td>{p.product_name}</td>
                        <td>{p.daily_demand}</td>
                        <td>{p.attainable}</td>
                        <td>
                          {typeof p.fill_rate_pct === 'number'
                            ? `${p.fill_rate_pct.toFixed(1)}%`
                            : '-'}
                        </td>
                        <td>{p.gap > 0 ? `-${p.gap}` : '0'}</td>
                        <td>
                          {(p.binding_labels?.length ?? 0) > 0 ? (
                            p.binding_labels!.join('、')
                          ) : p.note ? (
                            <span className="text-danger">{p.note}</span>
                          ) : (
                            <span className="text-muted">无</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          {(kpis.bottleneck_constraints?.length ?? 0) > 0 && (
            <div className="capacity-mix-block">
              <div className="capacity-mix-title">瓶颈约束：满载需求超过日产能的节点（件/天）</div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>节点</th>
                      <th>日产能</th>
                      <th>满载需求</th>
                      <th>负荷率</th>
                      <th>涉及品种</th>
                      <th>满足率</th>
                    </tr>
                  </thead>
                  <tbody>
                    {kpis.bottleneck_constraints!.map((c) => (
                      <tr key={c.node_id}>
                        <td>
                          {c.label}
                          <span className="text-muted">（{c.node_type}）</span>
                        </td>
                        <td>{c.capacity_per_day}</td>
                        <td>{c.required_per_day}</td>
                        <td>{c.utilization_pct.toFixed(1)}%</td>
                        <td>{c.products.join('、')}</td>
                        <td>{c.fill_rate_pct.toFixed(1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>工序</th>
                  <th>承接产品</th>
                  <th>参数来源</th>
                  <th>净加工(s)</th>
                  <th>换型分摊(s)</th>
                  <th>损失(s)</th>
                  <th>有效周期(s)</th>
                  <th>节点节拍(s)</th>
                  <th>外部占用</th>
                  <th>BOM倍率</th>
                  <th>负荷率</th>
                  <th>EPEI(天)</th>
                  <th>日产能</th>
                  <th>OEE</th>
                </tr>
              </thead>
              <tbody>
                {kpis.process_metrics.map((m) => (
                  <tr key={m.node_id} className={m.exceeds_takt ? 'row-danger' : ''}>
                    <td>{m.label}</td>
                    <td>
                      {(m.accepted_products?.length ?? 0) > 0 ? (
                        <span title={`承接产品: ${m.accepted_products!.join(' / ')}`}>
                          {m.accepted_products!.join(', ')}
                        </span>
                      ) : (
                        <span className="text-muted">全产品</span>
                      )}
                    </td>
                    <td>
                      {m.data_source && m.data_source in DS_BADGE ? (
                        <span
                          className={`vsm-ds-tag ${DS_BADGE[m.data_source].cls}`}
                          title={m.data_source_note || DS_BADGE[m.data_source].text}
                        >
                          {DS_BADGE[m.data_source].text}
                        </span>
                      ) : (
                        <span className="text-muted">未标注</span>
                      )}
                    </td>
                    <td>{m.net_process_sec}</td>
                    <td>{m.changeover_per_unit_sec}</td>
                    <td>{m.loss_sec}</td>
                    <td>
                      <strong>{m.effective_cycle_sec}</strong>
                    </td>
                    <td>{m.node_takt_time_sec !== undefined ? m.node_takt_time_sec.toFixed(1) : kpis.takt_time_sec}</td>
                    <td>
                      {(m.foreign_load_pct ?? 0) > 0
                        ? `${m.foreign_load_pct!.toFixed(1)}% (${m.foreign_occupied_min_per_day ?? 0}分)`
                        : '-'}
                    </td>
                    <td>×{m.bom_multiplier ?? 1}</td>
                    <td>
                      <span className={m.exceeds_takt ? 'pill-danger' : 'pill-ok'}>
                        {m.load_ratio_pct.toFixed(1)}%
                      </span>
                    </td>
                    <td>{m.epei_days !== undefined ? m.epei_days.toFixed(2) : '-'}</td>
                    <td>{m.daily_capacity}</td>
                    <td>{m.oee_pct.toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
