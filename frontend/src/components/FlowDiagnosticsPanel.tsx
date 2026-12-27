import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Info,
  LocateFixed,
  RefreshCw,
} from 'lucide-react';
import { api } from '../api/client';
import { useVsmStore } from '../store/useVsmStore';
import { FlowBenchmarkChart } from './FlowBenchmarkChart';
import { WipSweepPanel } from './WipSweepPanel';
import {
  CV0_SOURCE_LABEL,
  CV_A_SOURCE_LABEL,
  VariabilityQueueChart,
  fmtSec,
} from './VariabilityQueueChart';
import type {
  FlowBalanceStatus,
  FlowBoundaryKind,
  FlowDiagnosticFinding,
  FlowDiagnosticsDTO,
  LittlesLawStatus,
} from '../types/vsm';

interface FlowDiagnosticsPanelProps {
  /** 点击诊断卡片上的节点后，由外层切回画布并选中该节点 */
  onLocateNode?: (nodeId: string) => void;
}

const BOUNDARY_OPTIONS: Array<{ id: FlowBoundaryKind; label: string; hint: string }> = [
  {
    id: 'manufacturing',
    label: '制造边界',
    hint: '首道工序入口 → 末端工序出口，不含原料仓与成品仓',
  },
  {
    id: 'delivery',
    label: '交付边界',
    hint: '供应商入库 → 客户发货，含全部缓冲与在机件',
  },
  {
    id: 'custom_range',
    label: '自定义区间',
    hint: '度量起点 → 度量终点之间的子图；未配置度量点时回退到制造边界',
  },
];

const T0_BASIS_LABEL: Record<string, string> = {
  single_path: '单一路径',
  main_path: '并行机主路径',
  critical_path: '关键路径（含合流 / 装配）',
  demand_weighted_mix: '按品种需求加权',
  unavailable: '不可用',
};

const RB_BASIS_LABEL: Record<string, string> = {
  network_max_flow: '边界内网络有效最大流',
  mix_fixed_ratio: '固定品种配比下的满载上限',
  min_fallback: '各工序日产能最小值（含合流 / 装配）',
  unavailable: '不可用',
};

const LITTLES_STATUS: Record<
  LittlesLawStatus,
  { label: string; tone: 'ok' | 'warn' | 'bad' | 'muted'; desc: string }
> = {
  consistent: { label: '一致（稳态）', tone: 'ok', desc: '实测在制品与「全部离界速率 × 流动时间」吻合。' },
  transient_drift: {
    label: '非稳态漂移',
    tone: 'warn',
    desc: '统计窗口内在制品仍在变化，指标尚未收敛到稳态。',
  },
  inconsistent: {
    label: '不一致',
    tone: 'bad',
    desc: '实测在制品与「全部离界速率 × 流动时间」差距较大，流动时间可能存在漏计或口径错位。',
  },
  insufficient_evidence: {
    label: '证据不足',
    tone: 'warn',
    desc: '流动时间样本覆盖率过低，无法判断系统是否处于稳态；实测误差仅供参考。',
  },
  skipped_static: { label: '未检验', tone: 'muted', desc: '当前为静态估算口径，没有仿真实测数据。' },
  skipped_inferred_ct: {
    label: '未检验',
    tone: 'muted',
    desc: '该边界内没有足够的流动时间样本，流动时间由在制品反推，不做独立自检。',
  },
  skipped_legacy_sim: {
    label: '未检验',
    tone: 'muted',
    desc: '历史仿真结果不含在机件与窗口快照，无法在统一边界下检验。',
  },
  skipped_incompatible_units: {
    label: '未检验',
    tone: 'muted',
    desc: '边界内含装配合流或 BOM 配比不等于 1，投入与产出单位不同，无法整体检验。',
  },
};

const BALANCE_STATUS: Record<
  FlowBalanceStatus,
  { label: string; tone: 'ok' | 'warn' | 'bad' | 'muted' }
> = {
  balanced: { label: '守恒', tone: 'ok' },
  imbalanced: { label: '不守恒', tone: 'bad' },
  skipped_static: { label: '未检验', tone: 'muted' },
  skipped_legacy_sim: { label: '未检验', tone: 'muted' },
  skipped_incompatible_units: { label: '未检验', tone: 'muted' },
  skipped_no_data: { label: '未检验', tone: 'muted' },
};

const SEVERITY_META: Record<
  FlowDiagnosticFinding['severity'],
  { label: string; tone: 'high' | 'warning' | 'info' }
> = {
  high: { label: '严重', tone: 'high' },
  warning: { label: '关注', tone: 'warning' },
  info: { label: '提示', tone: 'info' },
};

function fmt(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return v.toFixed(digits);
}

function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  return `${v.toFixed(digits)}%`;
}

/** 流动时间按量级自动选择单位：秒 → 分钟 → 小时 → 天（1 天 = 每日可用工时），避免短节拍被显示成 0 */
function fmtDuration(days: number | null | undefined, availSec: number): string {
  if (days === null || days === undefined || !Number.isFinite(days)) return '暂无数据';
  const sec = days * availSec;
  if (sec <= 0) return '0 秒';
  if (sec < 60) return `${sec.toFixed(1)} 秒`;
  if (sec < 3600) return `${(sec / 60).toFixed(1)} 分钟`;
  if (sec < availSec) return `${(sec / 3600).toFixed(2)} 小时`;
  return `${days.toFixed(2)} 天`;
}

function requestKeyOf(
  altId: string | null,
  boundary: FlowBoundaryKind,
  subrange: { start: string; end: string } | null,
): string {
  return `${altId ?? ''}|${boundary}|${subrange?.start ?? ''}|${subrange?.end ?? ''}`;
}

export function FlowDiagnosticsPanel({ onLocateNode }: FlowDiagnosticsPanelProps) {
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const nodes = useVsmStore((s) => s.nodes);
  const altId = currentAlternative?.id ?? null;

  const [boundary, setBoundary] = useState<FlowBoundaryKind>('manufacturing');
  const [subrange, setSubrange] = useState<{ start: string; end: string } | null>(null);
  const [unit, setUnit] = useState<'day' | 'hour'>('day');
  const [result, setResult] = useState<{ key: string; data: FlowDiagnosticsDTO } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showTech, setShowTech] = useState(false);
  const [reloadSeq, setReloadSeq] = useState(0);

  const currentKey = requestKeyOf(altId, boundary, subrange);
  // 只展示与当前「方案 + 边界 + 子段」匹配的请求结果，避免切换后残留上一份数据
  const data = result && result.key === currentKey ? result.data : null;

  // 切换方案时回到默认边界
  useEffect(() => {
    setBoundary('manufacturing');
    setSubrange(null);
  }, [altId]);

  useEffect(() => {
    if (!altId) {
      setResult(null);
      return;
    }
    const key = requestKeyOf(altId, boundary, subrange);
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .fetchFlowDiagnostics(altId, {
        boundary,
        subrange_start_id: subrange?.start ?? null,
        subrange_end_id: subrange?.end ?? null,
      })
      .then((res) => {
        if (!cancelled) setResult({ key, data: res });
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          // 请求失败时清空结果，不让旧口径数据继续留在界面上
          setResult(null);
          setError(err instanceof Error ? err.message : '流动诊断计算失败');
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [altId, boundary, subrange, reloadSeq]);

  const labelById = useMemo(() => {
    const map = new Map<string, string>();
    for (const node of nodes) {
      const label = (node.data as { label?: string } | undefined)?.label;
      map.set(node.id, label && label.trim() ? label : node.id);
    }
    return map;
  }, [nodes]);

  if (!currentAlternative) {
    return <div className="empty-box">请先选择或创建一个方案。</div>;
  }

  // T1.10：所有「件/天 ↔ 件/小时」与流动时间换算统一使用后端给出的本次有效工作时间
  // （仿真覆盖工时 > 快照覆盖工时 > 画布可用工时），不再自行取画布可用工时
  const canvasAvailSec = currentAlternative.available_time_sec_per_day || 28800;
  const availSec = data?.effective_available_time_sec_per_day ?? canvasAvailSec;
  const hoursPerDay = Math.max(1e-6, availSec / 3600);
  const rate = (v: number | null | undefined) => {
    if (v === null || v === undefined || !Number.isFinite(v)) return '—';
    return unit === 'day' ? v.toFixed(1) : (v / hoursPerDay).toFixed(2);
  };
  const rateUnit = unit === 'day' ? '件/天' : '件/小时';
  const duration = (v: number | null | undefined) => fmtDuration(v, availSec);

  const core = data?.core;
  const littles = data?.littles_law;
  const littlesMeta = littles ? LITTLES_STATUS[littles.status] : null;
  const balance = data?.flow_balance ?? null;
  const balanceMeta = balance ? BALANCE_STATUS[balance.status] : null;
  const benchmark = data?.benchmark_at_current_wip ?? null;
  const applicability = data?.applicability;
  // 旧口径历史结果只读展示：不参与基准比较，也不参与依赖仿真工序统计的动态诊断
  const isLegacy = core?.in_process_basis === 'legacy';
  // V1.2 T2.1：当前实际点按口径择一绘制（后端不同时返回静态与仿真两套实际值）
  const actualPoint = core
    ? { wip: core.wip_units, thPerDay: core.th_per_day, ctDays: core.ct_days }
    : null;
  const staticPoint = data?.data_source_mode === 'static_estimate' ? actualPoint : null;
  const simPoint = data?.data_source_mode === 'simulation' ? actualPoint : null;

  const handleLocate = (nodeId: string) => {
    useVsmStore.getState().setSelectedNode(nodeId);
    onLocateNode?.(nodeId);
  };

  return (
    <div className="analytics-panel">
      {/* 顶部：计量边界与单位切换 */}
      <div className="card-block">
        <div className="card-header">
          <h3>流动诊断</h3>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            {BOUNDARY_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className={`tab-btn ${boundary === opt.id ? 'is-active' : ''}`}
                title={opt.hint}
                onClick={() => {
                  setBoundary(opt.id);
                  if (opt.id !== 'custom_range') setSubrange(null);
                }}
              >
                {opt.label}
              </button>
            ))}
            <span style={{ width: 8 }} />
            <button
              type="button"
              className={`tab-btn ${unit === 'day' ? 'is-active' : ''}`}
              onClick={() => setUnit('day')}
            >
              件/天
            </button>
            <button
              type="button"
              className={`tab-btn ${unit === 'hour' ? 'is-active' : ''}`}
              onClick={() => setUnit('hour')}
            >
              件/小时
            </button>
            <button
              type="button"
              className="btn-secondary"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '6px 10px' }}
              onClick={() => setReloadSeq((n) => n + 1)}
              disabled={loading}
              title="按当前画布重新计算"
            >
              <RefreshCw size={13} />
              重新计算
            </button>
          </div>
        </div>
        <p className="muted-note" style={{ maxWidth: 'none' }}>
          在选定计量边界内，按「缓冲排队 + 在机件」同一口径比较在制品、流动时间与吞吐，
          并与由原始流程时间（T₀）和瓶颈有效产能上限推导出的理想临界在制品（W₀）对照。
        </p>

        {data && (
          <div className="snapshot-bar">
            <span className="vsm-badge badge-muted">{data.boundary_label}</span>
            <span
              className={`vsm-badge ${
                data.data_source_mode === 'simulation' ? 'badge-muted' : 'badge-warn'
              }`}
            >
              {data.data_source_mode === 'simulation'
                ? '仿真实测口径'
                : data.static_basis === 'current_unverified'
                  ? '静态估算口径（历史仿真输入未核验，未参与本次计算）'
                  : data.simulation_run_id && data.boundary_fallback_reason
                    ? '静态估算口径（当前区间暂无匹配的仿真结果）'
                    : '静态估算口径（尚无仿真记录）'}
            </span>
            <span className="snapshot-bar-meta">计量单位：{data.unit_basis_note}</span>
            <span className="snapshot-bar-meta">
              每日有效工作时间：{hoursPerDay.toFixed(2)} 小时
              {Math.abs(availSec - canvasAvailSec) > 1 ? '（与画布设置不同）' : ''}
            </span>
            {data.static_basis !== 'current' && (
              <span className="vsm-badge badge-warn">
                {data.static_basis === 'snapshot'
                  ? '静态基准：按该次仿真的输入快照'
                  : data.static_basis === 'fingerprint_matched'
                    ? '静态基准：与仿真输入指纹一致'
                    : '静态基准：按当前画布（未核验）'}
              </span>
            )}
            {subrange && (
              <button
                type="button"
                className="btn-secondary snapshot-bar-btn"
                onClick={() => {
                  setSubrange(null);
                  setBoundary('manufacturing');
                }}
              >
                退出子段
              </button>
            )}
          </div>
        )}
      </div>

      {/* 口径回退 / 旧图谱 / 适用性提示 */}
      {data?.boundary_fallback_reason && (
        <div className="deviation-banner is-warning">
          <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          {data.boundary_fallback_reason}
        </div>
      )}
      {data?.simulation_graph_changed && (
        <div className="deviation-banner is-warning">
          <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          关联的仿真结果基于修改前的图谱，与当前画布不一致；建议重新运行仿真后再对照。
        </div>
      )}
      {data && data.input_changed_reasons.length > 0 && (
        <div className="deviation-banner is-warning">
          <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          <strong>静态基准按该次仿真的输入快照计算，与当前画布已不一致：</strong>
          <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
            {data.input_changed_reasons.map((reason, idx) => (
              <li key={idx}>{reason}</li>
            ))}
          </ul>
        </div>
      )}
      {data?.data_source_note && data.input_changed_reasons.length === 0 && (
        <div className="deviation-banner is-info">
          <Info size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          {data.data_source_note}
        </div>
      )}
      {core?.static_estimate_note && (
        <div className="deviation-banner is-info">
          <Info size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          当前为静态估算口径：在机件与流动时间按当前画布参数推算，未经仿真实测，仅供参考；具体推算方式见下方「查看技术细节」。
        </div>
      )}
      {data?.data_source_mode === 'simulation' && (
        <div className="muted-note" style={{ maxWidth: 'none' }}>
          统计窗口说明：本页指标按半开窗口［预热结束，仿真结束）计数，结束时刻的事件不计入；
          仿真结果页的历史字段仍按旧窗口统计，同一次仿真出现小幅差异属正常，新结果逐步统一口径，历史结果保留原始口径。
        </div>
      )}
      {core?.in_process_basis === 'legacy' && (
        <div className="deviation-banner is-warning">
          <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          该历史仿真结果按旧统计口径生成（在机件与统计窗口不完整），只作历史展示：未作为新口径结果复用，
          不参与当前基准比较与动态诊断；请重新运行仿真后再做守恒与利特尔检验。
        </div>
      )}
      {applicability && applicability.level !== 'high' && (
        <div className={`deviation-banner ${applicability.level === 'restricted' ? 'is-high' : 'is-info'}`}>
          <Info size={14} style={{ verticalAlign: '-2px', marginRight: 4 }} />
          <strong>
            {applicability.level === 'restricted'
              ? '当前拓扑不适合套用单品种串联基准，基准对照已收起。'
              : '当前条件只作参考，基准对照不代表承诺值。'}
          </strong>
          {applicability.reasons.length > 0 && (
            <ul style={{ margin: '6px 0 0 18px', padding: 0 }}>
              {applicability.reasons.map((reason, idx) => (
                <li key={idx}>{reason}</li>
              ))}
            </ul>
          )}
          {applicability.suggested_subrange && applicability.suggested_subrange.length >= 2 ? (
            <div style={{ marginTop: 8 }}>
              <button
                type="button"
                className="btn-secondary snapshot-bar-btn"
                onClick={() => {
                  setSubrange({
                    start: applicability.suggested_subrange![0],
                    end: applicability.suggested_subrange![1],
                  });
                  setBoundary('custom_range');
                }}
              >
                改用建议的串联子段
              </button>
              <div className="muted-note" style={{ marginTop: 4 }}>
                该子段已按真实子边界复核为可用（不再受限），切换后可直接查看三基准曲线。
              </div>
            </div>
          ) : (
            applicability.level === 'restricted' && (
              <div className="muted-note" style={{ marginTop: 8 }}>
                本图不存在可直接套用单品种串联基准的子段（候选子段经复核后仍受限），因此不提供切换按钮；
                请改用离散仿真或 WIP 控投实验评估该拓扑。
              </div>
            )
          )}
        </div>
      )}
      {error && <div className="deviation-banner is-high">{error}</div>}

      {loading && !data && (
        <div className="panel-skeleton-shell">
          <div className="vsm-skeleton" style={{ width: '32%', height: 22 }} />
          <div className="vsm-skeleton" style={{ width: '100%', height: 180 }} />
          <div className="vsm-skeleton" style={{ width: '100%', height: 220 }} />
        </div>
      )}

      {data && core && (
        <>
          {/* 核心 6 指标 */}
          <div className="sim-kpi-row">
            <div className="card-block sim-stat-card">
              <span>实际吞吐量 / 有效产出</span>
              <strong>
                {rate(core.th_per_day)} <small>{rateUnit}</small>
              </strong>
              <small>
                {core.boundary_demand_per_day != null &&
                Math.abs(core.boundary_demand_per_day - core.customer_demand_per_day) > 1e-6
                  ? `本边界需求 ${rate(core.boundary_demand_per_day)} ${rateUnit}（成品需求 ${rate(core.customer_demand_per_day)}）`
                  : `客户需求 ${rate(core.customer_demand_per_day)} ${rateUnit}`}{' '}
                · 达到瓶颈上限 {pct(core.th_to_rb_ratio * 100)}
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>平均在制品</span>
              <strong>
                {fmt(core.wip_units, 1)} <small>件</small>
              </strong>
              <small>
                缓冲排队 {fmt(core.wip_buffer_units, 1)} + 在机{' '}
                {core.wip_in_process_units === null
                  ? '暂无数据'
                  : `${fmt(core.wip_in_process_units, 1)} 件`}
                {core.in_process_basis === 'static_estimate' ? '（静态估算）' : ''}
                {core.in_process_basis === 'unavailable' ? '（复杂网络，未估算）' : ''}
                {core.in_process_basis === 'legacy' ? '（旧口径未统计）' : ''}
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>平均流动时间</span>
              <strong>{duration(core.ct_days)}</strong>
              <small>P95 {duration(core.ct_p95_days)}</small>
            </div>
            <div className="card-block sim-stat-card">
              <span>瓶颈有效产能上限</span>
              <strong>
                {rate(core.rb_per_day)} <small>{rateUnit}</small>
              </strong>
              <small>瓶颈：{core.bottleneck_label ?? '—'}</small>
            </div>
            <div className="card-block sim-stat-card">
              <span>原始流程时间（T₀）</span>
              <strong>{duration(core.t0_eff_days)}</strong>
              <small>
                净加工 {duration(core.t0_net_days)} · {T0_BASIS_LABEL[core.t0_basis] ?? '—'}
              </small>
            </div>
            <div className="card-block sim-stat-card">
              <span>理想临界在制品（W₀）</span>
              <strong>
                {fmt(core.w0_units, 1)} <small>件</small>
              </strong>
              <small>
                当前为临界值的 {fmt(core.wip_to_w0_ratio, 2)} 倍
                {core.ct_to_t0_ratio === null
                  ? ''
                  : ` · 流动时间为 T₀ 的 ${fmt(core.ct_to_t0_ratio, 2)} 倍`}
              </small>
            </div>
          </div>

          {/* 流量守恒检验：先于利特尔检验，守恒不成立时以守恒结论为准 */}
          {balance && balanceMeta && (
            <div className="card-block">
              <div className="card-header">
                <h3>流量守恒检验</h3>
                <span
                  className={
                    balanceMeta.tone === 'ok'
                      ? 'pill-ok'
                      : balanceMeta.tone === 'bad'
                        ? 'pill-danger'
                        : 'vsm-badge badge-muted'
                  }
                >
                  {balanceMeta.label}
                </span>
              </div>
              <p className="muted-note" style={{ maxWidth: 'none' }}>
                {balance.explanation}
              </p>
              {balance.status === 'balanced' && (
                <p className="muted-note" style={{ maxWidth: 'none', marginTop: 4 }}>
                  合格品吞吐 {rate(balance.good_throughput_per_day)} {rateUnit} · 报废流出{' '}
                  {rate(balance.scrap_out_per_day)} {rateUnit} · 全部离界{' '}
                  {rate(balance.outflow_per_day)} {rateUnit}
                </p>
              )}
            </div>
          )}

          {/* 利特尔法则自检 */}
          {littles && littlesMeta && (
            <div className="card-block">
              <div className="card-header">
                <h3>利特尔法则自检</h3>
                <span
                  className={
                    littlesMeta.tone === 'ok'
                      ? 'pill-ok'
                      : littlesMeta.tone === 'bad'
                        ? 'pill-danger'
                        : 'vsm-badge badge-muted'
                  }
                >
                  {littlesMeta.label}
                </span>
              </div>
              <p className="muted-note" style={{ maxWidth: 'none' }}>
                {littles.explanation || littlesMeta.desc}
              </p>
              {littles.ct_sample_coverage !== null && (
                <p className="muted-note" style={{ maxWidth: 'none', marginTop: 4 }}>
                  流动时间样本覆盖率 {(littles.ct_sample_coverage * 100).toFixed(1)}% · 证据质量：
                  {littles.evidence_quality === 'sufficient'
                    ? '充分'
                    : littles.evidence_quality === 'limited'
                      ? '有限（结论仅供参考）'
                      : '无有效样本'}
                  {littles.conclusion_reliable ? '' : ' · 本次不给出稳态结论'}
                </p>
              )}
            </div>
          )}

          {/* 当前在制品对标三基准 */}
          <div className="card-block">
            <div className="card-header">
              <h3>当前在制品对标三基准</h3>
              {benchmark && (
                <span
                  className={
                    benchmark.position_level === 'better'
                      ? 'pill-ok'
                      : benchmark.position_level === 'worse'
                        ? 'pill-danger'
                        : 'vsm-badge badge-muted'
                  }
                >
                  {benchmark.position_label}
                </span>
              )}
            </div>
            {!benchmark ? (
              <p className="muted-note" style={{ maxWidth: 'none' }}>
                {isLegacy
                  ? '该历史仿真结果按旧统计口径生成，只作历史展示，不参与当前基准比较；请重新运行仿真后再对标三基准。'
                  : '当前拓扑或条件不适合套用单品种串联基准，暂不提供基准对照；请参考上方提示改用建议的串联子段。'}
              </p>
            ) : (
              <>
                <div className="table-scroll">
                  <table className="data-table">
                  <thead>
                    <tr>
                      <th>基准（同一在制品 {fmt(benchmark.wip_units, 1)} 件）</th>
                      <th>吞吐（{rateUnit}）</th>
                      <th>流动时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>理想基准（零波动）</td>
                      <td>{rate(benchmark.th_best_per_day)}</td>
                      <td>{duration(benchmark.ct_best_days)}</td>
                    </tr>
                    <tr>
                      <td>一般随机参考</td>
                      <td>{rate(benchmark.th_pwc_per_day)}</td>
                      <td>{duration(benchmark.ct_pwc_days)}</td>
                    </tr>
                    <tr>
                      <td>最差基准（全部阻塞）</td>
                      <td>{rate(benchmark.th_worst_per_day)}</td>
                      <td>{duration(benchmark.ct_worst_days)}</td>
                    </tr>
                    <tr className={benchmark.position_level === 'worse' ? 'row-danger' : undefined}>
                      <td>
                        <strong>当前实际</strong>
                      </td>
                      <td>
                        <strong>{rate(core.th_per_day)}</strong>
                      </td>
                      <td>
                        <strong>{duration(core.ct_days)}</strong>
                      </td>
                    </tr>
                  </tbody>
                  </table>
                </div>
                {littles &&
                  (littles.status === 'transient_drift' ||
                    littles.status === 'inconsistent' ||
                    littles.status === 'insufficient_evidence') && (
                    <p className="muted-note" style={{ maxWidth: 'none', marginTop: 8 }}>
                      {littles.status === 'insufficient_evidence'
                        ? '流动时间样本覆盖不足，无法判断是否收敛到稳态；基准对照只反映窗口内的瞬时表现，不作为承诺值。'
                        : '当前统计窗口尚未收敛到稳态，基准对照只反映窗口内的瞬时表现，不作为承诺值。'}
                    </p>
                  )}
              </>
            )}
          </div>

          {/* 三基准曲线（V1.2 T2.1）：TH / CT 随在制品变化 */}
          <div className="card-block">
            <div className="card-header">
              <h3>三基准曲线</h3>
              <span className="vsm-badge badge-muted">
                {data.curves.length > 0 ? `${data.curves.length} 个采样点` : '不适用'}
              </span>
            </div>
            <FlowBenchmarkChart
              curves={data.curves}
              staticPoint={staticPoint}
              simPoint={simPoint}
              demandPerDay={core.customer_demand_per_day}
              w0={core.w0_units}
              availSec={availSec}
              unit={unit}
            />
          </div>

          {/* WIP 控投实验（V1.3 T3.3）：CONWIP 上限扫描与三基准曲线同图对照 */}
          <div className="card-block">
            <div className="card-header">
              <h3>WIP 控投实验（CONWIP 扫描）</h3>
              <span className="vsm-badge badge-muted">制造边界</span>
            </div>
            <WipSweepPanel
              curves={data.curves}
              actualPoint={actualPoint}
              actualLabel={
                data.data_source_mode === 'simulation'
                  ? '当前实际（仿真实测）'
                  : '当前实际（静态估算）'
              }
              demandPerDay={core.customer_demand_per_day}
              w0={core.w0_units}
              availSec={availSec}
              unit={unit}
              boundaryIsManufacturing={data.boundary === 'manufacturing'}
            />
          </div>

          {/* 波动性与排队估算（V1.2 T2.2） */}
          <div className="card-block">
            <div className="card-header">
              <h3>波动性与排队估算</h3>
              <span className="vsm-badge badge-muted">{data.process_variability.length} 道工序</span>
            </div>
            <VariabilityQueueChart
              rows={data.process_variability}
              sensitivity={data.utilization_sensitivity}
            />
            {data.process_variability.length > 0 && (
              <div className="table-scroll" style={{ marginTop: 8 }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>工序</th>
                      <th>利用率</th>
                      <th>CV₀（来源）</th>
                      <th>CV_e</th>
                      <th>CV_a（来源）</th>
                      <th>估算排队</th>
                      <th>排队占比</th>
                      <th>实测 CV_a / CV_e / CV_d</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.process_variability.map((row) => (
                      <tr key={row.node_id} className={row.queue_unstable ? 'row-danger' : undefined}>
                        <td>
                          <button
                            type="button"
                            className="btn-secondary snapshot-bar-btn"
                            onClick={() => handleLocate(row.node_id)}
                            title="在画布中选中该节点"
                          >
                            <LocateFixed size={12} />
                            {row.label}
                          </button>
                          <span className="text-muted">（{row.machines} 台）</span>
                        </td>
                        <td>{pct(row.utilization_pct)}</td>
                        <td>
                          {row.cv0.toFixed(3)}
                          <span className="text-muted">
                            （{CV0_SOURCE_LABEL[row.cv0_source] ?? row.cv0_source}
                            {row.cv0_sample_count ? `，${row.cv0_sample_count} 个样本` : ''}）
                          </span>
                        </td>
                        <td
                          title={`方差构成：纯加工 ${(row.cv_e_breakdown?.cv0_sq ?? 0).toFixed(4)} · 故障 ${(
                            row.cv_e_breakdown?.breakdown_sq ?? 0
                          ).toFixed(4)} · 换型 ${(row.cv_e_breakdown?.changeover_sq ?? 0).toFixed(4)}`}
                        >
                          {row.cv_e.toFixed(3)}
                        </td>
                        <td>
                          {row.cv_a.toFixed(3)}
                          <span className="text-muted">
                            （{CV_A_SOURCE_LABEL[row.cv_a_source] ?? row.cv_a_source}）
                          </span>
                        </td>
                        <td>{row.queue_unstable ? '发散（利用率 ≥ 99%）' : fmtSec(row.estimated_queue_sec)}</td>
                        <td>{row.queue_unstable ? '—' : pct(row.queue_share_pct)}</td>
                        <td>
                          {row.sim_cv_a === null && row.sim_cv_e === null && row.sim_cv_d === null
                            ? '—'
                            : `${row.sim_cv_a === null ? '—' : row.sim_cv_a.toFixed(3)} / ${
                                row.sim_cv_e === null ? '—' : row.sim_cv_e.toFixed(3)
                              } / ${row.sim_cv_d === null ? '—' : row.sim_cv_d.toFixed(3)}`}
                          {row.sim_batch_size_mean != null && row.sim_batch_size_mean > 1 && (
                            <div
                              className="text-muted"
                              title="同一时刻到达的件归为一批：批内不产生零间隔，按件 CV_a 会被放大；排队估算仍按按件口径"
                            >
                              按批到货：均批 {row.sim_batch_size_mean.toFixed(1)} 件 · 按批次 CV_a{' '}
                              {row.sim_cv_a_batch == null ? '—' : row.sim_cv_a_batch.toFixed(3)}
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="muted-note" style={{ maxWidth: 'none', marginTop: 8 }}>
              排队估算采用多机台稳态近似，仅在利用率低于 99% 时给出；完整表达式与符号说明见下方「查看技术细节」。
              净加工波动优先取现场秒表样本（至少 3 个有效正样本），其次节点手工指定，最后取仿真配置或默认 0.10。
              按批到货时按件到达波动会被批内零间隔放大：表格同时给出按批次到达波动与平均批大小供对照，排队估算仍按按件口径。
            </p>
          </div>

          {/* 自动诊断 */}
          <div className="card-block">
            <div className="card-header">
              <h3>自动诊断（{data.findings.length}）</h3>
            </div>
            {isLegacy && (
              <p className="muted-note" style={{ maxWidth: 'none', marginBottom: 8 }}>
                该历史仿真结果按旧统计口径生成：瓶颈、过量投料、阻塞与饥饿等依赖仿真工序统计的动态诊断已停用，
                此处只保留基于当前画布静态指标的项目。
              </p>
            )}
            {data.findings.length === 0 ? (
              <div className="diag-alert is-ok" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <CheckCircle2 size={15} />
                {isLegacy
                  ? '旧口径历史结果不参与动态诊断，当前没有可给出的诊断项。'
                  : '当前边界内未发现明显的流动异常。'}
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {data.findings.map((f, idx) => {
                  const meta = SEVERITY_META[f.severity] ?? SEVERITY_META.info;
                  return (
                    <div
                      key={`${f.code}-${idx}`}
                      className={`deviation-banner ${
                        meta.tone === 'high' ? 'is-high' : meta.tone === 'info' ? 'is-info' : ''
                      }`}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span
                          className={
                            meta.tone === 'high'
                              ? 'pill-danger'
                              : meta.tone === 'warning'
                                ? 'vsm-badge badge-warn'
                                : 'vsm-badge badge-muted'
                          }
                        >
                          {meta.label}
                        </span>
                        <strong>{f.title}</strong>
                      </div>
                      <div style={{ marginTop: 4 }}>
                        <strong>触发现象：</strong>
                        {f.trigger_phenomenon}
                      </div>
                      <div style={{ marginTop: 2 }}>
                        <strong>诊断判断：</strong>
                        {f.diagnosis_summary}
                      </div>
                      {f.action_checklist.length > 0 && (
                        <div style={{ marginTop: 2 }}>
                          <strong>现场排查建议：</strong>
                          <ul style={{ margin: '2px 0 0 18px', padding: 0 }}>
                            {f.action_checklist.map((item, i) => (
                              <li key={i}>{item}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {f.related_node_ids.length > 0 && (
                        <div style={{ marginTop: 6, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          {f.related_node_ids.map((nodeId) => (
                            <button
                              key={nodeId}
                              type="button"
                              className="btn-secondary snapshot-bar-btn"
                              onClick={() => handleLocate(nodeId)}
                              title="在画布中选中该节点"
                            >
                              <LocateFixed size={12} />
                              {labelById.get(nodeId) ?? nodeId}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 查看技术细节（原始参数与公式） */}
          <div className="card-block">
            <button
              type="button"
              className="link-btn"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}
              onClick={() => setShowTech((v) => !v)}
            >
              {showTech ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              查看技术细节
            </button>
            {showTech && (
              <div className="table-scroll" style={{ marginTop: 8 }}>
                <table className="data-table">
                  <tbody>
                    <tr>
                      <th>原始流程时间口径</th>
                      <td>{T0_BASIS_LABEL[core.t0_basis] ?? core.t0_basis}</td>
                      <th>瓶颈产能口径</th>
                      <td>{RB_BASIS_LABEL[core.rb_basis] ?? core.rb_basis}</td>
                    </tr>
                    <tr>
                      <th>需求约束下可交付量</th>
                      <td>{rate(core.demand_constrained_deliverable_per_day)} {rateUnit}</td>
                      <th>设备理论总产能（不含品种与路径约束）</th>
                      <td>{rate(core.unconstrained_capacity_per_day)} {rateUnit}</td>
                    </tr>
                    <tr>
                      <th>在制品 / 临界在制品</th>
                      <td>{fmt(core.wip_to_w0_ratio, 3)}</td>
                      <th>流动时间 / 原始流程时间</th>
                      <td>{fmt(core.ct_to_t0_ratio, 3)}</td>
                    </tr>
                    <tr>
                      <th>吞吐 / 瓶颈产能上限</th>
                      <td>{fmt(core.th_to_rb_ratio, 3)}</td>
                      <th>计量边界</th>
                      <td>{data.boundary_label}</td>
                    </tr>
                    <tr>
                      <th>本次有效工作时间</th>
                      <td>
                        {hoursPerDay.toFixed(2)} 小时/天（{Math.round(availSec)} 秒）
                        {Math.abs(availSec - canvasAvailSec) > 1
                          ? ` · 画布设置为 ${(canvasAvailSec / 3600).toFixed(2)} 小时/天`
                          : ''}
                      </td>
                      <th>本边界需求（计量单位）</th>
                      <td>
                        {rate(core.boundary_demand_per_day ?? core.customer_demand_per_day)}{' '}
                        {rateUnit}
                      </td>
                    </tr>
                    {core.static_estimate_note && (
                      <tr>
                        <th>静态估算口径说明</th>
                        <td colSpan={3}>{core.static_estimate_note}</td>
                      </tr>
                    )}
                    <tr>
                      <th>统计窗口口径</th>
                      <td colSpan={3}>
                        本页指标按半开窗口［预热结束，仿真结束）计数，结束时刻的事件不计入；
                        仿真结果页的历史字段仍按旧窗口统计，同一次仿真出现小幅差异属正常。
                      </td>
                    </tr>
                    <tr>
                      <th>排队估算表达式</th>
                      <td colSpan={3}>
                        CT_q ≈ ((CV_a² + CV_e²)/2) · u^(√(2(m+1))−1)/(m(1−u)) · t_e
                        （多机台 VUT 稳态近似：CT_q 排队时长，CV_a 到达波动，CV_e 有效加工波动，
                        u 利用率，m 机台数，t_e 有效加工时间；仅在利用率低于 99% 时给出）
                      </td>
                    </tr>
                    <tr>
                      <th>净加工波动取值顺序</th>
                      <td colSpan={3}>
                        CV₀ 有效秒表样本（先过滤 x &gt; 0 且有限，过滤后 ≥ 3 条按样本标准差 ÷ 均值）→
                        节点手工指定 → 仿真配置或默认 0.10
                      </td>
                    </tr>
                    {littles && (
                      <tr>
                        <th>利特尔检验明细</th>
                        <td colSpan={3}>
                          推算在制品 {fmt(littles.expected_wip, 2)} 件 · 实测在制品{' '}
                          {fmt(littles.observed_wip, 2)} 件 · 相对误差 {pct(littles.relative_error_pct)} ·
                          期初 {fmt(littles.wip_window_start, 1)} 件 → 期末{' '}
                          {fmt(littles.wip_window_end, 1)} 件 · 进入 {littles.entries_count ?? '—'} 件 /
                          合格离开 {littles.exits_count ?? '—'} 件 / 报废流出{' '}
                          {littles.scrap_out_count ?? '—'} 件 · 全部离界速率{' '}
                          {rate(littles.outflow_per_day)} {rateUnit} · 流动时间样本覆盖{' '}
                          {littles.ct_sample_coverage === null
                            ? '—'
                            : `${(littles.ct_sample_coverage * 100).toFixed(1)}%`}{' '}
                          · 证据质量{' '}
                          {littles.evidence_quality === 'sufficient'
                            ? '充分'
                            : littles.evidence_quality === 'limited'
                              ? '有限'
                              : '无'}{' '}
                          · 结论{littles.conclusion_reliable ? '可信' : '仅供参考'}
                        </td>
                      </tr>
                    )}
                    {balance && (
                      <tr>
                        <th>流量守恒明细</th>
                        <td colSpan={3}>
                          统计窗口 {fmt(balance.window_days, 2)} 天 · 期初在制品{' '}
                          {fmt(balance.wip_start_units, 2)} 件 + 流入 {balance.entries_count ?? '—'} 件 −
                          合格流出 {balance.exits_good_count ?? '—'} 件 − 报废流出{' '}
                          {balance.scrap_out_count ?? '—'} 件 = 期末在制品{' '}
                          {fmt(balance.wip_end_units, 2)} 件 · 残差 {fmt(balance.residual_units, 3)} 件（
                          {pct(balance.residual_pct, 2)}） · 合格品吞吐{' '}
                          {rate(balance.good_throughput_per_day)} {rateUnit} · 报废流出{' '}
                          {rate(balance.scrap_out_per_day)} {rateUnit} · 全部离界{' '}
                          {rate(balance.outflow_per_day)} {rateUnit} · 合格品平均流动时间{' '}
                          {duration(balance.avg_ct_good_days)}（样本{' '}
                          {balance.ct_sample_good_count ?? '—'} 件）· 报废件平均流动时间{' '}
                          {duration(balance.avg_ct_scrap_days)}（样本{' '}
                          {balance.ct_sample_scrap_count ?? '—'} 件）· 全部离界件平均流动时间{' '}
                          {duration(balance.avg_ct_all_days)}（样本{' '}
                          {balance.ct_sample_all_count ?? '—'} 件）
                        </td>
                      </tr>
                    )}
                    {data.findings.map((f, idx) =>
                      Object.keys(f.evidence ?? {}).length > 0 ? (
                        <tr key={`ev-${idx}`}>
                          <th>{f.title} · 原始依据</th>
                          <td colSpan={3}>
                            {Object.entries(f.evidence)
                              .map(([k, v]) => `${k}=${typeof v === 'number' ? Number(v.toFixed(4)) : String(v)}`)
                              .join('；')}
                          </td>
                        </tr>
                      ) : null,
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
