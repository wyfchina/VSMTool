import { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { ProcessVariability, UtilSensitivityPoint } from '../types/vsm';

interface VariabilityQueueChartProps {
  /** 逐边界工序的波动与排队估算（为空时不渲染） */
  rows: ProcessVariability[];
  /** 主放大工序的「利用率–排队时长」敏感度曲线 */
  sensitivity: UtilSensitivityPoint[];
}

export const CV0_SOURCE_LABEL: Record<string, string> = {
  stopwatch_samples: '现场秒表样本',
  node_config: '节点手工指定',
  global_default: '仿真配置 / 默认值',
};

export const CV_A_SOURCE_LABEL: Record<string, string> = {
  simulation: '仿真实测',
  static_linking: '上游 CV_d 传递',
  static_first_process: '首工序默认',
};

/** 文本用耗时格式：秒 → 分钟 → 小时 */
export function fmtSec(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec)) return '—';
  if (sec < 60) return `${sec.toFixed(1)} 秒`;
  if (sec < 3600) return `${(sec / 60).toFixed(1)} 分钟`;
  return `${(sec / 3600).toFixed(2)} 小时`;
}

/** 坐标轴用耗时单位 */
function pickTimeUnit(maxSec: number): { unitSec: number; name: string } {
  if (maxSec < 60) return { unitSec: 1, name: '秒' };
  if (maxSec < 3600) return { unitSec: 60, name: '分钟' };
  return { unitSec: 3600, name: '小时' };
}

function varianceText(row: ProcessVariability): string {
  const b = row.cv_e_breakdown ?? {};
  const part = (v: number | undefined) => (typeof v === 'number' ? v.toFixed(4) : '0');
  return `纯加工 ${part(b.cv0_sq)} · 故障 ${part(b.breakdown_sq)} · 换型 ${part(b.changeover_sq)}`;
}

function measuredText(row: ProcessVariability): string {
  if (row.sim_cv_a === null && row.sim_cv_e === null && row.sim_cv_d === null) {
    return '仿真实测 CV：无（静态口径或样本不足 5 条）';
  }
  const f = (v: number | null | undefined) => (v === null || v === undefined ? '—' : v.toFixed(3));
  const batch =
    row.sim_batch_size_mean != null && row.sim_batch_size_mean > 1
      ? ` · 按批到货均批 ${row.sim_batch_size_mean.toFixed(1)} 件，按批次 CV_a ${f(row.sim_cv_a_batch)}`
      : '';
  return `仿真实测 CV：CV_a ${f(row.sim_cv_a)} · CV_e ${f(row.sim_cv_e)} · CV_d ${f(row.sim_cv_d)}${batch}`;
}

export function VariabilityQueueChart({ rows, sensitivity }: VariabilityQueueChartProps) {
  const queueRef = useRef<HTMLDivElement>(null);
  const queueChartRef = useRef<echarts.ECharts | null>(null);
  const sensRef = useRef<HTMLDivElement>(null);
  const sensChartRef = useRef<echarts.ECharts | null>(null);

  const hasRows = rows.length > 0;
  const points = [...sensitivity].sort((a, b) => a.utilization_pct - b.utilization_pct);
  const hasCurve = points.length > 0;

  // 图 1：工序排队耗时（堆叠柱）+ 波动（CV_a / CV_e 折线，右轴）
  useEffect(() => {
    if (!queueRef.current) return;
    if (!queueChartRef.current) {
      queueChartRef.current = echarts.init(queueRef.current);
    }
    const chart = queueChartRef.current;
    if (!hasRows) {
      chart.clear();
      return;
    }

    const time = pickTimeUnit(
      Math.max(0, ...rows.map((r) => r.te_sec + (r.estimated_queue_sec ?? 0))),
    );
    const hasMeasured = rows.some((r) => r.sim_cv_e !== null);
    const labels = rows.map((r) => r.label);

    const teData = rows.map((r) => ({
      value: Number((r.te_sec / time.unitSec).toFixed(4)),
      ...(r.queue_unstable
        ? {
            label: {
              show: true,
              position: 'top' as const,
              formatter: '排队发散',
              color: '#dc2626',
              fontSize: 10,
            },
          }
        : {}),
    }));
    const queueData: Array<number | null> = rows.map((r) =>
      r.estimated_queue_sec === null ? null : Number((r.estimated_queue_sec / time.unitSec).toFixed(4)),
    );

    const series: echarts.SeriesOption[] = [
      {
        name: '有效加工时间 t_e',
        type: 'bar',
        stack: 'time',
        barMaxWidth: 52,
        itemStyle: { color: '#2563eb' },
        data: teData,
      },
      {
        name: '估算排队时间 CT_q',
        type: 'bar',
        stack: 'time',
        barMaxWidth: 52,
        itemStyle: { color: '#f59e0b' },
        data: queueData,
      },
      {
        name: 'CV_a（到达）',
        type: 'line',
        yAxisIndex: 1,
        symbol: 'circle',
        symbolSize: 6,
        itemStyle: { color: '#0d9488' },
        data: rows.map((r) => Number(r.cv_a.toFixed(4))),
      },
      {
        name: 'CV_e（有效加工）',
        type: 'line',
        yAxisIndex: 1,
        symbol: 'circle',
        symbolSize: 6,
        itemStyle: { color: '#7c3aed' },
        data: rows.map((r) => Number(r.cv_e.toFixed(4))),
      },
    ];
    if (hasMeasured) {
      series.push({
        name: 'CV_e（仿真实测）',
        type: 'line',
        yAxisIndex: 1,
        symbol: 'diamond',
        symbolSize: 7,
        lineStyle: { type: 'dashed' },
        itemStyle: { color: '#dc2626' },
        data: rows.map((r) => (r.sim_cv_e === null ? null : Number(r.sim_cv_e.toFixed(4)))),
      });
    }

    const option: echarts.EChartsOption = {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: unknown) => {
          const list = (Array.isArray(params) ? params : [params]) as Array<{ dataIndex?: number }>;
          const row = rows[list[0]?.dataIndex ?? -1];
          if (!row) return '';
          const queueLine = row.queue_unstable
            ? '估算排队：利用率 ≥ 99%，稳态公式不适用'
            : `估算排队 CT_q ${fmtSec(row.estimated_queue_sec)}（占工序流动时间 ${row.queue_share_pct.toFixed(1)}%）`;
          return [
            `${row.label}（${row.machines} 台 · 利用率 ${row.utilization_pct.toFixed(1)}%）`,
            `有效加工 t_e ${fmtSec(row.te_sec)} · 原始节拍 t₀ ${fmtSec(row.t0_sec)}`,
            queueLine,
            `CV₀ ${row.cv0.toFixed(3)}（${CV0_SOURCE_LABEL[row.cv0_source] ?? row.cv0_source}${
              row.cv0_sample_count ? `，${row.cv0_sample_count} 个样本` : ''
            }）`,
            `CV_e ${row.cv_e.toFixed(3)}（方差构成：${varianceText(row)}）`,
            `CV_a ${row.cv_a.toFixed(3)}（${CV_A_SOURCE_LABEL[row.cv_a_source] ?? row.cv_a_source}）`,
            measuredText(row),
          ].join('<br/>');
        },
      },
      legend: { top: 4, left: 0, right: 0, type: 'scroll' },
      grid: { left: 60, right: 56, top: 56, bottom: 68 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: {
          interval: 0,
          fontSize: 11,
          rotate: labels.length >= 4 ? 22 : 0,
          width: 92,
          overflow: 'truncate',
        },
      },
      yAxis: [
        { type: 'value', name: `耗时（${time.name}）`, nameGap: 14, min: 0 },
        { type: 'value', name: '变异系数 CV', nameGap: 14, min: 0 },
      ],
      series,
    };
    chart.setOption(option, true);

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined' && queueRef.current) {
      observer = new ResizeObserver(() => chart.resize());
      observer.observe(queueRef.current);
    }
    return () => {
      window.removeEventListener('resize', handleResize);
      observer?.disconnect();
    };
  }, [rows, hasRows]);

  // 图 2：主放大工序的「利用率 – 排队时长」非线性曲线
  useEffect(() => {
    if (!sensRef.current) return;
    if (!sensChartRef.current) {
      sensChartRef.current = echarts.init(sensRef.current);
    }
    const chart = sensChartRef.current;
    if (!hasCurve) {
      chart.clear();
      return;
    }

    const time = pickTimeUnit(Math.max(0, ...points.map((p) => p.estimated_queue_sec)));
    const targetId = points[0]?.node_id ?? null;
    const target = rows.find((r) => r.node_id === targetId) ?? null;
    const title = target?.label ?? points[0]?.label ?? '目标工序';

    const option: echarts.EChartsOption = {
      tooltip: {
        trigger: 'axis',
        valueFormatter: (v: unknown) => `${Number(v).toFixed(2)} ${time.name}`,
      },
      legend: { top: 4, left: 0, right: 0, type: 'scroll' },
      grid: { left: 60, right: 24, top: 56, bottom: 44 },
      xAxis: {
        type: 'value',
        name: '利用率 (%)',
        nameLocation: 'middle',
        nameGap: 26,
        min: 0,
        max: 100,
      },
      yAxis: { type: 'value', name: `排队时长（${time.name}）`, nameGap: 14, min: 0 },
      series: [
        {
          name: `${title} 排队时长`,
          type: 'line',
          smooth: true,
          symbol: 'circle',
          symbolSize: 6,
          itemStyle: { color: '#f59e0b' },
          lineStyle: { width: 2.5 },
          data: points.map((p) => [
            p.utilization_pct,
            Number((p.estimated_queue_sec / time.unitSec).toFixed(4)),
          ]),
          ...(target
            ? {
                markLine: {
                  symbol: ['none', 'none'] as [string, string],
                  lineStyle: { color: '#dc2626', type: 'dashed' as const, width: 1.5 },
                  label: {
                    formatter: `当前 ${target.utilization_pct.toFixed(1)}%`,
                    position: 'insideEndTop' as const,
                    color: '#b91c1c',
                  },
                  data: [{ xAxis: Number(target.utilization_pct.toFixed(2)) }],
                },
              }
            : {}),
        },
      ],
    };
    chart.setOption(option, true);

    const handleResize = () => chart.resize();
    window.addEventListener('resize', handleResize);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined' && sensRef.current) {
      observer = new ResizeObserver(() => chart.resize());
      observer.observe(sensRef.current);
    }
    return () => {
      window.removeEventListener('resize', handleResize);
      observer?.disconnect();
    };
  }, [points, rows, hasCurve]);

  useEffect(() => {
    return () => {
      queueChartRef.current?.dispose();
      queueChartRef.current = null;
      sensChartRef.current?.dispose();
      sensChartRef.current = null;
    };
  }, []);

  if (!hasRows) {
    return (
      <p className="muted-note" style={{ maxWidth: 'none' }}>
        当前边界内没有可估算波动的工序（需要工序节点与有效的瓶颈产能 / 原始流程时间）。
      </p>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div>
        <div className="muted-note" style={{ maxWidth: 'none', margin: '0 0 4px' }}>
          堆叠柱为「有效加工 + 估算排队」，右轴折线为到达波动 CV_a 与有效加工波动 CV_e；
          悬停可查看 CV₀ 来源、CV_e 方差构成与仿真实测值。
        </div>
        <div ref={queueRef} className="chart-box" style={{ height: 300 }} />
      </div>
      {hasCurve && (
        <div>
          <div className="muted-note" style={{ maxWidth: 'none', margin: '0 0 4px' }}>
            主放大工序的利用率–排队时长曲线（VUT 稳态近似）：利用率越接近 100%，排队时长非线性陡增。
          </div>
          <div ref={sensRef} className="chart-box" style={{ height: 260 }} />
        </div>
      )}
    </div>
  );
}
