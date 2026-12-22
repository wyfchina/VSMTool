import { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import {
  Activity,
  AlertOctagon,
  GitCompare,
  Play,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Zap,
} from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type { DisruptionType, ResilienceRequest } from '../types/vsm';
import {
  BACKORDER_RESILIENCE_NOTE,
  BACKORDER_TOGGLE_HINT,
  backorderModeHint,
  backorderModeLabel,
  fmtBackorder,
  isLegacyBackorderMode,
} from '../utils/backorderBasis';
import { otdBasisHint, otdBasisLabel } from '../utils/otdBasis';
import { InputSnapshotBar } from './InputSnapshotBar';

const DISRUPTION_TYPE_LABELS: Record<DisruptionType, string> = {
  supplier_outage: '供应商断供',
  machine_breakdown: '关键设备停机',
  demand_surge: '客户需求激增',
  transport_delay: '物流运输延误',
};

export function ResiliencePanel() {
  const chartRef = useRef<HTMLDivElement>(null);
  const chartInst = useRef<echarts.ECharts | null>(null);
  const compareChartRef = useRef<HTMLDivElement>(null);
  const compareChartInst = useRef<echarts.ECharts | null>(null);
  const backlogChartRef = useRef<HTMLDivElement>(null);
  const backlogChartInst = useRef<echarts.ECharts | null>(null);

  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const activeAlternativeId = useVsmStore((s) => s.currentAlternative?.id);
  const nodes = useVsmStore((s) => s.nodes);
  const resilienceScenarios = useVsmStore((s) => s.resilienceScenarios);
  const currentResilience = useVsmStore((s) => s.currentResilience);
  const resilienceRunning = useVsmStore((s) => s.resilienceRunning);
  const resilienceCompare = useVsmStore((s) => s.resilienceCompare);
  const resilienceComparing = useVsmStore((s) => s.resilienceComparing);
  const loadResilience = useVsmStore((s) => s.loadResilience);
  const runResilience = useVsmStore((s) => s.runResilience);
  const compareResilienceStrategies = useVsmStore((s) => s.compareResilienceStrategies);
  const selectResilienceScenario = useVsmStore((s) => s.selectResilienceScenario);
  const deleteResilienceScenario = useVsmStore((s) => s.deleteResilienceScenario);
  const rerunResilienceScenario = useVsmStore((s) => s.rerunResilienceScenario);

  const currentProject = projects.find((p) => p.id === currentProjectId);

  const candidateNodes = useMemo(() => {
    const pick = (types: string[]) => nodes.filter((n) => types.includes(n.data ? (n.type ?? '') : ''));
    return {
      supplier: pick(['supplier']),
      process: pick(['process']),
      customer: pick(['customer']),
      transport: pick(['transport_node', 'supplier', 'inventory', 'supermarket']),
    };
  }, [nodes]);

  const [name, setName] = useState('关键工序停机 3 天演练');
  const [disruptionType, setDisruptionType] = useState<DisruptionType>('machine_breakdown');
  const [targetNodeId, setTargetNodeId] = useState('');
  const [startDay, setStartDay] = useState(5);
  const [durationDays, setDurationDays] = useState(3);
  const [severity, setSeverity] = useState(1.0);
  const [simDays, setSimDays] = useState(25);
  const [warmupDays, setWarmupDays] = useState(3);
  const [replications, setReplications] = useState(5);
  const [shiftCalendarId, setShiftCalendarId] = useState<string>('');
  const [enableBackorder, setEnableBackorder] = useState(true);

  useEffect(() => {
    if (activeAlternativeId) {
      void loadResilience(activeAlternativeId);
    }
  }, [activeAlternativeId, loadResilience]);

  const targetOptions = useMemo(() => {
    if (disruptionType === 'supplier_outage') return candidateNodes.supplier;
    if (disruptionType === 'machine_breakdown') return candidateNodes.process;
    if (disruptionType === 'demand_surge') return candidateNodes.customer;
    return candidateNodes.transport;
  }, [disruptionType, candidateNodes]);

  useEffect(() => {
    if (targetOptions.length > 0 && !targetOptions.some((n) => n.id === targetNodeId)) {
      setTargetNodeId(targetOptions[0].id);
    }
  }, [targetOptions, targetNodeId]);

  const handleApplyPreset = (preset: 'supplier' | 'machine' | 'demand') => {
    if (preset === 'supplier') {
      const target = candidateNodes.supplier[0];
      setDisruptionType('supplier_outage');
      setTargetNodeId(target?.id ?? '');
      setName('主供应商完全断供 4 天');
      setStartDay(5);
      setDurationDays(4);
      setSeverity(1.0);
    } else if (preset === 'machine') {
      const target = candidateNodes.process[Math.min(1, Math.max(0, candidateNodes.process.length - 1))];
      setDisruptionType('machine_breakdown');
      setTargetNodeId(target?.id ?? '');
      setName('核心设备故障停机 3 天');
      setStartDay(5);
      setDurationDays(3);
      setSeverity(1.0);
    } else {
      const target = candidateNodes.customer[0];
      setDisruptionType('demand_surge');
      setTargetNodeId(target?.id ?? '');
      setName('客户订单突发翻倍 (+50%) 5 天');
      setStartDay(5);
      setDurationDays(5);
      setSeverity(1.5);
    }
  };

  const handleRun = async () => {
    const resolvedTarget = targetNodeId || targetOptions[0]?.id || '';
    if (!resolvedTarget) return;
    const payload: ResilienceRequest = {
      name: name.trim() || DISRUPTION_TYPE_LABELS[disruptionType],
      disruption: {
        disruption_type: disruptionType,
        target_node_id: resolvedTarget,
        start_day: startDay,
        duration_days: durationDays,
        severity,
      },
      sim_days: simDays,
      warmup_days: warmupDays,
      replications,
      base_seed: 42,
      shift_calendar_id: shiftCalendarId || null,
      enable_backorder: enableBackorder,
    };
    await runResilience(payload);
  };

  const handleCompareStrategies = async () => {
    const resolvedTarget = targetNodeId || targetOptions[0]?.id || '';
    if (!resolvedTarget) return;
    await compareResilienceStrategies({
      disruption: {
        disruption_type: disruptionType,
        target_node_id: resolvedTarget,
        start_day: startDay,
        duration_days: durationDays,
        severity,
      },
      sim_days: simDays,
      warmup_days: warmupDays,
      replications: Math.min(3, replications),
      base_seed: 42,
      shift_calendar_id: shiftCalendarId || null,
      enable_backorder: enableBackorder,
    });
  };

  const activeRes = currentResilience?.result ?? null;
  const activeSpec = currentResilience?.disruption ?? null;

  useEffect(() => {
    if (!chartRef.current) return;
    if (!chartInst.current) {
      chartInst.current = echarts.init(chartRef.current);
    }
    const chart = chartInst.current;
    if (!activeRes || activeRes.recovery_series.length === 0) {
      chart.clear();
      return;
    }

    const days = activeRes.recovery_series.map((d) => `第${d.day}天`);
    const baseOut = activeRes.recovery_series.map((d) => d.baseline_output);
    const disOut = activeRes.recovery_series.map((d) => d.disrupted_output);
    const baseWip = activeRes.recovery_series.map((d) => d.baseline_wip);
    const disWip = activeRes.recovery_series.map((d) => d.disrupted_wip);

    const startIdx = activeSpec
      ? Math.max(0, activeSpec.start_day - 1)
      : Math.max(0, startDay - 1);
    const endIdx = activeSpec
      ? Math.min(days.length - 1, startIdx + activeSpec.duration_days - 1)
      : Math.min(days.length - 1, startIdx + durationDays - 1);

    chart.setOption({
      tooltip: { trigger: 'axis' },
      legend: {
        data: ['基线日产出', '扰动日产出', '基线在制品 (WIP)', '扰动在制品 (WIP)'],
        top: 4,
      },
      grid: { left: 52, right: 56, top: 44, bottom: 32 },
      xAxis: {
        type: 'category',
        data: days,
      },
      yAxis: [
        { type: 'value', name: '日产出 (件/天)' },
        { type: 'value', name: '在制品 WIP (件)', splitLine: { show: false } },
      ],
      series: [
        {
          name: '基线日产出',
          type: 'line',
          data: baseOut,
          smooth: 0.15,
          lineStyle: { type: 'dashed', width: 2, color: '#64748b' },
          itemStyle: { color: '#64748b' },
        },
        {
          name: '扰动日产出',
          type: 'line',
          data: disOut,
          smooth: 0.15,
          lineStyle: { width: 2.5, color: '#dc2626' },
          itemStyle: { color: '#dc2626' },
          areaStyle: { color: 'rgba(220, 38, 38, 0.08)' },
          markArea:
            days.length > 0 && startIdx <= endIdx
              ? {
                  itemStyle: { color: 'rgba(239, 68, 68, 0.12)' },
                  label: { show: true, position: 'insideTop', formatter: '扰动冲击窗口', color: '#991b1b' },
                  data: [[{ xAxis: days[startIdx] }, { xAxis: days[endIdx] }]],
                }
              : undefined,
        },
        {
          name: '基线在制品 (WIP)',
          type: 'line',
          yAxisIndex: 1,
          data: baseWip,
          lineStyle: { type: 'dotted', width: 1.5, color: '#3b82f6' },
          itemStyle: { color: '#3b82f6' },
          symbol: 'none',
        },
        {
          name: '扰动在制品 (WIP)',
          type: 'line',
          yAxisIndex: 1,
          data: disWip,
          lineStyle: { width: 2, color: '#f59e0b' },
          itemStyle: { color: '#f59e0b' },
          symbol: 'none',
        },
      ],
    });

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
    };
  }, [activeRes, activeSpec, startDay, durationDays]);

  // 欠交恢复轨迹：基线 vs 扰动的每日末欠交（仅欠交模型结果有数据）
  useEffect(() => {
    if (!backlogChartRef.current) return;
    if (backlogChartInst.current && backlogChartInst.current.getDom() !== backlogChartRef.current) {
      backlogChartInst.current.dispose();
      backlogChartInst.current = null;
    }
    if (!backlogChartInst.current) {
      backlogChartInst.current = echarts.init(backlogChartRef.current);
    }
    const chart = backlogChartInst.current;
    const series = activeRes?.recovery_series ?? [];
    const hasBackorder = series.some(
      (d) =>
        typeof d.disrupted_backorder_units === 'number' ||
        typeof d.baseline_backorder_units === 'number',
    );
    if (!activeRes || series.length === 0 || !hasBackorder) {
      chart.clear();
      return;
    }

    const days = series.map((d) => `第${d.day}天`);
    chart.setOption(
      {
        tooltip: { trigger: 'axis' },
        legend: { top: 4, data: ['基线每日末欠交', '扰动每日末欠交'] },
        grid: { left: 56, right: 24, top: 44, bottom: 32 },
        xAxis: { type: 'category', data: days },
        yAxis: { type: 'value', name: '件' },
        series: [
          {
            name: '基线每日末欠交',
            type: 'line',
            data: series.map((d) => d.baseline_backorder_units ?? 0),
            smooth: 0.15,
            lineStyle: { type: 'dashed', width: 2, color: '#64748b' },
            itemStyle: { color: '#64748b' },
            symbol: 'none',
          },
          {
            name: '扰动每日末欠交',
            type: 'line',
            data: series.map((d) => d.disrupted_backorder_units ?? 0),
            smooth: 0.15,
            lineStyle: { width: 2.5, color: '#dc2626' },
            itemStyle: { color: '#dc2626' },
            areaStyle: { color: 'rgba(220, 38, 38, 0.08)' },
            symbol: 'none',
          },
        ],
      },
      true,
    );

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [activeRes]);

  useEffect(() => {
    if (!compareChartRef.current) return;
    if (!compareChartInst.current) {
      compareChartInst.current = echarts.init(compareChartRef.current);
    }
    const chart = compareChartInst.current;
    if (!resilienceCompare || resilienceCompare.items.length === 0) {
      chart.clear();
      return;
    }

    const firstSeries = resilienceCompare.items[0]?.result.recovery_series ?? [];
    const days = firstSeries.map((d) => `第${d.day}天`);
    const baseOut = firstSeries.map((d) => d.baseline_output);
    const stratColors = ['#dc2626', '#16a34a', '#2563eb', '#d97706', '#7c3aed'];

    const series: echarts.SeriesOption[] = [
      {
        name: '正常基线产出',
        type: 'line',
        data: baseOut,
        lineStyle: { type: 'dashed', width: 2, color: '#64748b' },
        itemStyle: { color: '#64748b' },
        symbol: 'none',
      },
      ...resilienceCompare.items.map((item, idx) => ({
        name: item.strategy_label,
        type: 'line' as const,
        data: item.result.recovery_series.map((d) => d.disrupted_output),
        smooth: 0.15,
        lineStyle: { width: item.strategy_kind === 'none' ? 2 : 2.5, color: stratColors[idx % stratColors.length] },
        itemStyle: { color: stratColors[idx % stratColors.length] },
      })),
    ];

    chart.setOption(
      {
        tooltip: { trigger: 'axis' },
        legend: { top: 4 },
        grid: { left: 52, right: 24, top: 42, bottom: 28 },
        xAxis: { type: 'category', data: days },
        yAxis: { type: 'value', name: '日产出 (件/天)' },
        series,
      },
      true,
    );

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [resilienceCompare]);

  useEffect(() => {
    return () => {
      chartInst.current?.dispose();
      chartInst.current = null;
      compareChartInst.current?.dispose();
      compareChartInst.current = null;
      backlogChartInst.current?.dispose();
      backlogChartInst.current = null;
    };
  }, []);

  const riskBadgeClass =
    activeRes?.risk_level === '低风险'
      ? 'is-low'
      : activeRes?.risk_level === '中风险'
        ? 'is-med'
        : 'is-high';

  return (
    <div className="resilience-panel">
      {/* 左侧：预设场景与扰动参数配置 */}
      <aside className="resilience-sidebar">
        <div className="resilience-section">
          <h3>
            <Zap size={14} /> 快速压力测试预设
          </h3>
          <div className="preset-btn-group">
            <button
              type="button"
              className="btn-secondary"
              onClick={() => handleApplyPreset('supplier')}
            >
              供应商断供 (4天)
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => handleApplyPreset('machine')}
            >
              关键设备故障 (3天)
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => handleApplyPreset('demand')}
            >
              需求暴涨 +50% (5天)
            </button>
          </div>
        </div>

        <div className="resilience-section">
          <h3>
            <AlertOctagon size={14} /> 扰动情景配置
          </h3>
          <div className="form-grid">
            <label>
              <span>情景名称</span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>

            <label>
              <span>扰动类型</span>
              <select
                value={disruptionType}
                onChange={(e) => setDisruptionType(e.target.value as DisruptionType)}
              >
                <option value="machine_breakdown">关键设备停机</option>
                <option value="supplier_outage">供应商断供</option>
                <option value="demand_surge">客户需求激增</option>
                <option value="transport_delay">物流运输延误</option>
              </select>
            </label>

            <label>
              <span>冲击目标节点</span>
              <select
                value={targetNodeId}
                onChange={(e) => setTargetNodeId(e.target.value)}
              >
                {targetOptions.length === 0 ? (
                  <option value="">无匹配节点</option>
                ) : (
                  targetOptions.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.data.label} ({n.type})
                    </option>
                  ))
                )}
              </select>
            </label>

            <div className="form-row-2">
              <label>
                <span>触发起始天 (第N天)</span>
                <input
                  type="number"
                  min={1}
                  max={simDays}
                  value={startDay}
                  onChange={(e) => setStartDay(Math.max(1, Number(e.target.value) || 1))}
                />
              </label>
              <label>
                <span>持续天数</span>
                <input
                  type="number"
                  min={1}
                  max={60}
                  value={durationDays}
                  onChange={(e) => setDurationDays(Math.max(1, Number(e.target.value) || 1))}
                />
              </label>
            </div>

            <label>
              <span>
                冲击强度系数 (
                {disruptionType === 'demand_surge'
                  ? `${severity.toFixed(2)}x 需求倍率`
                  : disruptionType === 'transport_delay'
                    ? `${severity.toFixed(2)}x 延误倍率`
                    : `${Math.round(Math.min(1, severity) * 100)}% 降载/停产`}
                )
              </span>
              <input
                type="number"
                step={0.1}
                min={0.1}
                max={5}
                value={severity}
                onChange={(e) => setSeverity(Math.max(0.1, Number(e.target.value) || 1))}
              />
            </label>

            <div className="form-row-2">
              <label>
                <span>观察总天数</span>
                <input
                  type="number"
                  min={5}
                  max={90}
                  value={simDays}
                  onChange={(e) => setSimDays(Math.max(5, Number(e.target.value) || 20))}
                />
              </label>
              <label>
                <span>随机重复次数</span>
                <input
                  type="number"
                  min={1}
                  max={30}
                  value={replications}
                  onChange={(e) => setReplications(Math.max(1, Number(e.target.value) || 3))}
                />
              </label>
            </div>

            <div className="form-row-2">
              <label>
                <span>预热天数</span>
                <input
                  type="number"
                  min={0}
                  max={15}
                  value={warmupDays}
                  onChange={(e) => setWarmupDays(Math.max(0, Number(e.target.value) || 0))}
                />
              </label>
              <label>
                <span>班次日历</span>
                <select
                  value={shiftCalendarId}
                  onChange={(e) => setShiftCalendarId(e.target.value)}
                >
                  <option value="">默认单班制</option>
                  {(currentProject?.shift_calendars ?? []).map((cal) => (
                    <option key={cal.id} value={cal.id}>
                      {cal.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div
              style={{ display: 'flex', alignItems: 'center', gap: 6 }}
              title={BACKORDER_TOGGLE_HINT}
            >
              <input
                type="checkbox"
                id="res-enable-backorder"
                checked={enableBackorder}
                onChange={(e) => setEnableBackorder(e.target.checked)}
              />
              <label htmlFor="res-enable-backorder" style={{ fontSize: 12 }}>
                欠交补交（缺货入队，到货优先补交）
              </label>
            </div>
          </div>

          <button
            type="button"
            className="btn-primary resilience-run-btn"
            onClick={() => void handleRun()}
            disabled={resilienceRunning || targetOptions.length === 0}
          >
            <Play size={14} />{' '}
            {resilienceRunning ? '同种子对比仿真计算中...' : '运行韧性压力测试'}
          </button>

          <button
            type="button"
            className="btn-secondary resilience-run-btn"
            onClick={() => void handleCompareStrategies()}
            disabled={resilienceComparing || targetOptions.length === 0}
          >
            <GitCompare size={14} />{' '}
            {resilienceComparing ? '对比 4 种应对策略中...' : '一键对比应对策略'}
          </button>
        </div>

        {/* 历史情景列表 */}
        <div className="resilience-section">
          <h3>已保存情景 ({resilienceScenarios.length})</h3>
          {resilienceScenarios.length === 0 ? (
            <div className="resilience-empty-hint">尚无扰动情景记录</div>
          ) : (
            <div className="resilience-history-list">
              {resilienceScenarios.map((sc) => {
                const isActive = currentResilience?.id === sc.id;
                return (
                  <div
                    key={sc.id}
                    className={`resilience-history-item ${isActive ? 'is-active' : ''}`}
                    onClick={() => selectResilienceScenario(sc.id)}
                  >
                    <div className="rh-top">
                      <strong>{sc.name}</strong>
                      <button
                        type="button"
                        className="icon-btn-sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          void deleteResilienceScenario(sc.id);
                        }}
                        title="删除情景"
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                    <div className="rh-meta">
                      <span>{sc.result.target_node_label}</span>
                      <span>韧性 {sc.result.resilience_score.toFixed(0)}分</span>
                      <span>损失 {sc.result.total_lost_units.toFixed(0)}件</span>
                      {sc.snapshot?.graph_changed && (
                        <span
                          className="vsm-badge badge-warn"
                          title="当前画布图谱已与该情景生成时的输入不同，此结果基于旧输入"
                        >
                          基于旧输入
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </aside>

      {/* 右侧：韧性指标看板与恢复曲线 */}
      <main className="resilience-main">
        {!activeRes && !resilienceCompare ? (
          <div className="panel-empty">
            <ShieldAlert size={36} strokeWidth={1.4} />
            <p>请在左侧选择预设情景或配置扰动参数，运行同种子基线 vs 扰动对比仿真，或点击「一键对比应对策略」。</p>
            <p className="muted-note">
              将自动测算当前库存缓冲区可支撑的生存时间 (TTS)、扰动后的恢复时间 (TTR)、订单缺口与不同缓冲/备援/加班策略的挽回收益。
            </p>
          </div>
        ) : (
          <>
            {activeRes && (
              <>
                <div className="resilience-header-bar">
                  <div>
                    <h2>{currentResilience?.name}</h2>
                    <span className="resilience-subtitle">
                      冲击对象：{activeRes.target_node_label} · 触发第 {activeSpec?.start_day} 天起持续{' '}
                      {activeSpec?.duration_days} 天
                      {(activeRes.disruption_clipped_days ?? 0) > 0 &&
                        ` · 扰动窗口超出仿真期末，已截断 ${activeRes.disruption_clipped_days} 天`}
                    </span>
                    {backorderModeLabel(activeRes.backorder_mode) && (
                      <span
                        className={`vsm-badge ${
                          isLegacyBackorderMode(activeRes.backorder_mode) ? 'badge-warn' : 'badge-muted'
                        }`}
                        title={backorderModeHint(activeRes.backorder_mode)}
                        style={{ marginLeft: 8 }}
                      >
                        {backorderModeLabel(activeRes.backorder_mode)}
                      </span>
                    )}
                  </div>
                  <span className={`risk-badge ${riskBadgeClass}`}>
                    {activeRes.risk_level === '低风险' ? (
                      <ShieldCheck size={14} />
                    ) : (
                      <ShieldAlert size={14} />
                    )}
                    {activeRes.risk_level} (评分 {activeRes.resilience_score.toFixed(1)} / 100)
                  </span>
                </div>

                {currentResilience && (
                  <InputSnapshotBar
                    snapshot={currentResilience.snapshot}
                    onRerun={() => rerunResilienceScenario(currentResilience.id)}
                  />
                )}

                <div className="resilience-kpi-grid">
                  <div className="res-kpi-card">
                    <span>生存时间 (TTS)</span>
                    <strong>{activeRes.time_to_survive_days} 天</strong>
                    <small>依靠在制品缓冲维持正常交付的天数</small>
                  </div>
                  <div className="res-kpi-card">
                    <span>恢复时间 (TTR)</span>
                    <strong>{activeRes.time_to_recover_days} 天</strong>
                    <small>产出重新稳定回基线 94% 水平所需天数</small>
                  </div>
                  <div className="res-kpi-card">
                    <span>累计损失产量</span>
                    <strong className="is-warn">{activeRes.total_lost_units.toFixed(0)} 件</strong>
                    <small>
                      日均产出 {activeRes.baseline_daily_throughput.toFixed(0)} →{' '}
                      {activeRes.disrupted_daily_throughput.toFixed(0)} 件/天
                    </small>
                  </div>
                  <div className="res-kpi-card">
                    <span>按期满足率变化（受扰）</span>
                    <strong className={activeRes.service_level_drop_pct > 15 ? 'is-bad' : ''}>
                      {activeRes.disrupted_service_level_pct.toFixed(1)}%
                    </strong>
                    <small>
                      基线 {activeRes.baseline_service_level_pct.toFixed(1)}% (降幅{' '}
                      {activeRes.service_level_drop_pct.toFixed(1)}%)
                    </small>
                  </div>
                  <div className="res-kpi-card">
                    <span>最终交付率（受扰）</span>
                    <strong
                      className={(activeRes.disrupted_final_delivery_rate_pct ?? 100) < 95 ? 'is-bad' : ''}
                    >
                      {fmtBackorder(activeRes.disrupted_final_delivery_rate_pct, 1, '%')}
                    </strong>
                    <small>
                      基线 {fmtBackorder(activeRes.baseline_final_delivery_rate_pct, 1, '%')} · 按期＋补交
                    </small>
                  </div>
                  <div className="res-kpi-card">
                    <span>欠交峰值 / 期末（受扰，件）</span>
                    <strong className={(activeRes.disrupted_backorder_peak_units ?? 0) > 0 ? 'is-warn' : ''}>
                      {fmtBackorder(activeRes.disrupted_backorder_peak_units)} /{' '}
                      {fmtBackorder(activeRes.disrupted_backorder_end_units)}
                    </strong>
                    <small>
                      清零天数：
                      {typeof activeRes.backorder_clear_day === 'number'
                        ? `${activeRes.backorder_clear_day.toFixed(1)} 天`
                        : isLegacyBackorderMode(activeRes.backorder_mode)
                          ? '—'
                          : '未清零'}
                    </small>
                  </div>
                </div>

                {activeRes.score_breakdown && activeRes.score_breakdown.length > 0 && (
                  <div className="resilience-breakdown-card">
                    <div className="resilience-chart-title">
                      韧性评分构成（总分 {activeRes.resilience_score.toFixed(1)} 分 = 各因子加权求和）
                    </div>
                    <table className="data-table resilience-breakdown-table">
                      <thead>
                        <tr>
                          <th>评估维度</th>
                          <th>权重</th>
                          <th>观测指标</th>
                          <th>子项得分</th>
                          <th>加权贡献</th>
                          <th>计算口径</th>
                        </tr>
                      </thead>
                      <tbody>
                        {activeRes.score_breakdown.map((f) => (
                          <tr key={f.name}>
                            <td>
                              <strong>{f.name}</strong>
                            </td>
                            <td>{f.weight_pct.toFixed(0)}%</td>
                            <td>{f.raw_metric}</td>
                            <td>{f.sub_score.toFixed(1)}</td>
                            <td>
                              <strong>+{f.weighted_score.toFixed(1)}</strong>
                            </td>
                            <td className="muted-note">{f.formula_note}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="resilience-chart-card">
                  <div className="resilience-chart-title">
                    <Activity size={15} /> 基线 vs 扰动日产出与在制品 (WIP) 恢复轨迹
                  </div>
                  <div ref={chartRef} className="resilience-echarts-box" />
                </div>

                <div className="resilience-chart-card">
                  <div className="resilience-chart-title">
                    <Activity size={15} /> 基线 vs 扰动每日末欠交恢复轨迹
                  </div>
                  <div ref={backlogChartRef} className="resilience-echarts-box" />
                  <p className="muted-note" style={{ maxWidth: 'none', marginTop: 8 }}>
                    {BACKORDER_RESILIENCE_NOTE}
                  </p>
                </div>
              </>
            )}

            {resilienceCompare && resilienceCompare.items.length > 0 && (() => {
              const bestScore = resilienceCompare.items.reduce(
                (acc, cur) => (cur.result.resilience_score > acc.result.resilience_score ? cur : acc),
                resilienceCompare.items[0],
              );
              const bestSaved = resilienceCompare.items.reduce(
                (acc, cur) => (cur.saved_units_vs_none > acc.saved_units_vs_none ? cur : acc),
                resilienceCompare.items[0],
              );
              return (
                <div className="resilience-compare-section">
                  <div className="resilience-chart-card">
                    <div className="resilience-chart-title">
                      <GitCompare size={15} /> 应对策略对比评估（安全库存 vs 双源备援 vs 临时加班）
                    </div>
                    <p className="resilience-compare-summary">
                      同一随机种子下，综合韧性评分最高为 <strong>{bestScore.strategy_label}</strong>（{bestScore.result.resilience_score.toFixed(1)} 分），
                      挽回产量最多为 <strong>{bestSaved.strategy_label}</strong>（较无对策多保供 {bestSaved.saved_units_vs_none.toFixed(0)} 件）。
                    </p>
                    <p className="resilience-compare-summary">
                      冲击对象：<strong>{resilienceCompare.items[0].result.target_node_label}</strong>
                      {(resilienceCompare.items[0].result.disruption_clipped_days ?? 0) > 0 &&
                        ` · 扰动窗口超出仿真期末，已截断 ${resilienceCompare.items[0].result.disruption_clipped_days} 天`}
                    </p>
                    <div className="table-scroll">
                      <table className="data-table resilience-compare-table">
                        <thead>
                          <tr>
                            <th>应对策略</th>
                            <th>TTS (天)</th>
                            <th>TTR (天)</th>
                            <th>损失产量 (件)</th>
                            <th>挽回产量 (件)</th>
                            <th title={otdBasisHint(resilienceCompare.items[0].result.on_time_delivery_basis)}>
                              准交率 OTD（受扰）
                            </th>
                            <th>最终交付率（受扰）</th>
                            <th>欠交峰值 / 期末（受扰，件）</th>
                            <th>欠交清零天数</th>
                            <th>韧性评分</th>
                            <th>评分提升</th>
                            <th>风险等级</th>
                          </tr>
                        </thead>
                        <tbody>
                          {resilienceCompare.items.map((item) => {
                            const isBest = item.strategy_kind === bestScore.strategy_kind;
                            return (
                              <tr
                                key={`${item.strategy_kind}-${item.strategy_label}`}
                                className={isBest ? 'resilience-best-row' : ''}
                              >
                                <td>
                                  <strong>{item.strategy_label}</strong>
                                </td>
                                <td>{item.result.time_to_survive_days}</td>
                                <td>{item.result.time_to_recover_days}</td>
                                <td>{item.result.total_lost_units.toFixed(0)}</td>
                                <td className={item.saved_units_vs_none > 0 ? 'text-ok' : ''}>
                                  {item.saved_units_vs_none >= 0 ? '+' : ''}
                                  {item.saved_units_vs_none.toFixed(0)}
                                </td>
                                <td title={otdBasisHint(item.result.on_time_delivery_basis)}>
                                  {typeof item.result.disrupted_on_time_delivery_pct === 'number'
                                    ? `${item.result.disrupted_on_time_delivery_pct.toFixed(1)}%`
                                    : '—'}
                                </td>
                                <td
                                  className={
                                    (item.result.disrupted_final_delivery_rate_pct ?? 100) < 95
                                      ? 'text-danger'
                                      : ''
                                  }
                                >
                                  {fmtBackorder(item.result.disrupted_final_delivery_rate_pct, 1, '%')}
                                </td>
                                <td
                                  className={
                                    (item.result.disrupted_backorder_end_units ?? 0) > 0 ? 'text-danger' : ''
                                  }
                                >
                                  {fmtBackorder(item.result.disrupted_backorder_peak_units)} /{' '}
                                  {fmtBackorder(item.result.disrupted_backorder_end_units)}
                                </td>
                                <td>
                                  {typeof item.result.backorder_clear_day === 'number'
                                    ? `${item.result.backorder_clear_day.toFixed(1)} 天`
                                    : isLegacyBackorderMode(item.result.backorder_mode)
                                      ? '—'
                                      : '未清零'}
                                </td>
                                <td>
                                  <strong>{item.result.resilience_score.toFixed(1)}</strong>
                                </td>
                                <td className={item.score_gain_vs_none > 0 ? 'text-ok' : ''}>
                                  {item.score_gain_vs_none >= 0 ? '+' : ''}
                                  {item.score_gain_vs_none.toFixed(1)}
                                </td>
                                <td>{item.result.risk_level}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    <p className="muted-note" style={{ marginTop: 8, maxWidth: 'none' }}>
                      口径：准交率 OTD＝
                      {otdBasisLabel(resilienceCompare.items[0].result.on_time_delivery_basis) ?? '未标注'}
                      （缺货需求计入分母）；最终交付率＝（按期＋补交）/ 全部需求；欠交＝
                      {backorderModeLabel(resilienceCompare.items[0].result.backorder_mode) ??
                        '旧口径（无欠交模型）'}
                      ，峰值取各次复制均值，清零天数＝扰动开始后每日末欠交首次回到 0 所经过的天数。
                    </p>
                    <div ref={compareChartRef} className="resilience-echarts-box" />
                  </div>
                </div>
              );
            })()}
          </>
        )}
      </main>
    </div>
  );
}
