import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { AlertTriangle, CalendarClock, PackagePlus, Play, Square, Trash2 } from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type { SimulationConfig } from '../types/vsm';
import { OTD_BASIS_FOOTNOTE, otdBasisHint, otdBasisLabel } from '../utils/otdBasis';
import {
  capacityBasisHint,
  capacityBasisLabel,
  isLegacyCapacityBasis,
} from '../utils/capacityBasis';
import {
  BACKORDER_LOST_SALES_NOTE,
  BACKORDER_MODE_HINTS,
  BACKORDER_NOTE,
  BACKORDER_TOGGLE_HINT,
  backorderModeLabel,
  fmtBackorder,
  isLegacyBackorderMode,
} from '../utils/backorderBasis';
import { InputSnapshotBar } from './InputSnapshotBar';

export function SimulationPanel() {
  const statesChartRef = useRef<HTMLDivElement>(null);
  const wipChartRef = useRef<HTMLDivElement>(null);
  const backlogChartRef = useRef<HTMLDivElement>(null);
  const statesChartInst = useRef<echarts.ECharts | null>(null);
  const wipChartInst = useRef<echarts.ECharts | null>(null);
  const backlogChartInst = useRef<echarts.ECharts | null>(null);

  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const simulationRuns = useVsmStore((s) => s.simulationRuns);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const simRunning = useVsmStore((s) => s.simRunning);
  const simProgress = useVsmStore((s) => s.simProgress);
  const runSimulation = useVsmStore((s) => s.runSimulation);
  const cancelSimulation = useVsmStore((s) => s.cancelSimulation);
  const selectSimulationRun = useVsmStore((s) => s.selectSimulationRun);
  const deleteSimulationRun = useVsmStore((s) => s.deleteSimulationRun);
  const rerunSimulation = useVsmStore((s) => s.rerunSimulation);
  const createShiftCalendar = useVsmStore((s) => s.createShiftCalendar);
  const deleteShiftCalendar = useVsmStore((s) => s.deleteShiftCalendar);
  const createProduct = useVsmStore((s) => s.createProduct);
  const deleteProduct = useVsmStore((s) => s.deleteProduct);

  const currentProject = projects.find((p) => p.id === currentProjectId);

  const [config, setConfig] = useState<SimulationConfig>({
    sim_days: 20,
    warmup_days: 3,
    replications: 5,
    base_seed: 42,
    ct_cv: 0.1,
    mttr_min: 20,
    enable_breakdowns: true,
    enable_rework: false,
    enable_backorder: true,
    shift_calendar_id: null,
  });

  const [showMetaMgr, setShowMetaMgr] = useState(false);

  const res = currentSimulation?.result ?? null;

  // 图 1：工序五态堆叠条形图
  useEffect(() => {
    if (!statesChartRef.current) return;
    if (!statesChartInst.current) {
      statesChartInst.current = echarts.init(statesChartRef.current);
    }
    const chart = statesChartInst.current;
    if (!res || res.process_metrics.length === 0) {
      chart.clear();
      return;
    }

    const labels = res.process_metrics.map((m) => m.label);
    const hasForeign = res.process_metrics.some((m) => (m.foreign_working_pct ?? 0) > 0);
    const legendData = hasForeign
      ? ['本线加工', '外部订单占用', '换型准备', '设备故障', '下游阻塞', '来料饥饿']
      : ['正常加工', '换型准备', '设备故障', '下游阻塞', '来料饥饿'];
    const workingSeries = hasForeign
      ? [
          {
            name: '本线加工',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#2563eb' },
            data: res.process_metrics.map((m) =>
              Number(Math.max(0, m.working_pct - (m.foreign_working_pct ?? 0)).toFixed(2)),
            ),
          },
          {
            name: '外部订单占用',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#64748b' },
            data: res.process_metrics.map((m) => m.foreign_working_pct ?? 0),
          },
        ]
      : [
          {
            name: '正常加工',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#2563eb' },
            data: res.process_metrics.map((m) => m.working_pct),
          },
        ];

    chart.setOption(
      {
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'shadow' },
          valueFormatter: (v: unknown) => `${Number(v).toFixed(1)}%`,
        },
        legend: {
          top: 4,
          data: legendData,
        },
        grid: { left: 120, right: 24, top: 40, bottom: 26 },
        xAxis: { type: 'value', max: 100, name: '%' },
        yAxis: { type: 'category', data: labels, inverse: true },
        series: [
          ...workingSeries,
          {
            name: '换型准备',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#f59e0b' },
            data: res.process_metrics.map((m) => m.changeover_pct),
          },
          {
            name: '设备故障',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#dc2626' },
            data: res.process_metrics.map((m) => m.breakdown_pct),
          },
          {
            name: '下游阻塞',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#7c3aed' },
            data: res.process_metrics.map((m) => m.blocked_pct),
          },
          {
            name: '来料饥饿',
            type: 'bar',
            stack: 'total',
            itemStyle: { color: '#94a3b8' },
            data: res.process_metrics.map((m) => m.starved_pct),
          },
        ],
      },
      true,
    );

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [res]);

  // 图 2：WIP 与缓冲演化曲线
  useEffect(() => {
    if (!wipChartRef.current) return;
    if (!wipChartInst.current) {
      wipChartInst.current = echarts.init(wipChartRef.current);
    }
    const chart = wipChartInst.current;
    if (!res || res.wip_series.length === 0) {
      chart.clear();
      return;
    }

    const days = res.wip_series.map((p) => `第${p.day}天`);
    const bufPalette = ['#0284c7', '#059669', '#d97706', '#7c3aed', '#db2777', '#0f766e'];
    const bufSeries = res.buffer_metrics.map((b, idx) => ({
      name: b.label,
      type: 'line',
      smooth: true,
      showSymbol: false,
      lineStyle: { width: 1.5, type: 'dashed' },
      itemStyle: { color: bufPalette[idx % bufPalette.length] },
      data: res.wip_series.map((p) => p.buffers[b.node_id] ?? 0),
    }));

    chart.setOption({
      tooltip: { trigger: 'axis' },
      legend: {
        top: 4,
        type: 'scroll',
        data: ['总在制品 WIP', ...res.buffer_metrics.map((b) => b.label)],
      },
      grid: { left: 56, right: 24, top: 44, bottom: 32 },
      xAxis: { type: 'category', data: days },
      yAxis: { type: 'value', name: '件' },
      series: [
        {
          name: '总在制品 WIP',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 3, color: '#0f172a' },
          itemStyle: { color: '#0f172a' },
          areaStyle: { color: 'rgba(15, 23, 42, 0.08)' },
          data: res.wip_series.map((p) => p.total_wip),
          markLine:
            res.warmup_days > 0
              ? {
                  symbol: ['none', 'none'],
                  lineStyle: { color: '#dc2626', type: 'dashed', width: 1.5 },
                  label: { formatter: `预热结束 (${res.warmup_days}天)` },
                  data: [
                    {
                      xAxis: Math.max(
                        0,
                        res.wip_series.findIndex((p) => p.day >= res.warmup_days),
                      ),
                    },
                  ],
                }
              : undefined,
        },
        ...bufSeries,
      ],
    });

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [res]);

  // 图 3：每日末欠交与当日缺货（仅欠交模型结果有数据）
  useEffect(() => {
    if (!backlogChartRef.current) {
      // 旧口径结果不渲染曲线区：释放上一条记录留下的图表实例
      backlogChartInst.current?.dispose();
      backlogChartInst.current = null;
      return;
    }
    if (backlogChartInst.current && backlogChartInst.current.getDom() !== backlogChartRef.current) {
      backlogChartInst.current.dispose();
      backlogChartInst.current = null;
    }
    if (!backlogChartInst.current) {
      backlogChartInst.current = echarts.init(backlogChartRef.current);
    }
    const chart = backlogChartInst.current;
    const series = res?.daily_series ?? [];
    const hasBackorder = series.some((p) => typeof p.backorder_units === 'number');
    if (!res || series.length === 0 || !hasBackorder) {
      chart.clear();
      return;
    }

    const days = series.map((p) => `第${p.day}天`);
    chart.setOption(
      {
        tooltip: { trigger: 'axis' },
        legend: { top: 4, data: ['每日末欠交', '当日缺货'] },
        grid: { left: 56, right: 24, top: 44, bottom: 32 },
        xAxis: { type: 'category', data: days },
        yAxis: { type: 'value', name: '件' },
        series: [
          {
            name: '每日末欠交',
            type: 'line',
            smooth: true,
            showSymbol: false,
            lineStyle: { width: 2.5, color: '#dc2626' },
            itemStyle: { color: '#dc2626' },
            areaStyle: { color: 'rgba(220, 38, 38, 0.08)' },
            data: series.map((p) => p.backorder_units ?? 0),
          },
          {
            name: '当日缺货',
            type: 'bar',
            barMaxWidth: 18,
            itemStyle: { color: '#f59e0b' },
            data: series.map((p) => p.stockout_units),
          },
        ],
      },
      true,
    );

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [res]);

  useEffect(() => {
    return () => {
      statesChartInst.current?.dispose();
      statesChartInst.current = null;
      wipChartInst.current?.dispose();
      wipChartInst.current = null;
      backlogChartInst.current?.dispose();
      backlogChartInst.current = null;
    };
  }, []);

  const handleAddCalendar = async () => {
    const name = window.prompt('请输入班次日历名称：', '双班制（16h · 5天）');
    if (!name?.trim()) return;
    const hoursStr = window.prompt('每日有效工时（小时，例如 8、16、24）：', '16');
    const hours = Math.min(24, Math.max(1, Number(hoursStr || 8)));
    await createShiftCalendar(name.trim(), 5, [{ start_hour: 6, end_hour: Math.min(24, 6 + hours) }]);
  };

  const handleAddProduct = async () => {
    const name = window.prompt('请输入产品族名称：', '总成 B 系列');
    if (!name?.trim()) return;
    const ratioStr = window.prompt('混线需求占比 (0.1 ~ 1.0)：', '0.35');
    const ratio = Math.min(1, Math.max(0.05, Number(ratioStr || 0.35)));
    await createProduct(name.trim(), `SKU-${Date.now().toString(36).slice(-4)}`, 100, ratio);
  };

  if (!currentAlternative) {
    return <div className="empty-box">请先选择或创建一个方案。</div>;
  }

  return (
    <div className="analytics-panel">
      {/* 顶部仿真控制条 */}
      <div className="card-block sim-toolbar">
        <div className="sim-params-grid">
          <label className="sim-field">
            <span>班次日历</span>
            <select
              className="select-input"
              value={config.shift_calendar_id ?? ''}
              onChange={(e) =>
                setConfig((c) => ({ ...c, shift_calendar_id: e.target.value || null }))
              }
            >
              <option value="">跟随方案默认 ({(currentAlternative.available_time_sec_per_day / 3600).toFixed(1)}h)</option>
              {(currentProject?.shift_calendars ?? []).map((cal) => (
                <option key={cal.id} value={cal.id}>
                  {cal.name} ({(cal.daily_working_sec / 3600).toFixed(1)}h)
                </option>
              ))}
            </select>
          </label>

          <label className="sim-field">
            <span>仿真天数</span>
            <input
              type="number"
              className="text-input"
              min={1}
              max={90}
              value={config.sim_days}
              onChange={(e) => setConfig((c) => ({ ...c, sim_days: Math.max(1, Number(e.target.value)) }))}
            />
          </label>

          <label className="sim-field">
            <span>预热天数</span>
            <input
              type="number"
              className="text-input"
              min={0}
              max={30}
              value={config.warmup_days}
              onChange={(e) =>
                setConfig((c) => ({
                  ...c,
                  warmup_days: Math.min(c.sim_days - 0.5, Math.max(0, Number(e.target.value))),
                }))
              }
            />
          </label>

          <label className="sim-field">
            <span>蒙特卡洛次数</span>
            <input
              type="number"
              className="text-input"
              min={1}
              max={30}
              value={config.replications}
              onChange={(e) =>
                setConfig((c) => ({ ...c, replications: Math.min(30, Math.max(1, Number(e.target.value))) }))
              }
            />
          </label>

          <label className="sim-field">
            <span>CT 波动系数 (CV)</span>
            <input
              type="number"
              className="text-input"
              step={0.05}
              min={0}
              max={0.5}
              value={config.ct_cv}
              onChange={(e) =>
                setConfig((c) => ({ ...c, ct_cv: Math.min(0.5, Math.max(0, Number(e.target.value))) }))
              }
            />
          </label>

          <label className="sim-field">
            <span>平均修复 MTTR (分)</span>
            <input
              type="number"
              className="text-input"
              min={1}
              max={480}
              value={config.mttr_min}
              onChange={(e) =>
                setConfig((c) => ({ ...c, mttr_min: Math.max(1, Number(e.target.value)) }))
              }
            />
          </label>

          <div className="sim-toggles">
            <label className="field-check">
              <input
                type="checkbox"
                checked={config.enable_breakdowns}
                onChange={(e) => setConfig((c) => ({ ...c, enable_breakdowns: e.target.checked }))}
              />
              <span>随机故障 (MTBF/MTTR)</span>
            </label>
            <label className="field-check">
              <input
                type="checkbox"
                checked={config.enable_rework}
                onChange={(e) => setConfig((c) => ({ ...c, enable_rework: e.target.checked }))}
              />
              <span>不良品返工（否则报废）</span>
            </label>
            <label className="field-check" title={BACKORDER_TOGGLE_HINT}>
              <input
                type="checkbox"
                checked={config.enable_backorder ?? true}
                onChange={(e) => setConfig((c) => ({ ...c, enable_backorder: e.target.checked }))}
              />
              <span>欠交补交（缺货入队，到货优先补交）</span>
            </label>
          </div>
        </div>

        <div className="sim-actions-row">
          <button
            type="button"
            className="sim-run-btn"
            disabled={simRunning}
            onClick={() => void runSimulation(config)}
          >
            <Play size={14} /> {simRunning ? '正在仿真计算...' : '运行离散仿真'}
          </button>

          {simRunning && simProgress && (
            <div className="sim-progress-wrap">
              <div className="sim-progress-meta">
                <span>
                  进度：{simProgress.completed} / {simProgress.total} 次蒙特卡洛 ·{' '}
                  {simProgress.pct.toFixed(0)}%
                </span>
              </div>
              <div className="sim-progress-track">
                <div
                  className="sim-progress-fill"
                  style={{ width: `${Math.max(4, simProgress.pct)}%` }}
                />
              </div>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void cancelSimulation()}
                title="中止当前仿真计算"
              >
                <Square size={12} /> 取消仿真
              </button>
            </div>
          )}

          <button
            type="button"
            className="action-btn"
            onClick={() => setShowMetaMgr((v) => !v)}
          >
            <CalendarClock size={14} /> 班次日历与产品族 ({currentProject?.products.length ?? 0}产品)
          </button>

          {simulationRuns.length > 0 && (
            <div className="sim-history-box">
              <span>历史记录：</span>
              <select
                className="select-input"
                value={currentSimulation?.id ?? ''}
                onChange={(e) => selectSimulationRun(e.target.value)}
              >
                {simulationRuns.map((r) => (
                  <option key={r.id} value={r.id}>
                    {new Date(r.created_at).toLocaleString()} · 日均 {r.result.avg_daily_throughput}件 · PLT{' '}
                    {r.result.avg_lead_time_days}天
                    {r.snapshot?.graph_changed ? ' · 基于旧输入' : ''}
                    {!r.snapshot ? ' · 无输入快照' : ''}
                  </option>
                ))}
              </select>
              {currentSimulation && (
                <button
                  type="button"
                  className="icon-btn-danger"
                  onClick={() => void deleteSimulationRun(currentSimulation.id)}
                  title="删除当前仿真记录"
                >
                  <Trash2 size={14} />
                </button>
              )}
            </div>
          )}

          {currentSimulation && (
            <InputSnapshotBar
              snapshot={currentSimulation.snapshot}
              onRerun={() => rerunSimulation(currentSimulation.id)}
            />
          )}
        </div>
      </div>

      {/* 班次日历与多产品族管理区 */}
      {showMetaMgr && currentProject && (
        <div className="analytics-grid">
          <div className="card-block">
            <div className="card-header">
              <h3>班次日历管理</h3>
              <button type="button" className="link-btn" onClick={() => void handleAddCalendar()}>
                + 新增班次日历
              </button>
            </div>
            <table className="data-table">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>每周工作天数</th>
                  <th>每日有效工时</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {currentProject.shift_calendars.map((cal) => (
                  <tr key={cal.id}>
                    <td>{cal.name}</td>
                    <td>{cal.workdays_per_week} 天/周</td>
                    <td>{(cal.daily_working_sec / 3600).toFixed(1)} 小时</td>
                    <td>
                      <button
                        type="button"
                        className="icon-btn-danger"
                        onClick={() => void deleteShiftCalendar(cal.id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card-block">
            <div className="card-header">
              <h3>多产品族混线配置（影响换型触发）</h3>
              <button type="button" className="link-btn" onClick={() => void handleAddProduct()}>
                <PackagePlus size={12} /> + 新增产品族
              </button>
            </div>
            <table className="data-table">
              <thead>
                <tr>
                  <th>产品名称</th>
                  <th>SKU</th>
                  <th>混线权重</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {currentProject.products.map((prod) => (
                  <tr key={prod.id}>
                    <td>{prod.name}</td>
                    <td>{prod.sku_code}</td>
                    <td>{(prod.mix_ratio * 100).toFixed(0)}%</td>
                    <td>
                      <button
                        type="button"
                        className="icon-btn-danger"
                        onClick={() => void deleteProduct(prod.id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {!res ? (
        <div className="card-block empty-box">
          点击上方「<strong>运行离散仿真</strong>」，即可将当前价值流图编译为本地离散事件模型，验证动态阻塞、饥饿、换型、故障与真实交期分布。
        </div>
      ) : (
        <>
          {/* 预热期提示（期初库存高于预热期且吞吐高于瓶颈/需求时） */}
          {res.warmup_warning && (
            <div className="deviation-banner is-warning" style={{ marginBottom: 10 }}>
              <AlertTriangle size={15} />
              <span>{res.warmup_warning}</span>
            </div>
          )}

          {/* 动态 KPI vs 静态 KPI 总览 */}
          <div className="sim-kpi-row">
            <div className="card-block sim-stat-card">
              <span>仿真日均产出 / 目标需求</span>
              <strong>
                {res.avg_daily_throughput} / {res.target_daily_demand} 件/天
              </strong>
              <small>
                静态可交付量：{res.static_daily_capacity} 件/天
                {capacityBasisLabel(res.static_capacity_basis) && (
                  <span
                    className={`vsm-badge ${
                      isLegacyCapacityBasis(res.static_capacity_basis) ? 'badge-warn' : 'badge-muted'
                    }`}
                    title={capacityBasisHint(res.static_capacity_basis)}
                  >
                    {capacityBasisLabel(res.static_capacity_basis)}
                  </span>
                )}
                {(res.static_unconstrained_daily_capacity ?? 0) > 0 &&
                  ` · 设备理论总产能（诊断）${res.static_unconstrained_daily_capacity} 件/天`}
                {typeof res.bottleneck_daily_output === 'number' && res.bottleneck_daily_output > 0
                  ? ` · 瓶颈产出 ${res.bottleneck_daily_output}`
                  : ''}
                {typeof res.customer_daily_shipments === 'number' && res.customer_daily_shipments > 0
                  ? ` · 客户交付 ${res.customer_daily_shipments}`
                  : ''}
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>按期满足率（当期货物满足）</span>
              <strong className={res.service_level_pct < 95 ? 'text-danger' : 'text-ok'}>
                {res.service_level_pct.toFixed(1)}%
              </strong>
              <small>
                最终交付率 {fmtBackorder(res.final_delivery_rate_pct, 1, '%')} · 累计完工{' '}
                {res.total_completed_units} 件 · 报废 {res.total_scrap_units} 件
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>准交率 OTD（交付达成率）</span>
              <strong className={(res.on_time_delivery_pct ?? 100) < 95 ? 'text-danger' : 'text-ok'}>
                {typeof res.on_time_delivery_pct === 'number'
                  ? `${res.on_time_delivery_pct.toFixed(1)}%`
                  : '—'}
              </strong>
              <small title={otdBasisHint(res.on_time_delivery_basis)}>
                口径：{otdBasisLabel(res.on_time_delivery_basis) ?? '未标注'}
                {res.on_time_delivery_basis === 'legacy' ? ' · 建议重新运行仿真' : ' · 分母含缺货需求'}
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>仿真平均 / P95 前置期</span>
              <strong>
                {res.avg_lead_time_days.toFixed(2)} 天 / P95 {res.p95_lead_time_days.toFixed(2)} 天
              </strong>
              <small>静态前置期口径：{res.static_lead_time_days.toFixed(2)} 天</small>
            </div>
            <div className="card-block sim-stat-card">
              <span>平均 / 峰值在制品 (WIP)</span>
              <strong>
                {res.avg_wip_units} / 峰 {res.max_wip_units} 件
              </strong>
              <small>
                实验：{res.sim_days}天（预热 {res.warmup_days}天）× {res.replications}次
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>仿真综合负荷瓶颈</span>
              <strong className="text-danger">
                {res.sim_bottleneck_label ?? '-'} ({res.sim_bottleneck_util_pct.toFixed(1)}%)
              </strong>
              <small>含加工与换型占比</small>
            </div>
          </div>

          {(res.formula_deviations?.length ?? 0) > 0 && (
            <div className="deviation-banner-list">
              {res.formula_deviations!.map((dev) => (
                <div key={dev.code} className={`deviation-banner is-${dev.severity}`}>
                  <strong>{dev.title}：</strong>
                  <span>{dev.estimated_bias_range}</span>
                  <small>（{dev.trigger_reason}；{dev.recommendation}）</small>
                </div>
              ))}
            </div>
          )}

          {/* 欠交与补交（P2：欠交入队、到货优先补交） */}
          <div className="card-block">
            <div className="card-header">
              <h3>欠交与补交</h3>
              {backorderModeLabel(res.backorder_mode) && (
                <span
                  className={`vsm-badge ${
                    isLegacyBackorderMode(res.backorder_mode) ? 'badge-warn' : 'badge-muted'
                  }`}
                  title={BACKORDER_MODE_HINTS[res.backorder_mode ?? 'legacy']}
                >
                  {backorderModeLabel(res.backorder_mode)}
                </span>
              )}
            </div>
            {isLegacyBackorderMode(res.backorder_mode) ? (
              <p className="muted-note" style={{ maxWidth: 'none' }}>
                该结果生成于欠交模型上线之前，不含欠交与最终交付率指标；请重新运行仿真后再查看。
              </p>
            ) : (
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>期末欠交</th>
                      <th>峰值欠交</th>
                      <th>平均欠交</th>
                      <th>累计补交</th>
                      <th>补交延迟 均值 / P95</th>
                      <th>最终交付率</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>
                        <strong>{fmtBackorder(res.backorder_end_units)}</strong> 件
                      </td>
                      <td>{fmtBackorder(res.backorder_peak_units)} 件</td>
                      <td>{fmtBackorder(res.backorder_avg_units)} 件</td>
                      <td>{fmtBackorder(res.backorder_fulfilled_units)} 件</td>
                      <td>
                        {fmtBackorder(res.backorder_avg_delay_days, 2)} /{' '}
                        {fmtBackorder(res.backorder_p95_delay_days, 2)} 天
                      </td>
                      <td className={(res.final_delivery_rate_pct ?? 100) < 95 ? 'text-danger' : 'text-ok'}>
                        <strong>{fmtBackorder(res.final_delivery_rate_pct, 1, '%')}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
            {!isLegacyBackorderMode(res.backorder_mode) && (
              <div style={{ marginTop: 10 }}>
                <div className="card-header">
                  <h3>每日末欠交与当日缺货</h3>
                  <span className="card-sub">均值聚合自 {res.replications} 次随机实验</span>
                </div>
                <div ref={backlogChartRef} className="chart-box" />
              </div>
            )}
            {res.backorder_mode === 'backorder' && (
              <p className="muted-note" style={{ marginTop: 8, maxWidth: 'none' }}>
                {BACKORDER_NOTE}
              </p>
            )}
            {res.backorder_mode === 'lost_sales' && (
              <p className="muted-note" style={{ marginTop: 8, maxWidth: 'none' }}>
                {BACKORDER_LOST_SALES_NOTE}
              </p>
            )}
          </div>

          {/* 两大可视化图表 */}
          <div className="analytics-grid">
            <div className="card-block">
              <div className="card-header">
                <h3>工序五态时间占比（DES 实测）</h3>
                <span className="card-sub">加工 + 换型 + 故障 + 阻塞 + 饥饿 = 100%</span>
              </div>
              <div ref={statesChartRef} className="chart-box" />
            </div>

            <div className="card-block">
              <div className="card-header">
                <h3>在制品（WIP）与缓冲库存演化曲线</h3>
                <span className="card-sub">均值聚合自 {res.replications} 次随机实验</span>
              </div>
              <div ref={wipChartRef} className="chart-box" />
            </div>
          </div>

          {/* 分产品离散仿真 KPI 明细（仅多产品场景显示） */}
          {(res.product_metrics?.length ?? 0) >= 2 && (
            <div className="card-block">
              <div className="card-header">
                <h3>分产品离散仿真 KPI 明细 ({res.product_metrics!.length} 类产品)</h3>
                <span className="card-sub">各产品沿各自被允许路线仿真，独立统计产出、交期与满足率</span>
              </div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>产品名称</th>
                      <th>目标日需</th>
                      <th>仿真日均产出</th>
                      <th>累计完工</th>
                      <th>平均前置期</th>
                      <th>P95 前置期</th>
                      <th>按期满足率</th>
                      <th>
                        准交率 OTD
                        {otdBasisLabel(res.on_time_delivery_basis) && (
                          <span
                            className="vsm-badge badge-muted"
                            title={otdBasisHint(res.on_time_delivery_basis)}
                          >
                            {otdBasisLabel(res.on_time_delivery_basis)}
                          </span>
                        )}
                      </th>
                      <th>最终交付率</th>
                      <th>期末欠交</th>
                    </tr>
                  </thead>
                  <tbody>
                    {res.product_metrics!.map((pm) => (
                      <tr key={pm.product_name}>
                        <td>
                          <strong>{pm.product_name}</strong>
                        </td>
                        <td>{pm.target_daily_demand} 件/天</td>
                        <td>{pm.avg_daily_throughput} 件/天</td>
                        <td>{pm.total_completed_units} 件</td>
                        <td>{pm.avg_lead_time_days.toFixed(2)} 天</td>
                        <td>{pm.p95_lead_time_days.toFixed(2)} 天</td>
                        <td className={pm.service_level_pct < 95 ? 'text-danger' : 'text-ok'}>
                          {pm.service_level_pct.toFixed(1)}%
                        </td>
                        <td>{pm.on_time_delivery_pct.toFixed(1)}%</td>
                        <td className={(pm.final_delivery_rate_pct ?? 100) < 95 ? 'text-danger' : 'text-ok'}>
                          {fmtBackorder(pm.final_delivery_rate_pct, 1, '%')}
                        </td>
                        <td>{fmtBackorder(pm.backorder_end_units)} 件</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted-note" style={{ marginTop: 8, maxWidth: 'none' }}>
                {OTD_BASIS_FOOTNOTE}
              </p>
            </div>
          )}

          {/* 工序与缓冲明细表 */}
          <div className="analytics-grid">
            <div className="card-block">
              <div className="card-header">
                <h3>各工序动态仿真明细</h3>
              </div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>工序</th>
                      <th>加工%</th>
                      <th>换型%</th>
                      <th>故障%</th>
                      <th>阻塞%</th>
                      <th>饥饿%</th>
                      <th>实测周期(s)</th>
                      <th>完工/报废</th>
                    </tr>
                  </thead>
                  <tbody>
                    {res.process_metrics.map((m) => (
                      <tr
                        key={m.node_id}
                        className={m.node_id === res.sim_bottleneck_node_id ? 'row-danger' : ''}
                      >
                        <td>
                          <strong>{m.label}</strong>
                          {(m.foreign_working_pct ?? 0) > 0 && (
                            <span className="vsm-foreign-inline" title={`外部订单累计完工 ${m.foreign_completed_units ?? 0} 件`}>
                              含外单 {m.foreign_working_pct!.toFixed(1)}%
                            </span>
                          )}
                        </td>
                        <td>{m.working_pct.toFixed(1)}%</td>
                        <td>{m.changeover_pct.toFixed(1)}%</td>
                        <td>{m.breakdown_pct.toFixed(1)}%</td>
                        <td>{m.blocked_pct.toFixed(1)}%</td>
                        <td>{m.starved_pct.toFixed(1)}%</td>
                        <td>{m.avg_cycle_sec}</td>
                        <td>
                          {m.completed_units} / {m.scrap_units}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="card-block">
              <div className="card-header">
                <h3>库存与拉动超市仿真明细</h3>
              </div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>缓冲节点</th>
                      <th>类型</th>
                      <th>平均 WIP</th>
                      <th>峰值 WIP</th>
                      <th>期末 WIP</th>
                      <th>等效等待</th>
                      <th>看板触发</th>
                    </tr>
                  </thead>
                  <tbody>
                    {res.buffer_metrics.map((b) => (
                      <tr key={b.node_id}>
                        <td>
                          <strong>{b.label}</strong>
                        </td>
                        <td>{b.node_type === 'supermarket' ? '拉动超市' : '库存缓冲'}</td>
                        <td>{b.avg_wip} 件</td>
                        <td>{b.max_wip} 件</td>
                        <td>{b.end_wip} 件</td>
                        <td>{b.avg_wait_days.toFixed(2)} 天</td>
                        <td>{b.node_type === 'supermarket' ? `${b.kanban_triggers} 次` : '-'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
