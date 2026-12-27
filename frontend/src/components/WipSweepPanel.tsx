import { useEffect, useMemo, useRef, useState } from 'react';
import * as echarts from 'echarts';
import { AlertTriangle, Play, Sparkles, Square } from 'lucide-react';
import { api } from '../api/client';
import { useVsmStore } from '../store/useVsmStore';
import { pickTimeUnit } from './FlowBenchmarkChart';
import type {
  BenchmarkCurvePoint,
  WipSweepJobDTO,
  WipSweepPointDTO,
  WipSweepRequest,
  WipSweepResultDTO,
} from '../types/vsm';

/** 当前实际表现点（与三基准曲线图同口径：静态估算或仿真实测择一） */
export interface WipSweepActualPoint {
  wip: number;
  thPerDay: number;
  ctDays: number | null;
}

interface WipSweepPanelProps {
  /** 三基准曲线采样点；为空（受限拓扑 / 边界不同）时只画扫描实测 */
  curves: BenchmarkCurvePoint[];
  /** 当前实际点（静态估算或仿真实测口径） */
  actualPoint: WipSweepActualPoint | null;
  /** 当前实际点的口径名称，用于图例 */
  actualLabel: string;
  /** 客户需求（件/天） */
  demandPerDay: number;
  /** 理想临界在制品 W₀（件） */
  w0: number | null;
  /** 本次有效工作时间（秒/天），用于件/天 ↔ 件/小时与流动时间换算 */
  availSec: number;
  unit: 'day' | 'hour';
  /** 当前诊断边界是否为制造边界；扫描固定按制造边界计量 */
  boundaryIsManufacturing: boolean;
}

type CurveMode = 'th' | 'ct';

function fmt(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return `${v.toFixed(digits)}%`;
}

/** 流动时间按量级自动选择单位：秒 → 分钟 → 小时 → 天（1 天 = 每日有效工作时间） */
function fmtDuration(days: number | null | undefined, availSec: number): string {
  if (days === null || days === undefined || !Number.isFinite(days)) return '暂无数据';
  const sec = days * availSec;
  if (sec <= 0) return '0 秒';
  if (sec < 60) return `${sec.toFixed(1)} 秒`;
  if (sec < 3600) return `${(sec / 60).toFixed(1)} 分钟`;
  if (sec < availSec) return `${(sec / 3600).toFixed(2)} 小时`;
  return `${days.toFixed(2)} 天`;
}

interface WipSweepChartProps {
  result: WipSweepResultDTO;
  curves: BenchmarkCurvePoint[];
  actualPoint: WipSweepActualPoint | null;
  actualLabel: string;
  demandPerDay: number;
  w0: number | null;
  availSec: number;
  unit: 'day' | 'hour';
  /** 是否叠加理论三基准曲线（当前诊断边界不是制造边界时不叠加） */
  showTheory: boolean;
  /** 是否叠加现状点（当前诊断边界不是制造边界时不叠加，避免跨边界误读） */
  showActual: boolean;
}

/** 理论三基准曲线 + 扫描实测曲线（含 95% 置信带）+ 现状点 + 推荐上限阴影区，同图对照 */
function WipSweepChart({
  result,
  curves,
  actualPoint,
  actualLabel,
  demandPerDay,
  w0,
  availSec,
  unit,
  showTheory,
  showActual,
}: WipSweepChartProps) {
  const chartRef = useRef<HTMLDivElement>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [mode, setMode] = useState<CurveMode>('th');
  /** 横轴：聚焦扫描范围（默认） / 全量程（理论曲线最远端） */
  const [fullRange, setFullRange] = useState(false);
  const rec = result.recommendation;

  // 默认只聚焦扫描点与推荐区间的量级，避免理论曲线最远端（可达数千件）把扫描实测压成一条竖线
  const scanMaxX = Math.max(
    0,
    ...result.points.map((p) => p.avg_wip_observed),
    rec.wip_cap_low ?? 0,
    rec.wip_cap_high ?? 0,
  );
  const xMax = fullRange ? null : Math.max(1, scanMaxX * 1.25);
  const visibleCurves = useMemo(() => {
    if (xMax === null) return curves;
    // 多带一个越界点，让线段画到坐标区右缘后被裁掉
    return curves.filter((c, i) => c.wip <= xMax || (i > 0 && curves[i - 1].wip <= xMax));
  }, [curves, xMax]);
  const hasTheory = showTheory && visibleCurves.length > 0;
  const actualOutside = showActual && !!actualPoint && xMax !== null && actualPoint.wip > xMax;

  useEffect(() => {
    if (!chartRef.current) return;
    if (!instanceRef.current) {
      instanceRef.current = echarts.init(chartRef.current);
    }
    const chart = instanceRef.current;

    const hoursPerDay = Math.max(1e-6, availSec / 3600);
    const rateDivisor = unit === 'day' ? 1 : hoursPerDay;
    const rateUnit = unit === 'day' ? '件/天' : '件/小时';

    const points = result.points;
    const maxCtDays = Math.max(
      0,
      ...points.map((p) =>
        Math.max((p.ct_mean_days ?? 0) + (p.ct_ci95_days ?? 0), p.ct_p95_days ?? 0),
      ),
      ...(hasTheory
        ? visibleCurves.map((c) => Math.max(c.ct_best_days, c.ct_pwc_days, c.ct_worst_days))
        : [0]),
      showActual ? actualPoint?.ctDays ?? 0 : 0,
    );
    const time = pickTimeUnit(maxCtDays, availSec);
    const yUnit = mode === 'th' ? rateUnit : time.name;
    const yName = mode === 'th' ? `吞吐（${rateUnit}）` : `流动时间（${time.name}）`;

    const toX = (wip: number): number => Number(wip.toFixed(4));
    const toY = (thPerDay: number, ctDays: number): number =>
      Number(
        (mode === 'th' ? thPerDay / rateDivisor : (ctDays * availSec) / time.unitSec).toFixed(4),
      );
    /** 流动时间为空（无观测样本 / 停滞）时返回 null，交给 ECharts 留空而不是画成 0 */
    const toYOrNull = (p: WipSweepPointDTO): number | null => {
      if (mode === 'th') return Number((p.th_mean / rateDivisor).toFixed(4));
      if (p.ct_mean_days === null || p.ct_mean_days === undefined) return null;
      return Number(((p.ct_mean_days * availSec) / time.unitSec).toFixed(4));
    };
    /** 复制数 < 2（或有效样本不足 2 次）时后端给 null：不得画置信带、不得显示 ± 0 */
    const toCi = (p: WipSweepPointDTO): number | null => {
      const raw = mode === 'th' ? p.th_ci95 : p.ct_ci95_days;
      if (raw === null || raw === undefined || !Number.isFinite(raw)) return null;
      return Number(
        (mode === 'th' ? raw / rateDivisor : (raw * availSec) / time.unitSec).toFixed(4),
      );
    };

    const live = points
      .filter((p) => !p.stalled)
      .slice()
      .sort((a, b) => a.avg_wip_observed - b.avg_wip_observed);
    const stalled = points.filter((p) => p.stalled);
    const pointByX = new Map<number, WipSweepPointDTO>();
    for (const p of points) pointByX.set(toX(p.avg_wip_observed), p);

    const series: echarts.SeriesOption[] = [];
    if (hasTheory) {
      series.push(
        {
          name: '理想基准（零波动）',
          type: 'line',
          showSymbol: false,
          itemStyle: { color: '#16a34a' },
          lineStyle: { width: 2 },
          data: visibleCurves.map((c) => [toX(c.wip), toY(c.th_best, c.ct_best_days)]),
        },
        {
          name: '一般随机参考（PWC）',
          type: 'line',
          showSymbol: false,
          itemStyle: { color: '#2563eb' },
          lineStyle: { width: 2.5 },
          data: visibleCurves.map((c) => [toX(c.wip), toY(c.th_pwc, c.ct_pwc_days)]),
        },
        {
          name: '最差基准（全部阻塞）',
          type: 'line',
          showSymbol: false,
          itemStyle: { color: '#dc2626' },
          lineStyle: { width: 2 },
          data: visibleCurves.map((c) => [toX(c.wip), toY(c.th_worst, c.ct_worst_days)]),
        },
      );
    }

    // 95% 置信带：用自定义多边形直接围出「均值 ± CI95」面积。
    // 不用 stack + areaStyle：值轴上堆叠面积会把多边形延伸到坐标区边缘（实测渲染越界）。
    const bandPoints = live
      .map((p) => {
        const mean = toYOrNull(p);
        const ci = toCi(p);
        // 单次复制（或有效样本不足 2 次）时没有置信区间：不画置信带，只留单点估计
        if (mean === null || ci === null) return null;
        return {
          x: toX(p.avg_wip_observed),
          lower: Math.max(0, Number((mean - ci).toFixed(4))),
          upper: Number((mean + ci).toFixed(4)),
        };
      })
      .filter((b): b is { x: number; lower: number; upper: number } => b !== null);
    if (bandPoints.length >= 2) {
      series.push({
        name: '95% 置信区间',
        type: 'custom',
        silent: true,
        clip: true,
        z: 1,
        itemStyle: { color: '#0f766e', opacity: 0.3 },
        data: bandPoints.map((b) => [b.x, b.lower, b.upper]),
        encode: { x: 0, y: [1, 2] },
        renderItem: (params: { dataIndex: number }, api: echarts.CustomSeriesRenderItemAPI) => {
          if (params.dataIndex !== 0) return null;
          const upper = bandPoints.map((b) => api.coord([b.x, b.upper]));
          const lower = bandPoints.map((b) => api.coord([b.x, b.lower])).reverse();
          return {
            type: 'polygon',
            shape: { points: [...upper, ...lower] },
            style: { fill: 'rgba(15, 118, 110, 0.16)', stroke: 'none' },
          };
        },
      } as unknown as echarts.SeriesOption);
    }

    const markLineData: Array<Record<string, unknown>> = [];
    if (w0 !== null && Number.isFinite(w0) && w0 > 0) {
      markLineData.push({
        xAxis: toX(w0),
        lineStyle: { color: '#64748b', type: 'dashed', width: 1.5 },
        label: {
          formatter: `W₀ = ${w0.toFixed(1)} 件`,
          position: 'insideEndTop',
          color: '#475569',
        },
      });
    }
    if (mode === 'th' && Number.isFinite(demandPerDay) && demandPerDay > 0) {
      markLineData.push({
        yAxis: Number((demandPerDay / rateDivisor).toFixed(4)),
        lineStyle: { color: '#d97706', type: 'dashed', width: 1.5 },
        label: {
          formatter: `客户需求 ${(demandPerDay / rateDivisor).toFixed(2)} ${rateUnit}`,
          position: 'insideEndTop',
          color: '#b45309',
        },
      });
    }

    series.push({
      name: '扫描实测（均值）',
      type: 'line',
      symbol: 'circle',
      symbolSize: 8,
      itemStyle: { color: '#0f766e' },
      lineStyle: { width: 2.5 },
      data: live.map((p) => [toX(p.avg_wip_observed), toYOrNull(p)]),
      markLine: {
        symbol: ['none', 'none'] as [string, string],
        silent: true,
        data: markLineData,
      },
      ...(rec.wip_cap_low !== null && rec.wip_cap_high !== null
        ? {
            markArea: {
              silent: true,
              itemStyle: { color: 'rgba(34, 197, 94, 0.12)' },
              label: {
                // 全量程模式下区间只剩几像素，标签会被裁出坐标区，改由上方推荐横幅说明
                show: xMax !== null,
                formatter: `推荐上限区间 ${rec.wip_cap_low} ~ ${rec.wip_cap_high} 件（按上限刻度）`,
                position: 'insideTop',
                color: '#15803d',
                fontSize: 11,
              },
              data: [[{ xAxis: rec.wip_cap_low }, { xAxis: rec.wip_cap_high }]],
            },
          }
        : {}),
    } as echarts.SeriesOption);

    if (stalled.length > 0) {
      series.push({
        name: '停滞点（不计入推荐）',
        type: 'scatter',
        symbolSize: 9,
        itemStyle: { color: '#f3f4f6', borderColor: '#6b7280', borderWidth: 1.5 },
        data: stalled.map((p) => [toX(p.avg_wip_observed), toYOrNull(p)]),
      });
    }

    if (showActual && actualPoint && (mode === 'th' || actualPoint.ctDays !== null)) {
      series.push({
        name: actualLabel,
        type: 'scatter',
        symbolSize: 12,
        itemStyle: { color: '#7c3aed' },
        // 现状点超出当前横轴范围时不入图（否则会把纵轴撑大），图下已有文字提示
        data: actualOutside
          ? []
          : [[toX(actualPoint.wip), toY(actualPoint.thPerDay, actualPoint.ctDays ?? 0)]],
      });
    }

    const option: echarts.EChartsOption = {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        formatter: (params: unknown) => {
          const raw = (Array.isArray(params) ? params : [params]) as Array<{
            marker?: string;
            seriesName?: string;
            data?: number[];
          }>;
          // 置信带是自定义多边形，不逐系列提示；命中扫描点时单独给出区间
          const list = raw.filter((item) => item.seriesName !== '95% 置信区间');
          const itemX = (item: { data?: number[] }): number | undefined =>
            Array.isArray(item.data) && typeof item.data[0] === 'number' ? item.data[0] : undefined;
          // 值轴上各系列按各自最近点取值，命中扫描点要逐项找，不能只看第一项
          let hit: WipSweepPointDTO | undefined;
          for (const item of list) {
            const x = itemX(item);
            if (x === undefined) continue;
            const found = pointByX.get(Number(x.toFixed(4)));
            if (found) {
              hit = found;
              break;
            }
          }
          const wip = hit ? toX(hit.avg_wip_observed) : itemX(list[0] ?? raw[0] ?? {});
          const lines = list.map((item) => {
            const value = Array.isArray(item.data) ? item.data[1] : undefined;
            const text =
              typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '—';
            const isSweep =
              (item.seriesName ?? '').startsWith('扫描实测') ||
              (item.seriesName ?? '').startsWith('停滞点');
            const capNote = isSweep && hit ? `（上限 ${hit.wip_cap} 件）` : '';
            return `${item.marker ?? ''}${item.seriesName ?? ''}：${text} ${yUnit}${capNote}`;
          });
          if (hit) {
            const mean = toYOrNull(hit);
            const ci = toCi(hit);
            if (mean !== null && ci !== null) {
              lines.push(
                `95% 置信区间：${Math.max(0, mean - ci).toFixed(2)} ~ ${(mean + ci).toFixed(2)} ${yUnit}`,
              );
            } else {
              lines.push('95% 置信区间：无法估计（仅 1 次复制或有效样本不足 2 次）');
            }
          }
          const head = `在制品 ${typeof wip === 'number' ? wip.toFixed(1) : '—'} 件`;
          return [head, ...lines].join('<br/>');
        },
      },
      legend: { top: 4, left: 0, right: 0, type: 'scroll' },
      grid: { left: 60, right: 24, top: 56, bottom: 44 },
      xAxis: {
        type: 'value',
        name: '在制品 WIP（件）',
        nameLocation: 'middle',
        nameGap: 26,
        min: 0,
        ...(xMax !== null ? { max: Number(xMax.toFixed(2)) } : {}),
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
  }, [
    result,
    visibleCurves,
    actualPoint,
    actualLabel,
    demandPerDay,
    w0,
    availSec,
    unit,
    mode,
    hasTheory,
    fullRange,
    showActual,
  ]);

  useEffect(() => {
    return () => {
      instanceRef.current?.dispose();
      instanceRef.current = null;
    };
  }, []);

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
          className="btn-secondary"
          onClick={() => setFullRange((v) => !v)}
          title="扫描范围：横轴只覆盖扫描点与推荐区间的量级；全量程：横轴覆盖理论曲线最远端"
        >
          {fullRange ? '切换为扫描范围' : '切换为全量程'}
        </button>
        <span className="muted-note" style={{ maxWidth: 'none', margin: 0 }}>
          横轴为在制品（件）：理论三曲线按在制品；扫描点按该上限下的实测平均在制品绘制；绿色阴影区按 WIP
          上限刻度绘制（实测在制品 ≤ 上限），逐点上限与实测值见下表。
        </span>
      </div>
      <div ref={chartRef} className="chart-box" style={{ height: 340 }} />
      {actualOutside && actualPoint && (
        <p className="muted-note" style={{ maxWidth: 'none' }}>
          {actualLabel}的在制品为 {fmt(actualPoint.wip, 1)} 件，超出当前「扫描范围」横轴（上限{' '}
          {fmt(xMax, 1)} 件）；需要与现状点同图对照时请切换为「全量程」。
        </p>
      )}
    </div>
  );
}

export function WipSweepPanel({
  curves,
  actualPoint,
  actualLabel,
  demandPerDay,
  w0,
  availSec,
  unit,
  boundaryIsManufacturing,
}: WipSweepPanelProps) {
  const altId = useVsmStore((s) => s.currentAlternative?.id ?? null);
  const dirty = useVsmStore((s) => s.dirty);

  const [targetSl, setTargetSl] = useState('95');
  const [targetOtd, setTargetOtd] = useState('');
  const [targetCohort, setTargetCohort] = useState('');
  const [graceDays, setGraceDays] = useState('3');
  const [minClearRate, setMinClearRate] = useState('80');
  const [pointsText, setPointsText] = useState('');
  const [simDays, setSimDays] = useState('20');
  const [warmupDays, setWarmupDays] = useState('3');
  const [replications, setReplications] = useState('5');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [ctCv, setCtCv] = useState('0.1');
  const [mttrMin, setMttrMin] = useState('20');
  const [baseSeed, setBaseSeed] = useState('42');
  const [enableBreakdowns, setEnableBreakdowns] = useState(true);
  const [enableRework, setEnableRework] = useState(false);
  const [enableBackorder, setEnableBackorder] = useState(true);

  const [job, setJob] = useState<WipSweepJobDTO | null>(null);
  const [starting, setStarting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [applyName, setApplyName] = useState('');
  const [applyDesc, setApplyDesc] = useState('');
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [appliedName, setAppliedName] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const jobIdRef = useRef<string | null>(null);

  /** 尽力取消仍在运行的旧作业（失败忽略：作业可能已完成或已过期） */
  const cancelStaleJob = () => {
    const staleJobId = jobIdRef.current;
    jobIdRef.current = null;
    if (staleJobId) {
      void api.cancelWipSweepJob(staleJobId).catch(() => {
        /* 忽略 */
      });
    }
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      // 卸载时（切换方案 / 诊断边界 / 离开本页都会让面板重挂载）取消旧作业，避免长任务继续占用扫描线程池
      cancelStaleJob();
    };
  }, []);

  // 切换方案时清空上一份扫描结果，避免跨方案残留；旧作业尽力取消
  useEffect(() => {
    cancelStaleJob();
    setJob(null);
    setError(null);
    setApplyError(null);
    setAppliedName(null);
    setApplyName('');
    setApplyDesc('');
  }, [altId]);

  const validation = useMemo(() => {
    const problems: string[] = [];
    const num = (text: string) => (text.trim() === '' ? Number.NaN : Number(text));

    const sl = num(targetSl);
    if (!Number.isFinite(sl) || sl < 0 || sl > 100) {
      problems.push('目标交付达成率需在 0 ~ 100 之间');
    }

    let otd: number | null = null;
    if (targetOtd.trim() !== '') {
      const v = num(targetOtd);
      if (!Number.isFinite(v) || v < 0 || v > 100) {
        problems.push('目标按期交付率需在 0 ~ 100 之间，或留空');
      } else {
        otd = v;
      }
    }

    // 补交口径目标（可选）：宽限期队列口径的最终交付率 + 欠交完成率门槛
    let cohortTarget: number | null = null;
    if (targetCohort.trim() !== '') {
      const v = num(targetCohort);
      if (!Number.isFinite(v) || v < 0 || v > 100) {
        problems.push('目标补交口径达成率需在 0 ~ 100 之间，或留空');
      } else {
        cohortTarget = v;
      }
    }
    // 口径参数只在启用目标时生效；未启用时按默认值提交，隐藏字段不会拦住扫描
    let grace = 3.0;
    let minClear = 80.0;
    if (cohortTarget !== null) {
      const g = num(graceDays);
      if (!Number.isFinite(g) || g < 0 || g > 90) {
        problems.push('补交宽限期需在 0 ~ 90 天之间');
      } else {
        grace = g;
      }
      const m = num(minClearRate);
      if (!Number.isFinite(m) || m < 0 || m > 100) {
        problems.push('最低欠交完成率需在 0 ~ 100 之间');
      } else {
        minClear = m;
      }
    }

    let points: number[] | null = null;
    if (pointsText.trim() !== '') {
      const tokens = pointsText
        .split(/[\s,，、;；]+/)
        .map((t) => t.trim())
        .filter((t) => t.length > 0);
      if (tokens.length > 30) problems.push('扫描点最多 30 个');
      const parsed: number[] = [];
      for (const token of tokens) {
        if (!/^\d+$/.test(token)) {
          problems.push(`扫描点「${token}」不是整数（需为 1 ~ 1000000 的整数）`);
          break;
        }
        const v = Number(token);
        if (v < 1 || v > 1_000_000) {
          problems.push(`扫描点「${token}」超出 1 ~ 1000000`);
          break;
        }
        parsed.push(v);
      }
      if (parsed.length > 0) {
        points = Array.from(new Set(parsed)).sort((a, b) => a - b);
      }
    }

    const days = num(simDays);
    if (!Number.isFinite(days) || days < 1 || days > 90) problems.push('仿真天数需在 1 ~ 90 之间');
    const warm = num(warmupDays);
    if (!Number.isFinite(warm) || warm < 0 || warm > 30) {
      problems.push('预热天数需在 0 ~ 30 之间');
    } else if (Number.isFinite(days) && warm >= days) {
      problems.push('预热天数必须小于仿真天数');
    }
    if (cohortTarget !== null) {
      if (!enableBackorder) {
        problems.push('启用补交口径目标时必须开启「欠交补交」（否则不存在补交）');
      } else if (Number.isFinite(days) && Number.isFinite(warm) && grace >= days - warm) {
        problems.push(
          `补交宽限期必须小于统计窗口（仿真天数 − 预热天数 = ${(days - warm).toFixed(1)} 天）`,
        );
      }
    }
    const reps = num(replications);
    if (!Number.isInteger(reps) || reps < 1 || reps > 30) {
      problems.push('蒙特卡洛次数需为 1 ~ 30 的整数');
    }
    const cv = num(ctCv);
    if (!Number.isFinite(cv) || cv < 0 || cv > 0.5) {
      problems.push('CT 波动系数需在 0 ~ 0.5 之间');
    }
    const mttr = num(mttrMin);
    if (!Number.isFinite(mttr) || mttr < 1 || mttr > 480) {
      problems.push('平均修复 MTTR 需在 1 ~ 480 分钟之间');
    }
    const seed = num(baseSeed);
    if (!Number.isInteger(seed) || seed < 0 || seed > 1_000_000) {
      problems.push('随机种子需为 0 ~ 1000000 的整数');
    }

    if (problems.length > 0) return { payload: null as WipSweepRequest | null, problems };

    const payload: WipSweepRequest = {
      target_service_level_pct: sl,
      target_otd_pct: otd,
      target_final_delivery_rate_pct: cohortTarget,
      backorder_grace_days: grace,
      min_backorder_clear_rate_pct: minClear,
      wip_points: points,
      sim_config: {
        sim_days: days,
        warmup_days: warm,
        replications: reps,
        base_seed: seed,
        ct_cv: cv,
        mttr_min: mttr,
        enable_breakdowns: enableBreakdowns,
        enable_rework: enableRework,
        enable_backorder: enableBackorder,
      },
    };
    return { payload, problems };
  }, [
    targetSl,
    targetOtd,
    targetCohort,
    graceDays,
    minClearRate,
    pointsText,
    simDays,
    warmupDays,
    replications,
    ctCv,
    mttrMin,
    baseSeed,
    enableBreakdowns,
    enableRework,
    enableBackorder,
  ]);

  const isRunning = starting || job?.status === 'pending' || job?.status === 'running';
  const result = job?.status === 'completed' ? job.result : null;
  const rec = result?.recommendation ?? null;
  // 本次扫描是否启用补交口径目标（宽限期队列口径 + 欠交完成率门槛）
  const cohortTargetValue = rec?.target_final_delivery_rate_pct ?? null;
  const cohortBasis = cohortTargetValue !== null;

  useEffect(() => {
    const low = rec?.wip_cap_low;
    if (low !== null && low !== undefined) {
      setApplyName((cur) => (cur.trim() ? cur : `未来状态 WIP${low}`));
    }
  }, [rec]);

  const handleStart = async () => {
    if (!altId || !validation.payload || dirty) return;
    setStarting(true);
    setError(null);
    setApplyError(null);
    setAppliedName(null);
    try {
      const started = await api.startWipSweepJob(altId, validation.payload);
      if (!mountedRef.current) {
        // 启动响应返回前组件已卸载：卸载清理拿不到作业 ID，这里按响应里的 ID 补一次尽力取消，
        // 避免作业继续占用单线程扫描池
        void api.cancelWipSweepJob(started.job_id).catch(() => {
          /* 忽略 */
        });
        return;
      }
      jobIdRef.current = started.job_id;
      setJob(started);
      let current = started;
      while (current.status === 'pending' || current.status === 'running') {
        await new Promise<void>((resolve) => {
          window.setTimeout(resolve, 400);
        });
        if (!mountedRef.current || jobIdRef.current !== started.job_id) return;
        current = await api.getWipSweepJob(started.job_id);
        if (!mountedRef.current || jobIdRef.current !== started.job_id) return;
        setJob(current);
      }
      if (current.status === 'failed') {
        setError(current.error ?? 'WIP 扫描执行失败');
      }
      // 终态后不再需要取消
      jobIdRef.current = null;
    } catch (e) {
      if (mountedRef.current) {
        setError(e instanceof Error ? e.message : 'WIP 扫描启动失败');
      }
    } finally {
      if (mountedRef.current) {
        setStarting(false);
        setCancelling(false);
      }
    }
  };

  const handleCancel = async () => {
    const id = jobIdRef.current;
    if (!id) return;
    setCancelling(true);
    try {
      await api.cancelWipSweepJob(id);
    } catch (e) {
      if (mountedRef.current) {
        setError(e instanceof Error ? e.message : '取消扫描失败');
        setCancelling(false);
      }
    }
  };

  const handleApply = async () => {
    const low = rec?.wip_cap_low;
    if (!altId || low === null || low === undefined) return;
    const name = applyName.trim();
    if (!name) {
      setApplyError('请填写新方案名称');
      return;
    }
    setApplying(true);
    setApplyError(null);
    try {
      const created = await api.applyWipSweepCandidate(altId, {
        name,
        recommended_wip_cap: low,
        ...(applyDesc.trim() ? { description: applyDesc.trim() } : {}),
      });
      const projects = await api.listProjects();
      useVsmStore.setState({
        projects,
        toast: `已基于建议上限 ${low} 件创建方案「${created.name}」`,
      });
      if (mountedRef.current) setAppliedName(created.name);
    } catch (e) {
      if (mountedRef.current) {
        setApplyError(e instanceof Error ? e.message : '创建未来状态方案失败');
      }
    } finally {
      if (mountedRef.current) setApplying(false);
    }
  };

  const hoursPerDay = Math.max(1e-6, availSec / 3600);
  const rateDivisor = unit === 'day' ? 1 : hoursPerDay;
  const rateUnit = unit === 'day' ? '件/天' : '件/小时';
  const rateText = (v: number): string => (v / rateDivisor).toFixed(2);
  /**
   * 整改 B5（P2-01）：件/小时视图下同步换算说明与原因文案里的速率单位，避免残留「件/天」。
   * 后端口径提示与推荐原因按件/天给出，前端按本次有效工作时间换算后展示。
   */
  const syncRateUnit = (text: string): string =>
    unit === 'day'
      ? text
      : text.replace(
          /(\d+(?:\.\d+)?) 件\/天/g,
          (_m, v: string) => `${(Number(v) / rateDivisor).toFixed(2)} 件/小时`,
        );
  /** 流动时间：空值（无观测样本 / 停滞）显示 —，不显示 0 或「暂无数据」 */
  const ctText = (days: number | null | undefined): string =>
    days === null || days === undefined || !Number.isFinite(days) ? '—' : fmtDuration(days, availSec);

  const canStart = !!altId && !dirty && !isRunning && validation.payload !== null;

  const statusOf = (
    p: WipSweepPointDTO,
  ): { text: string; cls: string; title?: string } => {
    if (p.stalled) {
      return {
        text: '停滞',
        cls: 'vsm-badge badge-danger',
        title: p.reject_reason ?? undefined,
      };
    }
    if (
      rec &&
      rec.wip_cap_low !== null &&
      rec.wip_cap_high !== null &&
      p.wip_cap >= rec.wip_cap_low &&
      p.wip_cap <= rec.wip_cap_high
    ) {
      return { text: '推荐区间', cls: 'vsm-badge badge-info' };
    }
    // 整改 C2（R2-02）：优先消费后端统一判定（与推荐区间筛选同源，按未舍入原值比较），
    // 不再用舍入后的展示百分数在页面重算；历史结果缺该字段时才回退到本地重算。
    if (typeof p.meets_targets === 'boolean') {
      return p.meets_targets
        ? { text: '达标', cls: 'vsm-badge badge-muted' }
        : {
            text: '未达标',
            cls: 'vsm-badge badge-warn',
            title: p.reject_reason ?? undefined,
          };
    }
    const meets =
      !!rec &&
      // 稳态产能不足（吃老本假达标）与队列入样为 0（证据不足）都不能算达标
      p.sustained_capacity_warning !== true &&
      p.backorder_cohort_insufficient !== true &&
      p.service_level_pct >= rec.target_service_level_pct - 1e-9 &&
      (rec.target_otd_pct === null || p.on_time_delivery_pct >= rec.target_otd_pct - 1e-9) &&
      (rec.target_final_delivery_rate_pct === null ||
        rec.target_final_delivery_rate_pct === undefined ||
        (p.backorder_incomplete !== true &&
          p.final_delivery_rate_cohort_pct !== null &&
          p.final_delivery_rate_cohort_pct !== undefined &&
          p.final_delivery_rate_cohort_pct >= rec.target_final_delivery_rate_pct - 1e-9));
    return meets
      ? { text: '达标', cls: 'vsm-badge badge-muted' }
      : { text: '未达标', cls: 'vsm-badge badge-warn' };
  };

  return (
    <div>
      <p className="muted-note" style={{ maxWidth: 'none' }}>
        对一组 WIP 上限逐点运行多复制离散事件仿真（每个点都按 CONWIP 通行卡门控：通行卡只覆盖制造边界内的在制品，
        只在跨越制造边界进入时门控），给出吞吐、流动时间与交付达成率的实测曲线和达标推荐区间。
        扫描不写入仿真历史与输入快照。
      </p>

      {!boundaryIsManufacturing && (
        <div className="deviation-banner is-warning">
          <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          当前诊断边界不是制造边界：扫描仍固定按<strong>制造边界</strong>计量，不叠加当前边界的三基准曲线，
          也不叠加当前边界的现状点（避免跨边界误读）。
        </div>
      )}

      {dirty && (
        <div className="deviation-banner is-warning">
          <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          当前画布有未保存改动：扫描基于<strong>已保存</strong>的图谱与参数，请先保存后再扫描，否则结果与画布不一致。
        </div>
      )}

      <div className="sim-params-grid" style={{ marginTop: 8 }}>
        <label className="sim-field">
          <span>目标交付达成率（%）</span>
          <input
            type="number"
            className="text-input"
            min={0}
            max={100}
            step={1}
            value={targetSl}
            onChange={(e) => setTargetSl(e.target.value)}
          />
        </label>
        <label className="sim-field">
          <span>目标按期交付率（%，可空）</span>
          <input
            type="number"
            className="text-input"
            min={0}
            max={100}
            step={1}
            placeholder="留空则不设"
            value={targetOtd}
            onChange={(e) => setTargetOtd(e.target.value)}
          />
        </label>
        <label className="sim-field">
          <span>目标补交口径达成率（%，可空）</span>
          <input
            type="number"
            className="text-input"
            min={0}
            max={100}
            step={1}
            placeholder="留空则不设"
            title="宽限期队列口径的最终交付率目标：只统计发生时刻 ≤ 统计期末 − 补交宽限期的需求事件，队列内到期末仍未清的欠交计入未达成；与交付达成率、按期交付率同时满足才算达标"
            value={targetCohort}
            onChange={(e) => setTargetCohort(e.target.value)}
          />
        </label>
        {targetCohort.trim() !== '' && (
          <>
            <label className="sim-field">
              <span>补交宽限期（天）</span>
              <input
                type="number"
                className="text-input"
                min={0}
                max={90}
                step={0.5}
                value={graceDays}
                onChange={(e) => setGraceDays(e.target.value)}
              />
            </label>
            <label className="sim-field">
              <span>最低欠交完成率（%）</span>
              <input
                type="number"
                className="text-input"
                min={0}
                max={100}
                step={1}
                value={minClearRate}
                onChange={(e) => setMinClearRate(e.target.value)}
              />
            </label>
          </>
        )}
        <label className="sim-field" style={{ gridColumn: 'span 2' }}>
          <span>WIP 上限扫描点（留空按 W₀ 倍数自动生成）</span>
          <input
            className="text-input"
            placeholder="例如：5, 8, 10, 13, 15, 20（1 ~ 1000000 的整数，最多 30 个）"
            value={pointsText}
            onChange={(e) => setPointsText(e.target.value)}
          />
        </label>
        <label className="sim-field">
          <span>仿真天数</span>
          <input
            type="number"
            className="text-input"
            min={1}
            max={90}
            value={simDays}
            onChange={(e) => setSimDays(e.target.value)}
          />
        </label>
        <label className="sim-field">
          <span>预热天数</span>
          <input
            type="number"
            className="text-input"
            min={0}
            max={30}
            value={warmupDays}
            onChange={(e) => setWarmupDays(e.target.value)}
          />
        </label>
        <label className="sim-field">
          <span>蒙特卡洛次数</span>
          <input
            type="number"
            className="text-input"
            min={1}
            max={30}
            value={replications}
            onChange={(e) => setReplications(e.target.value)}
          />
        </label>
        <div className="sim-toggles">
          <label className="field-check">
            <input
              type="checkbox"
              checked={enableBreakdowns}
              onChange={(e) => setEnableBreakdowns(e.target.checked)}
            />
            <span>随机故障（MTBF/MTTR）</span>
          </label>
          <label className="field-check">
            <input
              type="checkbox"
              checked={enableRework}
              onChange={(e) => setEnableRework(e.target.checked)}
            />
            <span>不良品返工（否则报废）</span>
          </label>
          <label className="field-check" title="缺货需求进入欠交队列，成品到货优先补交；关闭即回到「缺货即丢单」">
            <input
              type="checkbox"
              checked={enableBackorder}
              onChange={(e) => setEnableBackorder(e.target.checked)}
            />
            <span>欠交补交（缺货入队，到货优先补交）</span>
          </label>
        </div>
      </div>

      {targetCohort.trim() !== '' && (
        <p className="muted-note" style={{ maxWidth: 'none', marginTop: 4 }}>
          补交口径目标按<strong>宽限期队列</strong>判定：只统计发生时刻 ≤ 统计期末 − 补交宽限期的需求事件，
          队列内到期末仍未补交的欠交计入未达成；欠交完成率（期内补交完成 ÷ 期内欠交发生）低于门槛的扫描点不进推荐区间。
          需开启「欠交补交」。
        </p>
      )}

      <button
        type="button"
        className="link-btn"
        style={{ display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 6 }}
        onClick={() => setShowAdvanced((v) => !v)}
      >
        {showAdvanced ? '收起高级配置' : '展开高级配置（波动 / 修复时间 / 随机种子）'}
      </button>
      {showAdvanced && (
        <div className="sim-params-grid" style={{ marginTop: 6 }}>
          <label className="sim-field">
            <span>CT 波动系数（CV）</span>
            <input
              type="number"
              className="text-input"
              step={0.05}
              min={0}
              max={0.5}
              value={ctCv}
              onChange={(e) => setCtCv(e.target.value)}
            />
          </label>
          <label className="sim-field">
            <span>平均修复 MTTR（分）</span>
            <input
              type="number"
              className="text-input"
              min={1}
              max={480}
              value={mttrMin}
              onChange={(e) => setMttrMin(e.target.value)}
            />
          </label>
          <label className="sim-field">
            <span>随机种子</span>
            <input
              type="number"
              className="text-input"
              min={0}
              max={1_000_000}
              value={baseSeed}
              onChange={(e) => setBaseSeed(e.target.value)}
            />
          </label>
        </div>
      )}

      {validation.problems.length > 0 && (
        <div className="deviation-banner is-warning" style={{ marginTop: 8 }}>
          <ul style={{ margin: '2px 0 0 18px', padding: 0 }}>
            {validation.problems.map((problem, idx) => (
              <li key={idx}>{problem}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="sim-actions-row">
        <button
          type="button"
          className="sim-run-btn"
          disabled={!canStart}
          onClick={() => void handleStart()}
          title={
            dirty
              ? '请先保存画布改动'
              : validation.payload === null
                ? '请先修正上面的配置问题'
                : '按当前配置启动异步扫描'
          }
        >
          <Play size={14} /> {isRunning ? '正在扫描…' : '开始 WIP 扫描'}
        </button>

        {isRunning && job && (
          <div className="sim-progress-wrap">
            <div className="sim-progress-meta">
              <span>
                进度：{job.completed_runs} / {job.total_runs} 次仿真 ·{' '}
                {job.progress_pct.toFixed(0)}%
              </span>
            </div>
            <div className="sim-progress-track">
              <div
                className="sim-progress-fill"
                style={{ width: `${Math.max(4, job.progress_pct)}%` }}
              />
            </div>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => void handleCancel()}
              disabled={cancelling}
              title="中止当前扫描"
            >
              <Square size={12} /> {cancelling ? '正在取消…' : '取消扫描'}
            </button>
          </div>
        )}
      </div>

      {error && <div className="deviation-banner is-high">{error}</div>}

      {job?.status === 'cancelled' && (
        <p className="muted-note" style={{ maxWidth: 'none' }}>
          扫描已取消，可调整配置后重新开始。
        </p>
      )}

      {!job && (
        <p className="muted-note" style={{ maxWidth: 'none' }}>
          已知限制：装配合流按 1 / 配比系数计入通行卡占用（口径偏保守，可能略微降低装配网络利用率）；
          极小上限叠加装配合流时可能出现停滞点（统计期内制造边界既无进入也无产出），停滞点会被标记且不计入推荐区间。
        </p>
      )}

      {result && rec && (
        <>
          <div className="snapshot-bar" style={{ marginTop: 8 }}>
            <span className="vsm-badge badge-muted">制造边界</span>
            <span className="snapshot-bar-meta">
              W₀ = {fmt(result.w0_units, 1)} 件 · r_b = {rateText(result.rb_per_day)} {rateUnit}
            </span>
            <span className="snapshot-bar-meta">{result.points.length} 个扫描点</span>
            <span className="snapshot-bar-meta">
              目标：交付达成率 ≥ {fmt(rec.target_service_level_pct, 1)}%
              {rec.target_otd_pct !== null ? `、按期交付率 ≥ ${fmt(rec.target_otd_pct, 1)}%` : ''}
              {cohortBasis
                ? `、补交口径达成率 ≥ ${fmt(cohortTargetValue, 1)}%（宽限期 ${fmt(
                    rec.backorder_grace_days ?? 0,
                    1,
                  )} 天，欠交完成率 ≥ ${fmt(rec.min_backorder_clear_rate_pct ?? 0, 1)}%）`
                : ''}
            </span>
          </div>

          {rec.target_achievable && rec.wip_cap_low !== null && rec.wip_cap_high !== null ? (
            <div className="deviation-banner is-info">
              <strong>
                推荐 WIP 上限区间：{rec.wip_cap_low} ~ {rec.wip_cap_high} 件
              </strong>
              <div style={{ marginTop: 2 }}>
                下限为满足目标的最小上限；上限是<strong>连续达标且已实际仿真</strong>的扫描点中，在向上取整的裕度内
                （不超过下限的 20% 缓冲）取<strong>连续达标的最大实测上限</strong>——停滞点与未达标点一律排除，上界不会越出已测范围。
              </div>
            </div>
          ) : (
            <div className="deviation-banner is-warning">
              <strong>当前扫描范围内无法达标，不给出推荐上限。</strong>
              {rec.reason && <div style={{ marginTop: 2 }}>{syncRateUnit(rec.reason)}</div>}
            </div>
          )}

          <div style={{ marginTop: 10 }}>
            <WipSweepChart
              result={result}
              curves={curves}
              actualPoint={actualPoint}
              actualLabel={actualLabel}
              demandPerDay={demandPerDay}
              w0={w0}
              availSec={availSec}
              unit={unit}
              showTheory={boundaryIsManufacturing}
              showActual={boundaryIsManufacturing}
            />
          </div>

          {result.points.some(
            (p) =>
              p.th_ci95 === null ||
              p.th_ci95 === undefined ||
              p.ct_ci95_days === null ||
              p.ct_ci95_days === undefined,
          ) && (
            <div className="deviation-banner is-warning" style={{ marginTop: 10 }}>
              <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
              仅 1 次复制（或有效样本不足 2 次），无法估计 95% 置信区间：表中吞吐与流动时间只给单点估计，
              图上不绘制 95% 置信带，也不显示 ± 0。
            </div>
          )}

          <div className="table-scroll" style={{ marginTop: 10 }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>WIP 上限</th>
                  <th>实测平均 WIP</th>
                  <th>吞吐（{rateUnit}）</th>
                  <th>流动时间（均值 ± CI95）</th>
                  <th title="P95 为多次复制合并观测样本口径；无观测样本或停滞时显示 —">CT P95</th>
                  <th>交付达成率</th>
                  <th>按期交付率</th>
                  <th>最终交付率</th>
                  {cohortBasis && <th>补交口径达成率</th>}
                  {cohortBasis && <th>欠交完成率</th>}
                  <th>瓶颈（利用率）</th>
                  <th>通行卡峰值占用</th>
                  <th>入口被拦次数</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {result.points.map((p) => {
                  const status = statusOf(p);
                  return (
                    <tr key={p.wip_cap} className={p.stalled ? 'row-danger' : undefined}>
                      <td>{p.wip_cap} 件</td>
                      <td>{fmt(p.avg_wip_observed, 2)}</td>
                      <td
                        title={
                          p.th_ci95 === null || p.th_ci95 === undefined
                            ? '仅 1 次复制（或有效样本不足 2 次），无法估计 95% 置信区间'
                            : undefined
                        }
                      >
                        {rateText(p.th_mean)}
                        {p.th_ci95 === null || p.th_ci95 === undefined
                          ? '（无 CI）'
                          : ` ± ${rateText(p.th_ci95)}`}
                      </td>
                      <td
                        title={
                          p.ct_ci95_days === null || p.ct_ci95_days === undefined
                            ? '仅 1 次复制（或有效样本不足 2 次），无法估计 95% 置信区间'
                            : undefined
                        }
                      >
                        {ctText(p.ct_mean_days)}
                        {p.ct_ci95_days === null || p.ct_ci95_days === undefined
                          ? ''
                          : `（±${fmtDuration(p.ct_ci95_days, availSec)}）`}
                      </td>
                      <td>{ctText(p.ct_p95_days)}</td>
                      <td>{pct(p.service_level_pct)}</td>
                      <td>{pct(p.on_time_delivery_pct)}</td>
                      <td>
                        {p.final_delivery_rate_pct === null ? '—' : pct(p.final_delivery_rate_pct)}
                      </td>
                      {cohortBasis && (
                        <td
                          title={`宽限期队列入样需求 ${fmt(
                            p.backorder_cohort_demand_units ?? 0,
                            1,
                          )} 笔（各复制均值）· 期末未清欠交 ${fmt(p.backorder_end_units ?? 0, 1)} 件`}
                        >
                          {p.backorder_cohort_insufficient
                            ? '证据不足（入样 0 笔）'
                            : p.final_delivery_rate_cohort_pct === null ||
                                p.final_delivery_rate_cohort_pct === undefined
                              ? '—'
                              : pct(p.final_delivery_rate_cohort_pct)}
                        </td>
                      )}
                      {cohortBasis && (
                        <td
                          title={`期内欠交发生 ${fmt(p.backorder_created_units ?? 0, 1)} 件 · 补交完成 ${fmt(
                            p.backorder_fulfilled_units ?? 0,
                            1,
                          )} 件 · 期末未清 ${fmt(p.backorder_end_units ?? 0, 1)} 件 · 队列入样需求 ${fmt(
                            p.backorder_cohort_demand_units ?? 0,
                            1,
                          )} 笔`}
                        >
                          {(p.backorder_created_units ?? 0) <= 0
                            ? '无欠交（无需补交）'
                            : p.backorder_clear_rate_pct === null ||
                                p.backorder_clear_rate_pct === undefined
                              ? '—'
                              : pct(p.backorder_clear_rate_pct)}
                        </td>
                      )}
                      <td>
                        {p.bottleneck_label ?? '—'}（{pct(p.bottleneck_util_pct)}）
                      </td>
                      <td>{p.conwip_active_max_units === null ? '—' : fmt(p.conwip_active_max_units, 1)}</td>
                      <td>{p.conwip_blocked_starts === null ? '—' : fmt(p.conwip_blocked_starts, 1)}</td>
                      <td>
                        <span className={status.cls} title={status.title}>
                          {status.text}
                        </span>
                        {p.backorder_incomplete && (
                          <span
                            className="vsm-badge badge-warn"
                            style={{ marginLeft: 4 }}
                            title="欠交完成率低于门槛：不进推荐区间，也不作为推荐上界的下一档"
                          >
                            欠交未清
                          </span>
                        )}
                        {p.backorder_cohort_insufficient && (
                          <span
                            className="vsm-badge badge-warn"
                            style={{ marginLeft: 4 }}
                            title="当前统计窗口与宽限期组合下队列入样为 0 笔，证据不足：不判达标"
                          >
                            证据不足
                          </span>
                        )}
                        {p.sustained_capacity_warning && (
                          <span
                            className="vsm-badge badge-warn"
                            style={{ marginLeft: 4 }}
                            title={
                              p.reject_reason ??
                              '窗口内看似达标，但成品库存净消耗、稳态产能不足，长期无法持续满足交付目标'
                            }
                          >
                            稳态产能不足
                          </span>
                        )}
                        {/* 整改 C2（R2-02）：逐点实际可持续供给不足的短期达标点，单独给出「短期耗库 / 不可持续」徽标，
                            悬浮显示后端给出的未通过原因（含未舍入原始率与分子分母） */}
                        {p.sustained_capacity_warning &&
                          (p.fg_net_drawdown_units ?? 0) > 0 && (
                            <span
                              className="vsm-badge badge-warn"
                              style={{ marginLeft: 4 }}
                              title={
                                p.reject_reason ??
                                '该上限下实测吞吐低于目标所需供给，靠期初成品库存净消耗维持短期交付'
                              }
                            >
                              短期耗库
                            </span>
                          )}
                        {p.sustained_capacity_warning &&
                          (p.fg_net_drawdown_units ?? 0) <= 0 && (
                            <span
                              className="vsm-badge badge-warn"
                              style={{ marginLeft: 4 }}
                              title={
                                p.reject_reason ??
                                '该上限下实测供给无法长期持续满足交付目标'
                              }
                            >
                              不可持续
                            </span>
                          )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {result.bottleneck_shifts.length > 0 && (
            <div style={{ marginTop: 8 }}>
              <strong>瓶颈迁移：</strong>
              <ul style={{ margin: '2px 0 0 18px', padding: 0 }}>
                {result.bottleneck_shifts.map((shift, idx) => (
                  <li key={idx}>{shift}</li>
                ))}
              </ul>
            </div>
          )}

          {result.notes.length > 0 && (
            <div style={{ marginTop: 8 }}>
              <strong>口径提示：</strong>
              <ul style={{ margin: '2px 0 0 18px', padding: 0 }}>
                {result.notes.map((note, idx) => (
                  <li key={idx}>{syncRateUnit(note)}</li>
                ))}
              </ul>
            </div>
          )}

          {rec.target_achievable && rec.wip_cap_low !== null && (
            <div style={{ marginTop: 10 }}>
              <strong>基于建议上限创建未来状态方案</strong>
              <div
                style={{
                  display: 'flex',
                  gap: 10,
                  flexWrap: 'wrap',
                  alignItems: 'flex-end',
                  marginTop: 6,
                }}
              >
                <label className="sim-field">
                  <span>新方案名称</span>
                  <input
                    className="text-input"
                    value={applyName}
                    onChange={(e) => setApplyName(e.target.value)}
                  />
                </label>
                <label className="sim-field" style={{ minWidth: 260 }}>
                  <span>改善说明（可选）</span>
                  <input
                    className="text-input"
                    placeholder="留空则按建议上限自动生成说明"
                    value={applyDesc}
                    onChange={(e) => setApplyDesc(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={applying}
                  onClick={() => void handleApply()}
                  title="克隆当前方案，并把推荐上限写入方案描述与制造边界内看板/缓冲的建议属性"
                >
                  <Sparkles size={13} />{' '}
                  {applying ? '正在创建…' : `按上限 ${rec.wip_cap_low} 件创建方案`}
                </button>
              </div>
              {applyError && <div className="deviation-banner is-high">{applyError}</div>}
              {appliedName && (
                <p className="muted-note" style={{ maxWidth: 'none' }}>
                  已创建方案「{appliedName}」（未自动切换，可在方案管理中打开）；推荐上限已写入方案描述与
                  制造边界内看板/缓冲的建议属性，源方案未改动。
                </p>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
