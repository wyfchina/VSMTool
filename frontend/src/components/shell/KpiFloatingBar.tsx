import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';

export function KpiFloatingBar() {
  const kpis = useVsmStore((s) => s.kpis);
  const loading = useVsmStore((s) => s.loading);
  const nodeCount = useVsmStore((s) => s.nodes.length);
  const toggleDiagnostics = useUiStore((s) => s.toggleDiagnostics);

  if (loading || (!kpis && nodeCount > 0)) {
    return (
      <div className="kpi-floating-bar" aria-label="KPI 加载中">
        <div className="kpi-cards-v2">
          {[0, 1, 2, 3].map((idx) => (
            <div key={idx} className="kpi-card-v2 kpi-skeleton-card">
              <div className="vsm-skeleton" style={{ width: 68, height: 12 }} />
              <div className="vsm-skeleton" style={{ width: 104, height: 22, marginTop: 4 }} />
            </div>
          ))}
        </div>
        <div className="diag-trigger-btn kpi-skeleton-diag">
          <div className="vsm-skeleton" style={{ width: 64, height: 18 }} />
        </div>
      </div>
    );
  }

  if (!kpis) return null;

  const criticalStream = kpis.stream_timelines?.find((s) => s.is_critical);
  const bottleneckMetric = kpis.process_metrics.find((m) => m.node_id === kpis.bottleneck_node_id);
  const bottleneckLoadPct =
    bottleneckMetric?.load_ratio_pct ??
    (kpis.takt_time_sec > 0 ? (kpis.bottleneck_effective_ct_sec / kpis.takt_time_sec) * 100 : 0);

  const loadStateClass =
    bottleneckLoadPct > 100 ? 'is-bad' : bottleneckLoadPct >= 85 ? 'is-warn' : 'is-ok';

  const warningCount = kpis.warnings?.length ?? 0;
  const deviationCount = kpis.formula_deviations?.length ?? 0;
  const estimateFlag = (kpis.data_source_summary?.estimate_ratio_pct ?? 0) >= 50 ? 1 : 0;
  const issueCount = warningCount + deviationCount + estimateFlag;

  // #32：顶层客户节拍实际采用的日有效工时与来源（客户节点绑定班次日历时优先该日历）
  const taktAvailSec = kpis.takt_available_sec_per_day ?? kpis.available_time_sec_per_day;
  const taktFromCalendar = (kpis.takt_basis ?? 'alternative_default') !== 'alternative_default';
  const taktBasisLabel = taktFromCalendar ? '客户节点日历' : '方案默认';
  const taktTitle = taktFromCalendar
    ? `顶层节拍按客户节点绑定的班次日历计算（日有效工时 ${taktAvailSec.toLocaleString()} 秒/天）；方案默认工时为 ${kpis.available_time_sec_per_day.toLocaleString()} 秒/天`
    : `顶层节拍按方案默认工时计算（日有效工时 ${taktAvailSec.toLocaleString()} 秒/天）`;

  return (
    <div className="kpi-floating-bar">
      <div className="kpi-cards-v2">
        <div className="kpi-card-v2">
          <div className="kpi-card-label">客户节拍 Takt</div>
          <div className="kpi-card-val-row">
            <span className="kpi-card-val">{kpis.takt_time_sec}</span>
            <span className="kpi-card-unit">s</span>
            <span className="kpi-card-sub" title={taktTitle}>
              {kpis.customer_demand_per_day} 件/天 · {taktAvailSec.toLocaleString()} s/天（{taktBasisLabel}）
            </span>
          </div>
        </div>

        <div className="kpi-card-v2">
          <div className="kpi-card-label">总前置期 PLT</div>
          <div className="kpi-card-val-row">
            <span className="kpi-card-val">{kpis.total_lead_time_days.toFixed(2)}</span>
            <span className="kpi-card-unit">天</span>
            <span
              className="kpi-card-sub"
              title={criticalStream?.label ?? '关键路径'}
            >
              {criticalStream ? criticalStream.source_label : '关键路径'}
            </span>
          </div>
        </div>

        <div className="kpi-card-v2">
          <div className="kpi-card-label">增值比 VA%</div>
          <div className="kpi-card-val-row">
            <span className="kpi-card-val">{kpis.va_ratio_pct.toFixed(3)}</span>
            <span className="kpi-card-unit">%</span>
            <span className="kpi-card-sub">VA {kpis.total_va_sec.toFixed(0)} s</span>
          </div>
        </div>

        <div className={`kpi-card-v2 ${loadStateClass}`}>
          <div className="kpi-card-label">瓶颈负荷</div>
          <div className="kpi-card-val-row">
            <span className="kpi-card-val is-status">{bottleneckLoadPct.toFixed(1)}</span>
            <span className="kpi-card-unit">%</span>
            <span className="kpi-card-sub" title={kpis.bottleneck_label ?? '-'}>
              {kpis.bottleneck_label ?? '-'}
            </span>
          </div>
        </div>
      </div>

      <button
        type="button"
        className="diag-trigger-btn"
        onClick={toggleDiagnostics}
        title="查看模型校验、公式偏差与参数来源分布 (D)"
      >
        {issueCount > 0 ? (
          <AlertTriangle size={17} color="#d97706" />
        ) : (
          <CheckCircle2 size={17} color="#10b981" />
        )}
        <span>诊断</span>
        <span className={`diag-badge-count ${issueCount === 0 ? 'is-ok' : ''}`}>
          {issueCount}
        </span>
      </button>
    </div>
  );
}
