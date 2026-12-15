import { useState } from 'react';
import { useVsmStore } from '../store/useVsmStore';

export function TimelineBar() {
  const [mode, setMode] = useState<'auto' | 'streams' | 'single' | 'products'>('auto');
  const kpis = useVsmStore((s) => s.kpis);
  const streamTimelines = kpis?.stream_timelines ?? [];
  if (!kpis || (kpis.timeline_segments.length === 0 && streamTimelines.length === 0)) {
    return null;
  }

  const productTimelines = kpis.product_timelines ?? [];
  const hasMultiStreams = streamTimelines.length >= 2;
  const hasMultiProducts = productTimelines.length >= 2;

  let activeMode: 'streams' | 'single' | 'products';
  if (mode === 'auto') {
    activeMode = hasMultiStreams ? 'streams' : 'single';
  } else if (mode === 'streams' && !hasMultiStreams) {
    activeMode = 'single';
  } else if (mode === 'products' && !hasMultiProducts) {
    activeMode = hasMultiStreams ? 'streams' : 'single';
  } else {
    activeMode = mode;
  }

  const summarySegments =
    kpis.timeline_segments.length > 0
      ? kpis.timeline_segments
      : (streamTimelines[0]?.segments ?? []);

  return (
    <div className="timeline-bar">
      <div className="timeline-summary">
        <div
          className="tl-stat"
          title={
            hasMultiStreams
              ? '存在多条并行/汇合物料流时，总览前置期按最长关键路径计算，不直接相加各供应商路径'
              : undefined
          }
        >
          <span className="tl-label">{hasMultiStreams ? '关键路径 PLT' : '总前置期 PLT'}</span>
          <strong className="tl-val nva">{kpis.total_lead_time_days.toFixed(2)} 天</strong>
        </div>
        <div className="tl-stat">
          <span className="tl-label">总增值 VA</span>
          <strong className="tl-val va">{kpis.total_va_sec.toFixed(1)} 秒</strong>
        </div>
        <div className="tl-stat">
          <span className="tl-label">增值比 VA%</span>
          <strong className="tl-val accent">{kpis.va_ratio_pct.toFixed(3)}%</strong>
        </div>
        <div className="tl-stat" title="静态流动等级 = 总前置期(PLT) / 总增值时间(VA)，越低流动越顺畅">
          <span className="tl-label">静态流动等级</span>
          <strong className="tl-val">{(kpis.static_flow_grade ?? 0).toFixed(1)}</strong>
        </div>
        {hasMultiStreams && (
          <div className="tl-stream-count">共 {streamTimelines.length} 组时序</div>
        )}
        {kpis.measurement_range_label && (
          <div className="tl-stat tl-range-badge" title="仅统计度量起点到度量终点区间内的时间与增值比">
            <span className="tl-label">度量区间</span>
            <strong className="tl-val accent">{kpis.measurement_range_label}</strong>
          </div>
        )}
        {(hasMultiStreams || hasMultiProducts) && (
          <div className="timeline-mode-switch" role="group" aria-label="时间梯展示模式">
            {hasMultiStreams && (
              <>
                <button
                  type="button"
                  className={`tl-mode-btn ${activeMode === 'streams' ? 'is-active' : ''}`}
                  onClick={() => setMode('streams')}
                >
                  多组时序 ({streamTimelines.length})
                </button>
                <button
                  type="button"
                  className={`tl-mode-btn ${activeMode === 'single' ? 'is-active' : ''}`}
                  onClick={() => setMode('single')}
                >
                  仅关键路径
                </button>
              </>
            )}
            {!hasMultiStreams && hasMultiProducts && (
              <button
                type="button"
                className={`tl-mode-btn ${activeMode === 'single' ? 'is-active' : ''}`}
                onClick={() => setMode('single')}
              >
                单条汇总
              </button>
            )}
            {hasMultiProducts && (
              <button
                type="button"
                className={`tl-mode-btn ${activeMode === 'products' ? 'is-active' : ''}`}
                onClick={() => setMode('products')}
              >
                多产品独立 ({productTimelines.length})
              </button>
            )}
          </div>
        )}
      </div>

      {activeMode === 'streams' ? (
        <div className="timeline-multi-list">
          {streamTimelines.map((st, idx) => (
            <div key={st.stream_id} className="timeline-stream-row">
              <div className="tp-meta">
                <span className="tp-stream-idx">时序 {idx + 1}</span>
                <strong>{st.label}</strong>
                {st.is_critical && <span className="tp-critical-badge">关键路径</span>}
                <span className="tp-kpi">
                  PLT <b>{st.total_lead_time_days.toFixed(2)} 天</b> · VA <b>{st.total_va_sec.toFixed(1)} s</b> (
                  {st.va_ratio_pct.toFixed(2)}%) · 等级 <b>{st.static_flow_grade.toFixed(1)}</b>
                </span>
              </div>
              <div className="timeline-track is-compact">
                {st.segments.map((seg) => (
                  <div
                    key={`${st.stream_id}-${seg.id}-${seg.kind}`}
                    className={`tl-step ${seg.kind === 'va' ? 'is-va' : 'is-nva'}`}
                    title={`${st.label} · ${seg.label} (${seg.kind === 'va' ? '增值 VA' : '非增值等待 NVA'})`}
                  >
                    <div className="tl-top">
                      {seg.kind === 'nva' ? (
                        <>
                          <span className="tl-num">{seg.duration_days.toFixed(2)} 天</span>
                          <span className="tl-name">{seg.label}</span>
                        </>
                      ) : (
                        <span className="tl-spacer" />
                      )}
                    </div>
                    <div className="tl-rail" />
                    <div className="tl-bottom">
                      {seg.kind === 'va' ? (
                        <>
                          <span className="tl-num">{seg.duration_sec.toFixed(1)} s</span>
                          <span className="tl-name">{seg.label}</span>
                        </>
                      ) : (
                        <span className="tl-spacer" />
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : activeMode === 'single' ? (
        <div className="timeline-track">
          {summarySegments.map((seg) => (
            <div
              key={`${seg.id}-${seg.kind}`}
              className={`tl-step ${seg.kind === 'va' ? 'is-va' : 'is-nva'}`}
              title={`${seg.label} (${seg.kind === 'va' ? '增值 VA' : '非增值等待 NVA'})`}
            >
              <div className="tl-top">
                {seg.kind === 'nva' ? (
                  <>
                    <span className="tl-num">{seg.duration_days.toFixed(2)} 天</span>
                    <span className="tl-name">{seg.label}</span>
                  </>
                ) : (
                  <span className="tl-spacer" />
                )}
              </div>
              <div className="tl-rail" />
              <div className="tl-bottom">
                {seg.kind === 'va' ? (
                  <>
                    <span className="tl-num">{seg.duration_sec.toFixed(1)} s</span>
                    <span className="tl-name">{seg.label}</span>
                  </>
                ) : (
                  <span className="tl-spacer" />
                )}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="timeline-multi-list">
          {productTimelines.map((pt) => (
            <div key={pt.product_name} className="timeline-product-row">
              <div className="tp-meta">
                <strong>{pt.product_name}</strong>
                <span>日需 {pt.daily_demand} 件</span>
                <span className="tp-kpi">
                  PLT <b>{pt.total_lead_time_days.toFixed(2)}d</b> · VA <b>{pt.total_va_sec.toFixed(1)}s</b> ({pt.va_ratio_pct.toFixed(2)}%) · 等级 <b>{pt.static_flow_grade.toFixed(1)}</b>
                </span>
              </div>
              <div className="timeline-track is-compact">
                {pt.segments.map((seg) => (
                  <div
                    key={`${pt.product_name}-${seg.id}-${seg.kind}`}
                    className={`tl-step ${seg.kind === 'va' ? 'is-va' : 'is-nva'}`}
                    title={`${pt.product_name} · ${seg.label}`}
                  >
                    <div className="tl-top">
                      {seg.kind === 'nva' ? (
                        <>
                          <span className="tl-num">{seg.duration_days.toFixed(2)}天</span>
                          <span className="tl-name">{seg.label}</span>
                        </>
                      ) : (
                        <span className="tl-spacer" />
                      )}
                    </div>
                    <div className="tl-rail" />
                    <div className="tl-bottom">
                      {seg.kind === 'va' ? (
                        <>
                          <span className="tl-num">{seg.duration_sec.toFixed(1)}s</span>
                          <span className="tl-name">{seg.label}</span>
                        </>
                      ) : (
                        <span className="tl-spacer" />
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
