import { useEffect, useRef, useState } from 'react';
import { ChevronUp } from 'lucide-react';
import { useUiStore } from '../store/useUiStore';
import { useVsmStore } from '../store/useVsmStore';
import type { TimelineSegment } from '../types/vsm';

const TRANSPORT_NODE_TYPES = new Set(['transport_node', 'internal_transport', 'transport']);

function getSegmentTone(seg: TimelineSegment): 'transport' | 'inventory' | 'va' {
  if (seg.kind === 'va') return 'va';
  if (TRANSPORT_NODE_TYPES.has(seg.node_type) || seg.id.startsWith('trans')) {
    return 'transport';
  }
  return 'inventory';
}

function RibbonStrip({
  segments,
  compact = false,
}: {
  segments: TimelineSegment[];
  compact?: boolean;
}) {
  const setHoveredTimelineNodeId = useUiStore((s) => s.setHoveredTimelineNodeId);
  const setSelectedNode = useVsmStore((s) => s.setSelectedNode);

  const totalNvaDays = segments
    .filter((s) => s.kind === 'nva')
    .reduce((acc, s) => acc + Math.max(0.01, s.duration_days), 0);

  const getFlexStyle = (seg: TimelineSegment) => {
    if (seg.kind === 'va') {
      return { flex: compact ? '0 0 42px' : '0 0 50px' };
    }
    const share = totalNvaDays > 0 ? (Math.max(0.01, seg.duration_days) / totalNvaDays) * 100 : 10;
    return { flex: `${Math.max(6, share).toFixed(2)} 1 0` };
  };

  return (
    <div className="tl-ribbon-block">
      <div className={`tl-ribbon-row ${compact ? 'is-compact' : ''}`}>
        {segments.map((seg, idx) => {
          const tone = getSegmentTone(seg);
          const txt =
            seg.kind === 'va' ? `${seg.duration_sec.toFixed(0)}s` : `${seg.duration_days.toFixed(2)}天`;
          const tip = `${seg.label}：${
            seg.kind === 'va'
              ? `${seg.duration_sec.toFixed(1)} 秒（增值 VA）`
              : `${seg.duration_days.toFixed(2)} 天（${tone === 'transport' ? '在途运输' : '库存等待'} NVA）`
          }`;
          return (
            <button
              key={`${seg.id}-${seg.kind}-${idx}`}
              type="button"
              className={`tl-ribbon-seg is-${tone}`}
              style={getFlexStyle(seg)}
              title={tip}
              onMouseEnter={() => setHoveredTimelineNodeId(seg.id)}
              onMouseLeave={() => setHoveredTimelineNodeId(null)}
              onClick={() => setSelectedNode(seg.id)}
            >
              {txt}
            </button>
          );
        })}
      </div>
      <div className="tl-ribbon-axis">
        {segments.map((seg, idx) => (
          <div
            key={`${seg.id}-lbl-${idx}`}
            className="tl-axis-cell"
            style={getFlexStyle(seg)}
            title={seg.label}
          >
            {seg.label}
          </div>
        ))}
      </div>
    </div>
  );
}

export function TimelineBar() {
  const kpis = useVsmStore((s) => s.kpis);
  const timelineOpen = useUiStore((s) => s.timelineOpen);
  const toggleTimeline = useUiStore((s) => s.toggleTimeline);
  const setTimelineOpen = useUiStore((s) => s.setTimelineOpen);
  const timelineHeight = useUiStore((s) => s.timelineHeight);
  const setTimelineHeight = useUiStore((s) => s.setTimelineHeight);
  const setHoveredTimelineNodeId = useUiStore((s) => s.setHoveredTimelineNodeId);

  const [selectedView, setSelectedView] = useState<string>('auto');
  const dragStateRef = useRef<{ startY: number; startH: number } | null>(null);

  useEffect(() => {
    if (!timelineOpen) {
      setHoveredTimelineNodeId(null);
    }
  }, [timelineOpen, setHoveredTimelineNodeId]);

  useEffect(() => {
    const onMouseMove = (e: MouseEvent) => {
      const st = dragStateRef.current;
      if (!st) return;
      const dy = st.startY - e.clientY;
      const nextH = st.startH + dy;
      if (nextH < 100) {
        dragStateRef.current = null;
        setTimelineOpen(false);
        return;
      }
      const maxH = Math.max(220, Math.round(window.innerHeight * 0.5));
      setTimelineHeight(Math.min(maxH, nextH));
    };
    const onMouseUp = () => {
      dragStateRef.current = null;
    };
    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
    };
  }, [setTimelineHeight, setTimelineOpen]);

  const streamTimelines = kpis?.stream_timelines ?? [];
  const productTimelines = kpis?.product_timelines ?? [];

  if (!kpis || (kpis.timeline_segments.length === 0 && streamTimelines.length === 0)) {
    return null;
  }

  const criticalStream =
    streamTimelines.find((s) => s.is_critical) ?? streamTimelines[0] ?? null;
  const hasMultiStreams = streamTimelines.length >= 2;
  const hasMultiProducts = productTimelines.length >= 2;

  // 解析当前有效选中视图：默认优先选中关键路径
  let effectiveView = selectedView;
  if (effectiveView === 'auto') {
    effectiveView = criticalStream ? `stream:${criticalStream.stream_id}` : 'single';
  } else if (effectiveView.startsWith('stream:')) {
    const sid = effectiveView.slice('stream:'.length);
    if (!streamTimelines.some((s) => s.stream_id === sid)) {
      effectiveView = criticalStream ? `stream:${criticalStream.stream_id}` : 'single';
    }
  } else if (effectiveView === 'all_streams' && !hasMultiStreams) {
    effectiveView = criticalStream ? `stream:${criticalStream.stream_id}` : 'single';
  } else if (effectiveView === 'products' && !hasMultiProducts) {
    effectiveView = criticalStream ? `stream:${criticalStream.stream_id}` : 'single';
  }

  const activeStream = effectiveView.startsWith('stream:')
    ? (streamTimelines.find((s) => s.stream_id === effectiveView.slice('stream:'.length)) ??
      criticalStream)
    : null;

  const singleSegments =
    activeStream?.segments ??
    (kpis.timeline_segments.length > 0
      ? kpis.timeline_segments
      : (streamTimelines[0]?.segments ?? []));

  const cardStats = activeStream
    ? {
        pltDays: activeStream.total_lead_time_days,
        vaSec: activeStream.total_va_sec,
        vaRatioPct: activeStream.va_ratio_pct,
        flowGrade: activeStream.static_flow_grade,
      }
    : {
        pltDays: kpis.total_lead_time_days,
        vaSec: kpis.total_va_sec,
        vaRatioPct: kpis.va_ratio_pct,
        flowGrade: kpis.static_flow_grade ?? 0,
      };

  const handleStartResize = (e: React.MouseEvent) => {
    e.preventDefault();
    dragStateRef.current = { startY: e.clientY, startH: timelineHeight };
  };

  return (
    <section
      className={`tl-drawer-v2 ${timelineOpen ? 'is-open' : ''}`}
      style={{ height: timelineOpen ? timelineHeight : 32 }}
      aria-label="底部时间梯抽屉"
    >
      {timelineOpen && (
        <div
          className="tl-resize-handle"
          onMouseDown={handleStartResize}
          title="上下拖拽调整时间梯高度"
        />
      )}

      <button
        type="button"
        className="tl-bar-trigger"
        onClick={toggleTimeline}
        aria-expanded={timelineOpen}
      >
        <span className="tl-bar-title">时间梯</span>
        <span className="tl-bar-summary tabular-nums">
          {criticalStream ? `关键路径 ${criticalStream.source_label} · ` : ''}
          PLT {kpis.total_lead_time_days.toFixed(2)} 天 · VA {kpis.total_va_sec.toFixed(1)} s · VA%{' '}
          {kpis.va_ratio_pct.toFixed(3)}%
          {hasMultiStreams ? ` · 共 ${streamTimelines.length} 条供料路径` : ''}
        </span>
        {kpis.measurement_range_label && (
          <span className="tl-range-chip">区间：{kpis.measurement_range_label}</span>
        )}
        <span className="tl-bar-spacer" />
        <span className="rdx-kbd">T</span>
        <ChevronUp size={15} className={`tl-chev ${timelineOpen ? 'is-open' : ''}`} />
      </button>

      {timelineOpen && (
        <div className="tl-drawer-body">
          <div className="tl-top-row">
            <div className="tl-seg-tabs" role="tablist" aria-label="路径与产品切换">
              {streamTimelines.map((st) => {
                const key = `stream:${st.stream_id}`;
                return (
                  <button
                    key={st.stream_id}
                    type="button"
                    className={`tl-seg-btn ${effectiveView === key ? 'is-active' : ''}`}
                    onClick={() => setSelectedView(key)}
                    title={st.label}
                  >
                    <span>{st.source_label}</span>
                    <span className="tabular-nums">{st.total_lead_time_days.toFixed(2)}天</span>
                    {st.is_critical && <span className="tl-crit-pill">关键</span>}
                  </button>
                );
              })}

              {hasMultiStreams && (
                <button
                  type="button"
                  className={`tl-seg-btn ${effectiveView === 'all_streams' ? 'is-active' : ''}`}
                  onClick={() => setSelectedView('all_streams')}
                >
                  全部路径并排 ({streamTimelines.length})
                </button>
              )}

              {hasMultiProducts && (
                <button
                  type="button"
                  className={`tl-seg-btn ${effectiveView === 'products' ? 'is-active' : ''}`}
                  onClick={() => setSelectedView('products')}
                >
                  多产品独立 ({productTimelines.length})
                </button>
              )}
            </div>

            <span className="tl-hover-hint">悬停色块可在画布定位高亮，点击即可选中节点</span>
          </div>

          <div className="tl-content-scroll">
            {effectiveView === 'all_streams' ? (
              <div className="tl-multi-rows">
                {streamTimelines.map((st, idx) => (
                  <div key={st.stream_id} className="tl-multi-row-card">
                    <div className="tp-meta">
                      <span className="tp-stream-idx">路径 {idx + 1}</span>
                      <strong>{st.label}</strong>
                      {st.is_critical && <span className="tl-crit-pill">关键路径</span>}
                      <span className="tp-kpi tabular-nums">
                        PLT <b>{st.total_lead_time_days.toFixed(2)} 天</b> · VA{' '}
                        <b>{st.total_va_sec.toFixed(1)} s</b> ({st.va_ratio_pct.toFixed(2)}%) · 等级{' '}
                        <b>{st.static_flow_grade.toFixed(1)}</b>
                      </span>
                    </div>
                    <RibbonStrip segments={st.segments} compact />
                  </div>
                ))}
              </div>
            ) : effectiveView === 'products' ? (
              <div className="tl-multi-rows">
                {productTimelines.map((pt) => (
                  <div key={pt.product_name} className="tl-multi-row-card">
                    <div className="tp-meta">
                      <strong>{pt.product_name}</strong>
                      <span className="tabular-nums">日需 {pt.daily_demand} 件</span>
                      <span className="tp-kpi tabular-nums">
                        PLT <b>{pt.total_lead_time_days.toFixed(2)} 天</b> · VA{' '}
                        <b>{pt.total_va_sec.toFixed(1)} s</b> ({pt.va_ratio_pct.toFixed(2)}%) · 等级{' '}
                        <b>{pt.static_flow_grade.toFixed(1)}</b>
                      </span>
                    </div>
                    <RibbonStrip segments={pt.segments} compact />
                  </div>
                ))}
              </div>
            ) : (
              <div className="tl-single-layout">
                <div className="tl-ribbon-main">
                  <RibbonStrip segments={singleSegments} />
                  <div className="tl-legend">
                    <span>
                      <i style={{ background: '#475569' }} />
                      供应商 / 运输在途
                    </span>
                    <span>
                      <i style={{ background: '#fde68a', border: '1px solid #f59e0b' }} />
                      库存 / 缓冲等待
                    </span>
                    <span>
                      <i style={{ background: '#3b82f6' }} />
                      工序增值（保底宽度可见）
                    </span>
                  </div>
                </div>

                <div className="tl-summary-card">
                  <div>
                    <div className="tl-sum-lbl">前置期 PLT</div>
                    <div className="tl-sum-val">{cardStats.pltDays.toFixed(3)} 天</div>
                  </div>
                  <div>
                    <div className="tl-sum-lbl">增值 VA</div>
                    <div className="tl-sum-val">{cardStats.vaSec.toFixed(1)} s</div>
                  </div>
                  <div>
                    <div className="tl-sum-lbl">增值比</div>
                    <div className="tl-sum-val">{cardStats.vaRatioPct.toFixed(3)}%</div>
                  </div>
                  <div>
                    <div className="tl-sum-lbl">流动等级</div>
                    <div className="tl-sum-val">{cardStats.flowGrade.toFixed(1)}</div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
