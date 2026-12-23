import { useEffect, useRef, useState } from 'react';
import * as echarts from 'echarts';
import type { BenchmarkCurvePoint } from '../types/vsm';

/** 当前实际表现点（静态估算口径或仿真实测口径） */
export interface FlowBenchmarkActualPoint {
  wip: number;
  thPerDay: number;
  /** 流动时间（天）；无有效样本时为 null，此时只画吞吐–在制品视图 */
  ctDays: number | null;
}

interface FlowBenchmarkChartProps {
  /** 基准曲线采样点；为空时不渲染图表 */
  curves: BenchmarkCurvePoint[];
  /** 当前静态估算点（静态口径时给出） */
  staticPoint?: FlowBenchmarkActualPoint | null;
  /** 当前仿真实测点（仿真口径时给出） */
  simPoint?: FlowBenchmarkActualPoint | null;
  /** 客户需求水平线（件/天） */
  demandPerDay?: number | null;
  /** 理想临界在制品 W₀（竖向标记线） */
  w0?: number | null;
  /** 本次有效工作时间（秒/天），用于流动时间与件/小时换算 */
  availSec: number;
  /** 吞吐显示单位 */
  unit: 'day' | 'hour';
}

type CurveMode = 'th' | 'ct';
type XScale = 'linear' | 'log';

/** 流动时间按量级选择显示单位：秒 → 分钟 → 小时 → 天（1 天 = 每日有效工作时间） */
export function pickTimeUnit(maxDays: number, availSec: number): { unitSec: number; name: string } {
  const maxSec = maxDays * availSec;
  if (maxSec < 60) return { unitSec: 1, name: '秒' };
  if (maxSec < 3600) return { unitSec: 60, name: '分钟' };
  if (maxSec < availSec) return { unitSec: 3600, name: '小时' };
  return { unitSec: availSec, name: '天' };
}

export function FlowBenchmarkChart({
  curves,
  staticPoint = null,
  simPoint = null,
  demandPerDay = null,
  w0 = null,
  availSec,
  unit,
}: FlowBenchmarkChartProps) {
  const chartRef = useRef<HTMLDivElement>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [mode, setMode] = useState<CurveMode>('th');
  const [xScale, setXScale] = useState<XScale>('linear');
  const hasCurves = curves.length > 0;
  // 当前在制品远高于 W₀ 时，线性横轴把拐点压在最左侧
  const maxCurveWip = hasCurves ? Math.max(...curves.map((p) => p.wip)) : 0;
  const kneeCompressed = w0 !== null && Number.isFinite(w0) && w0 > 0 && maxCurveWip / w0 >= 8;

  useEffect(() => {
    if (!chartRef.current) return;
    if (!instanceRef.current) {
      instanceRef.current = echarts.init(chartRef.current);
    }
    const chart = instanceRef.current;
    if (!hasCurves) {
      chart.clear();
      return;
    }

    const hoursPerDay = Math.max(1e-6, availSec / 3600);
    const rateDivisor = unit === 'day' ? 1 : hoursPerDay;
    const rateUnit = unit === 'day' ? '件/天' : '件/小时';

    const maxCtDays = Math.max(
      0,
      ...curves.map((p) => Math.max(p.ct_best_days, p.ct_pwc_days, p.ct_worst_days)),
      staticPoint?.ctDays ?? 0,
      simPoint?.ctDays ?? 0,
    );
    const time = pickTimeUnit(maxCtDays, availSec);
    const yUnit = mode === 'th' ? rateUnit : time.name;
    const yName = mode === 'th' ? `吞吐（${rateUnit}）` : `流动时间（${time.name}）`;

    const toPoint = (wip: number, thPerDay: number, ctDays: number): [number, number] => {
      const raw = mode === 'th' ? thPerDay / rateDivisor : (ctDays * availSec) / time.unitSec;
      return [Number(wip.toFixed(4)), Number(raw.toFixed(4))];
    };

    const series: echarts.SeriesOption[] = [
      {
        name: '理想基准（零波动）',
        type: 'line',
        showSymbol: false,
        itemStyle: { color: '#16a34a' },
        lineStyle: { width: 2 },
        data: curves.map((p) => toPoint(p.wip, p.th_best, p.ct_best_days)),
        ...(w0 !== null && Number.isFinite(w0) && w0 > 0
          ? {
              markLine: {
                symbol: ['none', 'none'] as [string, string],
                lineStyle: { color: '#64748b', type: 'dashed' as const, width: 1.5 },
                label: {
                  formatter: `W₀ = ${w0.toFixed(1)} 件`,
                  position: 'insideEndTop' as const,
                  color: '#475569',
                },
                data: [{ xAxis: Number(w0.toFixed(4)) }],
              },
            }
          : {}),
      },
      {
        name: '一般随机参考（PWC）',
        type: 'line',
        showSymbol: false,
        itemStyle: { color: '#2563eb' },
        lineStyle: { width: 2.5 },
        data: curves.map((p) => toPoint(p.wip, p.th_pwc, p.ct_pwc_days)),
        ...(mode === 'th' && demandPerDay !== null && Number.isFinite(demandPerDay) && demandPerDay > 0
          ? {
              markLine: {
                symbol: ['none', 'none'] as [string, string],
                lineStyle: { color: '#d97706', type: 'dashed' as const, width: 1.5 },
                label: {
                  formatter: `客户需求 ${(demandPerDay / rateDivisor).toFixed(2)} ${rateUnit}`,
                  position: 'insideEndTop' as const,
                  color: '#b45309',
                },
                data: [{ yAxis: Number((demandPerDay / rateDivisor).toFixed(4)) }],
              },
            }
          : {}),
      },
      {
        name: '最差基准（全部阻塞）',
        type: 'line',
        showSymbol: false,
        itemStyle: { color: '#dc2626' },
        lineStyle: { width: 2 },
        data: curves.map((p) => toPoint(p.wip, p.th_worst, p.ct_worst_days)),
      },
    ];

    if (staticPoint && (mode === 'th' || staticPoint.ctDays !== null)) {
      series.push({
        name: '当前实际（静态估算）',
        type: 'scatter',
        symbolSize: 12,
        itemStyle: { color: '#0ea5e9' },
        data: [toPoint(staticPoint.wip, staticPoint.thPerDay, staticPoint.ctDays ?? 0)],
      });
    }
    if (simPoint && (mode === 'th' || simPoint.ctDays !== null)) {
      series.push({
        name: '当前实际（仿真实测）',
        type: 'scatter',
        symbolSize: 12,
        itemStyle: { color: '#7c3aed' },
        data: [toPoint(simPoint.wip, simPoint.thPerDay, simPoint.ctDays ?? 0)],
      });
    }

    const option: echarts.EChartsOption = {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        formatter: (params: unknown) => {
          const list = (Array.isArray(params) ? params : [params]) as Array<{
            marker?: string;
            seriesName?: string;
            data?: [number, number] | number[];
          }>;
          const first = list[0];
          const wip = Array.isArray(first?.data) ? first?.data[0] : undefined;
          const lines = list.map((item) => {
            const value = Array.isArray(item.data) ? item.data[1] : undefined;
            const text = typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '—';
            return `${item.marker ?? ''}${item.seriesName ?? ''}：${text} ${yUnit}`;
          });
          const head = `在制品 ${typeof wip === 'number' ? wip.toFixed(1) : '—'} 件`;
          return [head, ...lines].join('<br/>');
        },
      },
      legend: { top: 4, left: 0, right: 0, type: 'scroll' },
      grid: { left: 60, right: 24, top: 56, bottom: 44 },
      xAxis: {
        type: xScale === 'log' ? 'log' : 'value',
        name: '在制品 WIP（件）',
        nameLocation: 'middle',
        nameGap: 26,
        min: xScale === 'log' ? 1 : 0,
      },
      yAxis: { type: 'value', name: yName, nameGap: 14, min: 0 },
      series,
    };
    chart.setOption(option, true);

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
  }, [curves, mode, xScale, staticPoint, simPoint, demandPerDay, w0, availSec, unit, hasCurves]);

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, []);

  if (!hasCurves) {
    return (
      <p className="muted-note" style={{ maxWidth: 'none' }}>
        当前条件不提供基准曲线（受限拓扑、旧口径历史结果，或缺少瓶颈有效产能 / 原始流程时间）。
      </p>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', marginBottom: 6 }}>
        <button
          type="button"
          className={`tab-btn ${mode === 'th' ? 'is-active' : ''}`}
          onClick={() => setMode('th')}
        >
          吞吐 – 在制品
        </button>
        <button
          type="button"
          className={`tab-btn ${mode === 'ct' ? 'is-active' : ''}`}
          onClick={() => setMode('ct')}
        >
          流动时间 – 在制品
        </button>
        <button
          type="button"
          className={`tab-btn ${xScale === 'linear' ? 'is-active' : ''}`}
          onClick={() => setXScale('linear')}
        >
          线性横轴
        </button>
        <button
          type="button"
          className={`tab-btn ${xScale === 'log' ? 'is-active' : ''}`}
          onClick={() => setXScale('log')}
        >
          对数横轴
        </button>
        <span className="muted-note" style={{ maxWidth: 'none', margin: 0 }}>
          三条曲线由瓶颈有效产能上限 r_b 与原始流程时间 T₀ 推导；虚线为 W₀ 与客户需求。
          {kneeCompressed && xScale === 'linear' && '当前在制品远高于 W₀，拐点被压缩在左侧；可切换对数横轴查看拐点附近。'}
          {xScale === 'log' && '对数横轴从 1 件起，低于 1 件的点不显示。'}
        </span>
      </div>
      <div ref={chartRef} className="chart-box" style={{ height: 320 }} />
    </div>
  );
}
