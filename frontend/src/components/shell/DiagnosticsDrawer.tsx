import { Gauge, X } from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';
import { UNCONSTRAINED_HINT, capacityBasisHint, capacityBasisLabel } from '../../utils/capacityBasis';

interface DiagnosticsDrawerProps {
  /** 打开「流动诊断」模块页 */
  onOpenFlowDiagnostics?: () => void;
}

export function DiagnosticsDrawer({ onOpenFlowDiagnostics }: DiagnosticsDrawerProps) {
  const open = useUiStore((s) => s.diagnosticsOpen);
  const setOpen = useUiStore((s) => s.setDiagnosticsOpen);
  const kpis = useVsmStore((s) => s.kpis);

  if (!open || !kpis) return null;

  const warnings = kpis.warnings ?? [];
  const deviations = kpis.formula_deviations ?? [];
  const ds = kpis.data_source_summary;
  const totalNodes = Math.max(1, ds?.total_nodes ?? 0);
  const sysPct = ds ? (ds.system_export_count / totalNodes) * 100 : 0;
  const stopPct = ds ? (ds.stopwatch_count / totalNodes) * 100 : 0;
  const estPct = ds ? (ds.estimate_count / totalNodes) * 100 : 0;
  const unsetPct = ds ? (ds.unset_count / totalNodes) * 100 : 0;

  return (
    <>
      <div className="diag-mask" onClick={() => setOpen(false)} aria-hidden="true" />
      <aside className="diag-drawer" aria-label="模型诊断抽屉">
        <div className="diag-header">
          <div className="diag-header-title">模型诊断与次要指标</div>
          <button
            type="button"
            className="hdr-icon-btn"
            onClick={() => setOpen(false)}
            aria-label="关闭诊断抽屉"
          >
            <X size={16} />
          </button>
        </div>

        <div className="diag-body">
          {/* 流动诊断入口 */}
          {onOpenFlowDiagnostics && (
            <section>
              <div className="diag-sec-title">流动诊断</div>
              <div className="diag-mini-card" style={{ display: 'block' }}>
                <div className="diag-mini-label">
                  在制品、流动时间与吞吐同口径对照
                </div>
                <p className="muted-note" style={{ maxWidth: 'none', margin: '4px 0 8px' }}>
                  按「缓冲排队 + 在机件」统一口径查看实际流动表现，并与原始流程时间、瓶颈有效产能上限推导出的理想临界在制品对照。
                </p>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '5px 10px' }}
                  onClick={onOpenFlowDiagnostics}
                >
                  <Gauge size={14} />
                  打开流动诊断
                </button>
              </div>
            </section>
          )}

          {/* 次要指标 */}
          <section>
            <div className="diag-sec-title">次要指标</div>
            <div className="diag-mini-grid">
              <div className="diag-mini-card">
                <div className="diag-mini-label">
                  可交付量
                  {capacityBasisLabel(kpis.capacity_basis) && (
                    <span className="vsm-badge badge-muted" title={capacityBasisHint(kpis.capacity_basis)}>
                      {capacityBasisLabel(kpis.capacity_basis)}
                    </span>
                  )}
                </div>
                <div className="diag-mini-val">
                  {kpis.theoretical_daily_capacity} <span>件/天</span>
                </div>
              </div>
              {(kpis.unconstrained_daily_capacity ?? 0) > 0 && (
                <div className="diag-mini-card" title={UNCONSTRAINED_HINT}>
                  <div className="diag-mini-label">设备理论总产能（诊断）</div>
                  <div className="diag-mini-val">
                    {kpis.unconstrained_daily_capacity} <span>件/天</span>
                  </div>
                </div>
              )}
              <div className="diag-mini-card">
                <div className="diag-mini-label">产线平衡率</div>
                <div className="diag-mini-val">{kpis.line_balance_efficiency_pct.toFixed(1)}%</div>
              </div>
              <div className="diag-mini-card">
                <div className="diag-mini-label">总在制品 WIP</div>
                <div className="diag-mini-val">
                  {kpis.total_wip_units} <span>件</span>
                </div>
              </div>
              <div className="diag-mini-card">
                <div className="diag-mini-label">作业总人数</div>
                <div className="diag-mini-val">
                  {kpis.total_operators} <span>人</span>
                </div>
              </div>
            </div>
          </section>

          {/* 模型静态校验 */}
          <section>
            <div className="diag-sec-title">模型校验（{warnings.length}）</div>
            {warnings.length === 0 ? (
              <div className="diag-alert is-ok">静态拓扑与节点基础参数校验通过。</div>
            ) : (
              <div className="diag-alert-list">
                {warnings.map((w, idx) => (
                  <div
                    key={`${w.code}-${idx}`}
                    className={`diag-alert ${w.severity === 'error' ? 'is-error' : ''}`}
                  >
                    <div className="diag-alert-title">{w.message}</div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* 稳态排队与公式偏差 */}
          <section>
            <div className="diag-sec-title">公式偏差提示（{deviations.length}）</div>
            {deviations.length === 0 ? (
              <div className="diag-alert is-ok">
                当前未发现明显高频换型、接近满载或阻塞风险，稳态公式适用。
              </div>
            ) : (
              <div className="diag-alert-list">
                {deviations.map((dev) => (
                  <div key={dev.code} className={`diag-alert is-${dev.severity}`}>
                    <div className="diag-alert-title">{dev.title}</div>
                    <div className="diag-alert-meta">偏差范围：{dev.estimated_bias_range}</div>
                    <div className="diag-alert-meta">依据：{dev.trigger_reason}</div>
                    <div className="diag-alert-meta">建议：{dev.recommendation}</div>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* 参数来源分布 */}
          {ds && ds.total_nodes > 0 && (
            <section>
              <div className="diag-sec-title">参数来源分布（共 {ds.total_nodes} 节点）</div>
              <div className="diag-source-bar">
                {sysPct > 0 && (
                  <div style={{ width: `${sysPct}%`, background: 'var(--color-ok)' }} />
                )}
                {stopPct > 0 && (
                  <div style={{ width: `${stopPct}%`, background: 'var(--color-primary)' }} />
                )}
                {estPct > 0 && (
                  <div style={{ width: `${estPct}%`, background: 'var(--color-warn)' }} />
                )}
                {unsetPct > 0 && (
                  <div style={{ width: `${unsetPct}%`, background: '#cbd5e1' }} />
                )}
              </div>
              <div className="diag-source-legend">
                <span className="diag-dot-row">
                  <i className="diag-dot" style={{ background: 'var(--color-ok)' }} />
                  系统导出 {ds.system_export_count}
                </span>
                <span className="diag-dot-row">
                  <i className="diag-dot" style={{ background: 'var(--color-primary)' }} />
                  秒表实测 {ds.stopwatch_count}
                </span>
                <span className="diag-dot-row">
                  <i className="diag-dot" style={{ background: 'var(--color-warn)' }} />
                  经验估算 {ds.estimate_count}
                </span>
                <span className="diag-dot-row">
                  <i className="diag-dot" style={{ background: '#cbd5e1' }} />
                  未标注 {ds.unset_count}
                </span>
              </div>
            </section>
          )}
        </div>
      </aside>
    </>
  );
}
