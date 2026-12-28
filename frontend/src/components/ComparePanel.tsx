import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { Activity, BarChart3, Play, RefreshCw } from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import { useUiStore } from '../store/useUiStore';
import { OTD_BASIS_FOOTNOTE, otdBasisHint, otdBasisLabel } from '../utils/otdBasis';
import {
  BASIS_INCOMPARABLE_NOTE,
  BASIS_UNAVAILABLE_NOTE,
  DELIVERABLE_LABEL,
  capacityBasisHint,
  capacityBasisLabel,
  isLegacyCapacityBasis,
} from '../utils/capacityBasis';
import {
  BACKORDER_INCOMPARABLE_NOTE,
  backorderModeHint,
  backorderModeLabel,
  backorderModesDiffer,
  fmtBackorder,
  isLegacyBackorderMode,
} from '../utils/backorderBasis';

export function ComparePanel({ onSwitchedToCanvas }: { onSwitchedToCanvas?: () => void }) {
  const chartRef = useRef<HTMLDivElement>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [mode, setMode] = useState<'static' | 'simulation'>('static');
  const [simDays, setSimDays] = useState(10);
  const [replications, setReplications] = useState(3);

  const compareData = useVsmStore((s) => s.compareData);
  const simCompareData = useVsmStore((s) => s.simCompareData);
  const simComparing = useVsmStore((s) => s.simComparing);
  const loadComparison = useVsmStore((s) => s.loadComparison);
  const loadSimComparison = useVsmStore((s) => s.loadSimComparison);
  const selectAlternative = useVsmStore((s) => s.selectAlternative);
  const pushToast = useUiStore((s) => s.pushToast);

  // 切换编辑：切到目标方案后跳回价值流画布并给出提示（#37）
  const handleSwitchEdit = async (altId: string, altName: string) => {
    await selectAlternative(altId);
    // 切换失败时 store 已写入 error，由 Toaster 统一提示；这里不跳转
    if (useVsmStore.getState().currentAlternative?.id !== altId) return;
    pushToast(`已切换到方案「${altName}」，已返回价值流画布`, 'success');
    onSwitchedToCanvas?.();
  };

  // 静态对比：各方案主指标口径不一致时提示不可比
  // 静态对比始终实时重算，实际只会出现「按需求结构」与「不可用」两种口径；
  // 只有接口返回旧口径或缺失口径时才沿用旧口径文案
  const capacityBases = compareData ? compareData.items.map((i) => i.kpis.capacity_basis ?? 'unknown') : [];
  const capacityBasisMismatch =
    mode === 'static' && !!compareData && new Set(capacityBases).size > 1;
  const capacityBasisNote = capacityBases.some(isLegacyCapacityBasis)
    ? BASIS_INCOMPARABLE_NOTE
    : BASIS_UNAVAILABLE_NOTE;

  // 仿真对比：各方案欠交口径不一致（含旧口径结果或关闭了欠交补交）时提示不可比
  const backorderMismatch =
    mode === 'simulation' &&
    !!simCompareData &&
    backorderModesDiffer(simCompareData.items.map((i) => i.result.backorder_mode));

  useEffect(() => {
    void loadComparison();
  }, [loadComparison]);

  useEffect(() => {
    if (mode === 'simulation' && !simCompareData && !simComparing) {
      void loadSimComparison({ useLatestSaved: true, simDays, replications });
    }
  }, [mode, simCompareData, simComparing, loadSimComparison, simDays, replications]);

  useEffect(() => {
    if (!chartRef.current) return;
    if (!instanceRef.current) {
      instanceRef.current = echarts.init(chartRef.current);
    }
    const chart = instanceRef.current;

    if (mode === 'static') {
      if (!compareData) {
        chart.clear();
        return;
      }
      const names = compareData.items.map((i) => i.name);
      const ltData = compareData.items.map((i) => i.kpis.total_lead_time_days);
      const bnData = compareData.items.map((i) => i.kpis.bottleneck_effective_ct_sec);

      chart.setOption(
        {
          tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
          legend: { top: 6, data: ['总前置期 PLT (天)', '瓶颈有效周期 (秒)'] },
          grid: { left: 56, right: 56, top: 44, bottom: 40 },
          xAxis: { type: 'category', data: names },
          yAxis: [
            { type: 'value', name: '前置期 (天)' },
            { type: 'value', name: '瓶颈周期 (秒)' },
          ],
          series: [
            {
              name: '总前置期 PLT (天)',
              type: 'bar',
              barMaxWidth: 44,
              itemStyle: { color: '#0284c7' },
              data: ltData,
            },
            {
              name: '瓶颈有效周期 (秒)',
              type: 'bar',
              yAxisIndex: 1,
              barMaxWidth: 44,
              itemStyle: { color: '#f59e0b' },
              data: bnData,
            },
          ],
        },
        true,
      );
    } else {
      if (!simCompareData) {
        chart.clear();
        return;
      }
      const names = simCompareData.items.map((i) => i.name);
      const tpData = simCompareData.items.map((i) => i.result.avg_daily_throughput);
      const p95Data = simCompareData.items.map((i) => i.result.p95_lead_time_days);
      const slData = simCompareData.items.map((i) => i.result.service_level_pct);

      chart.setOption(
        {
          tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
          legend: { top: 6, data: ['日均产出 (件/天)', '按期满足率 (%)', 'P95 前置期 (天)'] },
          grid: { left: 56, right: 64, top: 44, bottom: 40 },
          xAxis: { type: 'category', data: names },
          yAxis: [
            { type: 'value', name: '产出 (件/天)' },
            { type: 'value', name: 'P95 (天) / 满足率 (%)' },
          ],
          series: [
            {
              name: '日均产出 (件/天)',
              type: 'bar',
              barMaxWidth: 40,
              itemStyle: { color: '#2563eb' },
              data: tpData,
            },
            {
              name: '按期满足率 (%)',
              type: 'bar',
              yAxisIndex: 1,
              barMaxWidth: 40,
              itemStyle: { color: '#10b981' },
              data: slData,
            },
            {
              name: 'P95 前置期 (天)',
              type: 'line',
              yAxisIndex: 1,
              lineStyle: { width: 2.5, color: '#f59e0b' },
              itemStyle: { color: '#f59e0b' },
              data: p95Data,
            },
          ],
        },
        true,
      );
    }

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [mode, compareData, simCompareData]);

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, []);

  if (!compareData && mode === 'static') {
    return (
      <div className="panel-skeleton-shell">
        <div className="vsm-skeleton" style={{ width: '40%', height: 24 }} />
        <div className="vsm-skeleton" style={{ width: '100%', height: 300 }} />
        <div className="vsm-skeleton" style={{ width: '100%', height: 200 }} />
      </div>
    );
  }

  return (
    <div className="analytics-panel">
      <div className="compare-header-bar">
        <div>
          <h3>多方案并排对比（现状图 vs 未来图）</h3>
          <span className="card-sub">
            {mode === 'static'
              ? `静态指标基线：${compareData?.baseline_name ?? '-'}`
              : `离散仿真基线：${simCompareData?.baseline_name ?? compareData?.baseline_name ?? '-'}`}
          </span>
        </div>

        <div className="compare-controls">
          <div className="compare-mode-switch">
            <button
              type="button"
              className={`tab-btn ${mode === 'static' ? 'is-active' : ''}`}
              onClick={() => setMode('static')}
            >
              <BarChart3 size={14} /> 静态 KPI 对比
            </button>
            <button
              type="button"
              className={`tab-btn ${mode === 'simulation' ? 'is-active' : ''}`}
              onClick={() => setMode('simulation')}
            >
              <Activity size={14} /> DES 仿真并排对比
            </button>
          </div>

          {mode === 'static' && compareData && (
            <label className="inline-label">
              <span>选择基线：</span>
              <select
                className="select-input compact"
                value={compareData.baseline_id}
                onChange={(e) => void loadComparison(e.target.value)}
              >
                {compareData.items.map((item) => (
                  <option key={item.alternative_id} value={item.alternative_id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
          )}

          {mode === 'simulation' && (
            <div className="sim-cmp-toolbar">
              <label className="inline-label">
                <span>天数</span>
                <input
                  type="number"
                  min={3}
                  max={60}
                  className="num-input compact-num"
                  value={simDays}
                  onChange={(e) => setSimDays(Math.max(3, Number(e.target.value) || 10))}
                />
              </label>
              <label className="inline-label">
                <span>次数</span>
                <input
                  type="number"
                  min={1}
                  max={15}
                  className="num-input compact-num"
                  value={replications}
                  onChange={(e) => setReplications(Math.max(1, Number(e.target.value) || 3))}
                />
              </label>
              <button
                type="button"
                className="btn-primary"
                disabled={simComparing}
                onClick={() =>
                  void loadSimComparison({
                    baselineId: simCompareData?.baseline_id ?? compareData?.baseline_id,
                    useLatestSaved: false,
                    simDays,
                    replications,
                  })
                }
              >
                <Play size={13} /> {simComparing ? '仿真对比中...' : '同参数全量重算'}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={simComparing}
                onClick={() =>
                  void loadSimComparison({
                    baselineId: simCompareData?.baseline_id ?? compareData?.baseline_id,
                    useLatestSaved: true,
                    simDays,
                    replications,
                  })
                }
                title="优先读取各方案最新一次已保存仿真记录"
              >
                <RefreshCw size={13} /> 读取缓存
              </button>
            </div>
          )}
        </div>
      </div>

      {mode === 'static' && compareData && (
        <div className="card-block">
          {capacityBasisMismatch && (
            <div className="deviation-banner is-warning" style={{ marginBottom: 10 }}>
              <span>{capacityBasisNote}</span>
            </div>
          )}
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>方案名称</th>
                  <th>总前置期 PLT</th>
                  <th>前置期压缩</th>
                  <th>增值比 VA%</th>
                  <th>总在制品 WIP</th>
                  <th>WIP 压缩</th>
                  <th>瓶颈工序 / 周期</th>
                  <th>{DELIVERABLE_LABEL}</th>
                  <th>总人数</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {compareData.items.map((item) => {
                  const isBase = item.alternative_id === compareData.baseline_id;
                  return (
                    <tr key={item.alternative_id} className={isBase ? 'row-baseline' : ''}>
                      <td>
                        <strong>{item.name}</strong>
                        {isBase && <span className="vsm-badge badge-info">基线</span>}
                      </td>
                      <td>{item.kpis.total_lead_time_days.toFixed(2)} 天</td>
                      <td>
                        {isBase ? (
                          '-'
                        ) : (
                          <span className={item.lead_time_reduction_pct >= 0 ? 'pill-ok' : 'pill-danger'}>
                            {item.lead_time_reduction_pct >= 0 ? '缩短 ' : '增加 '}
                            {Math.abs(item.lead_time_reduction_pct).toFixed(1)}%
                          </span>
                        )}
                      </td>
                      <td>
                        {item.kpis.va_ratio_pct.toFixed(3)}%
                        {!isBase && (
                          <span className="delta-sub">
                            ({item.delta_va_ratio_pct >= 0 ? '+' : ''}
                            {item.delta_va_ratio_pct.toFixed(3)}%)
                          </span>
                        )}
                      </td>
                      <td>{item.kpis.total_wip_units} 件</td>
                      <td>
                        {isBase ? (
                          '-'
                        ) : (
                          <span className={item.wip_reduction_pct >= 0 ? 'pill-ok' : 'pill-danger'}>
                            {item.wip_reduction_pct >= 0 ? '减少 ' : '增加 '}
                            {Math.abs(item.wip_reduction_pct).toFixed(1)}%
                          </span>
                        )}
                      </td>
                      <td>
                        {item.kpis.bottleneck_label ?? '-'} ({item.kpis.bottleneck_effective_ct_sec}s)
                      </td>
                      <td>
                        {item.kpis.capacity_basis === 'unavailable' ? (
                          // 不可用时不显示数值与差值，避免被读成「0 件/天、比基线少多少」
                          <span
                            className="vsm-badge badge-muted"
                            title={capacityBasisHint(item.kpis.capacity_basis)}
                          >
                            不可用
                          </span>
                        ) : (
                          <>
                            {item.kpis.theoretical_daily_capacity} 件/天
                            {capacityBasisLabel(item.kpis.capacity_basis) && (
                              <span
                                className={`vsm-badge ${
                                  isLegacyCapacityBasis(item.kpis.capacity_basis) ? 'badge-warn' : 'badge-muted'
                                }`}
                                title={capacityBasisHint(item.kpis.capacity_basis)}
                              >
                                {capacityBasisLabel(item.kpis.capacity_basis)}
                              </span>
                            )}
                            {!isBase && item.delta_capacity_per_day !== 0 && (
                              <span className="delta-sub">
                                ({item.delta_capacity_per_day > 0 ? '+' : ''}
                                {item.delta_capacity_per_day})
                              </span>
                            )}
                          </>
                        )}
                      </td>
                      <td>{item.kpis.total_operators} 人</td>
                      <td>
                        <button
                          type="button"
                          className="link-btn"
                          onClick={() => void handleSwitchEdit(item.alternative_id, item.name)}
                        >
                          切换编辑
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {mode === 'simulation' && (
        <div className="card-block">
          {!simCompareData ? (
            <div className="empty-box">
              {simComparing ? '正在对各方案执行同种子离散事件仿真，请稍候...' : '点击上方按钮开始全方案 DES 仿真对比'}
            </div>
          ) : (
            <>
              {backorderMismatch && (
                <div className="deviation-banner is-warning" style={{ marginBottom: 10 }}>
                  <span>{BACKORDER_INCOMPARABLE_NOTE}</span>
                </div>
              )}
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>方案名称</th>
                      <th>数据来源</th>
                      <th>实际日均产出</th>
                      <th>按期满足率</th>
                      <th>准交率 OTD</th>
                      <th>最终交付率</th>
                      <th>期末欠交</th>
                      <th>均值 / P95 前置期</th>
                      <th>平均 WIP</th>
                      <th>仿真瓶颈与利用率</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                <tbody>
                  {simCompareData.items.map((item) => {
                    const isBase = item.alternative_id === simCompareData.baseline_id;
                    const r = item.result;
                    const basisLabel = otdBasisLabel(r.on_time_delivery_basis);
                    const basisHint = otdBasisHint(r.on_time_delivery_basis);
                    const modeLabel = backorderModeLabel(r.backorder_mode);
                    const modeHint = backorderModeHint(r.backorder_mode);
                    return (
                      <tr key={item.alternative_id} className={isBase ? 'row-baseline' : ''}>
                        <td>
                          <strong>{item.name}</strong>
                          {isBase && <span className="vsm-badge badge-info">基线</span>}
                        </td>
                        <td>
                          <span className="vsm-pill">{item.from_cache ? '已保存缓存' : '同参实时'}</span>
                        </td>
                        <td>
                          <strong>{r.avg_daily_throughput}</strong> 件/天
                          {!isBase && (
                            <span className="delta-sub">
                              ({item.delta_throughput >= 0 ? '+' : ''}
                              {item.delta_throughput})
                            </span>
                          )}
                        </td>
                        <td>
                          <span className={r.service_level_pct >= 95 ? 'pill-ok' : 'pill-danger'}>
                            {r.service_level_pct.toFixed(1)}%
                          </span>
                          {!isBase && (
                            <span className="delta-sub">
                              ({item.delta_service_level_pct >= 0 ? '+' : ''}
                              {item.delta_service_level_pct.toFixed(1)}%)
                            </span>
                          )}
                        </td>
                        <td>
                          {(r.on_time_delivery_pct ?? r.service_level_pct).toFixed(1)}%
                          {basisLabel && (
                            <span className="delta-sub" title={basisHint}>
                              {basisLabel}
                            </span>
                          )}
                        </td>
                        <td>
                          {fmtBackorder(r.final_delivery_rate_pct, 1, '%')}
                          {modeLabel && (
                            <span
                              className={`vsm-badge ${
                                isLegacyBackorderMode(r.backorder_mode) ? 'badge-warn' : 'badge-muted'
                              }`}
                              title={modeHint}
                            >
                              {modeLabel}
                            </span>
                          )}
                        </td>
                        <td>{fmtBackorder(r.backorder_end_units)} 件</td>
                        <td>
                          {r.avg_lead_time_days.toFixed(2)} / {r.p95_lead_time_days.toFixed(2)} 天
                          {!isBase && (
                            <span className="delta-sub">
                              ({item.lead_time_reduction_pct >= 0 ? '↓' : '↑'}
                              {Math.abs(item.lead_time_reduction_pct).toFixed(1)}%)
                            </span>
                          )}
                        </td>
                        <td>
                          {r.avg_wip_units} 件
                          {!isBase && (
                            <span className="delta-sub">
                              ({item.delta_wip_units >= 0 ? '+' : ''}
                              {item.delta_wip_units})
                            </span>
                          )}
                        </td>
                        <td>
                          {r.sim_bottleneck_label ?? '-'} ({r.sim_bottleneck_util_pct.toFixed(1)}%)
                        </td>
                        <td>
                          <button
                            type="button"
                            className="link-btn"
                            onClick={() => void handleSwitchEdit(item.alternative_id, item.name)}
                          >
                            切换编辑
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <p className="muted-note" style={{ marginTop: 8, maxWidth: 'none' }}>
                {OTD_BASIS_FOOTNOTE}
              </p>
              </div>
            </>
          )}
        </div>
      )}

      <div className="card-block">
        <div className="card-header">
          <h3>{mode === 'static' ? '关键静态指标对比柱状图' : 'DES 产出、按期满足率与 P95 前置期对比图'}</h3>
        </div>
        <div ref={chartRef} className="chart-box" />
      </div>
    </div>
  );
}
