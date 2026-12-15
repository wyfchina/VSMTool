import { useEffect, useRef, useState } from 'react';
import {
  GripHorizontal,
  GripVertical,
  PanelLeft,
  PanelRight,
  PanelTop,
  Search,
  X,
} from 'lucide-react';
import { useUiStore, type PaletteDock } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';
import type { FlowKind, NodeType } from '../../types/vsm';
import { FLOW_STYLE_META } from '../edges/VsmEdge';
import { PALETTE_GROUPS, PALETTE_ITEMS } from '../nodes/VsmNodes';

interface FloatingPaletteProps {
  onDragStartNode: (type: NodeType, e: React.DragEvent) => void;
  onDragEndNode: () => void;
}

type SnapCandidate = 'left' | 'right' | 'top' | null;

const MIN_W = 76;
const MAX_W = 420;
const SNAP_EDGE_PX = 32;
const SNAP_TOP_Y_PX = 104;

function clamp(v: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, v));
}

export function FloatingPalette({ onDragStartNode, onDragEndNode }: FloatingPaletteProps) {
  const asideRef = useRef<HTMLElement>(null);
  const [query, setQuery] = useState('');
  const [showLegend, setShowLegend] = useState(false);

  const [dragLive, setDragLive] = useState<{
    x: number;
    y: number;
    snap: SnapCandidate;
  } | null>(null);

  const [resizeLive, setResizeLive] = useState<{
    width: number;
    x: number | null;
  } | null>(null);

  const paletteOpen = useUiStore((s) => s.paletteOpen);
  const setPaletteOpen = useUiStore((s) => s.setPaletteOpen);
  const paletteDock = useUiStore((s) => s.paletteDock);
  const palettePos = useUiStore((s) => s.palettePos);
  const paletteWidth = useUiStore((s) => s.paletteWidth);
  const setPaletteDock = useUiStore((s) => s.setPaletteDock);
  const setPalettePos = useUiStore((s) => s.setPalettePos);
  const setPaletteWidth = useUiStore((s) => s.setPaletteWidth);
  const resetPaletteLayout = useUiStore((s) => s.resetPaletteLayout);

  const addNode = useVsmStore((s) => s.addNode);
  const defaultEdgeFlowKind = useVsmStore((s) => s.defaultEdgeFlowKind);
  const setDefaultEdgeFlowKind = useVsmStore((s) => s.setDefaultEdgeFlowKind);

  // 窗口尺寸变化时保护浮动面板不跑出画布外
  useEffect(() => {
    const onWinResize = () => {
      if (useUiStore.getState().paletteDock !== 'float') return;
      const parent = asideRef.current?.parentElement;
      if (!parent) return;
      const rect = parent.getBoundingClientRect();
      const { palettePos: curPos, paletteWidth: curW } = useUiStore.getState();
      const nx = clamp(curPos.x, 8, Math.max(8, rect.width - curW - 8));
      const ny = clamp(curPos.y, 74, Math.max(74, rect.height - 96));
      if (nx !== curPos.x || ny !== curPos.y) {
        setPalettePos({ x: nx, y: ny });
      }
    };
    window.addEventListener('resize', onWinResize);
    return () => window.removeEventListener('resize', onWinResize);
  }, [setPalettePos]);

  if (!paletteOpen) return null;

  const trimmed = query.trim().toLowerCase();
  const filteredGroups = PALETTE_GROUPS.map((grp) => ({
    ...grp,
    items: PALETTE_ITEMS.filter(
      (it) =>
        it.group === grp.key &&
        (!trimmed ||
          it.label.toLowerCase().includes(trimmed) ||
          it.shortLabel.toLowerCase().includes(trimmed) ||
          it.hint.toLowerCase().includes(trimmed)),
    ),
  })).filter((g) => g.items.length > 0);

  const effectiveWidth = resizeLive ? resizeLive.width : paletteWidth;
  const isTopBar = paletteDock === 'top' && !dragLive;
  const isMini = !isTopBar && effectiveWidth < 118;
  const isNarrow = !isTopBar && effectiveWidth < 196;
  const cols = isMini ? 1 : effectiveWidth < 196 ? 2 : effectiveWidth < 304 ? 3 : 4;

  const startHeaderDrag = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement).closest('button, input, select')) return;
    const aside = asideRef.current;
    const parent = aside?.parentElement;
    if (!aside || !parent) return;

    e.preventDefault();
    const pRect = parent.getBoundingClientRect();
    const aRect = aside.getBoundingClientRect();
    const dragW = paletteWidth;
    const startClientX = e.clientX;
    const startClientY = e.clientY;
    const origX =
      paletteDock === 'top'
        ? clamp(startClientX - pRect.left - dragW / 2, 8, Math.max(8, pRect.width - dragW - 8))
        : aRect.left - pRect.left;
    const origY = paletteDock === 'top' ? 80 : aRect.top - pRect.top;

    let moved = false;
    let latest: { x: number; y: number; snap: SnapCandidate } | null = null;

    const computeDrag = (clientX: number, clientY: number) => {
      const dx = clientX - startClientX;
      const dy = clientY - startClientY;
      const x = clamp(origX + dx, 8, Math.max(8, pRect.width - dragW - 8));
      const y = clamp(origY + dy, 74, Math.max(74, pRect.height - 96));
      let snap: SnapCandidate = null;
      if (x <= SNAP_EDGE_PX) {
        snap = 'left';
      } else if (pRect.width - (x + dragW) <= SNAP_EDGE_PX) {
        snap = 'right';
      } else if (y <= SNAP_TOP_Y_PX) {
        snap = 'top';
      }
      return { x, y, snap };
    };

    const onMove = (ev: MouseEvent) => {
      if (!moved && Math.hypot(ev.clientX - startClientX, ev.clientY - startClientY) < 4) {
        return;
      }
      moved = true;
      latest = computeDrag(ev.clientX, ev.clientY);
      setDragLive(latest);
    };

    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      if (moved && latest) {
        if (latest.snap) {
          setPaletteDock(latest.snap);
        } else {
          setPaletteDock('float');
          setPalettePos({ x: latest.x, y: latest.y });
        }
      }
      setDragLive(null);
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const startWidthResize = (side: 'left' | 'right', e: React.MouseEvent<HTMLDivElement>) => {
    if (e.button !== 0 || isTopBar) return;
    const aside = asideRef.current;
    const parent = aside?.parentElement;
    if (!aside || !parent) return;

    e.preventDefault();
    e.stopPropagation();
    const pRect = parent.getBoundingClientRect();
    const aRect = aside.getBoundingClientRect();
    const startClientX = e.clientX;
    const origW = aRect.width;
    const origX = aRect.left - pRect.left;
    let latestW = origW;
    let latestX: number | null = null;

    const onMove = (ev: MouseEvent) => {
      const dx = ev.clientX - startClientX;
      if (side === 'right') {
        const maxAllowed = Math.min(MAX_W, Math.max(MIN_W, pRect.width - origX - 12));
        latestW = clamp(Math.round(origW + dx), MIN_W, maxAllowed);
        latestX = null;
      } else {
        const maxAllowed =
          paletteDock === 'right'
            ? Math.min(MAX_W, Math.max(MIN_W, pRect.width - 24))
            : Math.min(MAX_W, Math.max(MIN_W, origX + origW - 8));
        latestW = clamp(Math.round(origW - dx), MIN_W, maxAllowed);
        latestX = paletteDock === 'float' ? Math.round(origX + (origW - latestW)) : null;
      }
      setResizeLive({ width: latestW, x: latestX });
    };

    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      setPaletteWidth(latestW);
      if (paletteDock === 'float' && latestX !== null) {
        setPalettePos({ x: latestX, y: palettePos.y });
      }
      setResizeLive(null);
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const handleQuickDock = (target: PaletteDock) => {
    setPaletteDock(target);
  };

  // 计算最终样式与定位类
  let dockClass = `is-dock-${paletteDock}`;
  const inlineStyle: React.CSSProperties = {};

  if (dragLive) {
    dockClass = 'is-float is-dragging';
    inlineStyle.left = dragLive.x;
    inlineStyle.top = dragLive.y;
    inlineStyle.width = paletteWidth;
  } else if (paletteDock === 'top') {
    dockClass = 'is-dock-top';
  } else if (paletteDock === 'float') {
    inlineStyle.left = resizeLive?.x !== null && resizeLive?.x !== undefined ? resizeLive.x : palettePos.x;
    inlineStyle.top = palettePos.y;
    inlineStyle.width = effectiveWidth;
  } else {
    inlineStyle.width = effectiveWidth;
  }

  if (resizeLive) {
    dockClass += ' is-dragging';
  }

  const rootCls = [
    'floating-palette',
    dockClass,
    isMini ? 'is-mini' : '',
    isNarrow && !isMini ? 'is-narrow' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <>
      {dragLive?.snap && (
        <div
          className={`fp-snap-preview is-${dragLive.snap}`}
          style={dragLive.snap === 'top' ? undefined : { width: paletteWidth }}
          aria-hidden="true"
        />
      )}

      <aside ref={asideRef} className={rootCls} style={inlineStyle} aria-label="元素库">
        {!isTopBar && paletteDock !== 'right' && (
          <div
            className="fp-resize-edge is-right"
            onMouseDown={(e) => startWidthResize('right', e)}
            title="拖拽调节元素库宽度"
          />
        )}
        {!isTopBar && (paletteDock === 'right' || paletteDock === 'float') && (
          <div
            className="fp-resize-edge is-left"
            onMouseDown={(e) => startWidthResize('left', e)}
            title="拖拽调节元素库宽度"
          />
        )}

        <div
          className="fp-header is-draggable"
          onMouseDown={startHeaderDrag}
          onDoubleClick={resetPaletteLayout}
          title="按住拖动移动位置并支持边缘磁吸；双击恢复默认左侧停靠"
        >
          <span className="fp-drag-grip" aria-hidden="true">
            {isTopBar ? <GripVertical size={14} /> : <GripHorizontal size={14} />}
          </span>
          {!isMini && <span className="fp-title">元素库</span>}
          {!isTopBar && !isMini && !isNarrow && (
            <div className="fp-header-actions">
              <button
                type="button"
                className={`fp-dock-btn ${paletteDock === 'left' ? 'is-on' : ''}`}
                onClick={() => handleQuickDock('left')}
                title="停靠到画布左侧"
                aria-label="左侧停靠"
              >
                <PanelLeft size={12} />
              </button>
              <button
                type="button"
                className={`fp-dock-btn ${paletteDock === 'top' ? 'is-on' : ''}`}
                onClick={() => handleQuickDock('top')}
                title="停靠为顶部横条"
                aria-label="顶部横条停靠"
              >
                <PanelTop size={12} />
              </button>
              <button
                type="button"
                className={`fp-dock-btn ${paletteDock === 'right' ? 'is-on' : ''}`}
                onClick={() => handleQuickDock('right')}
                title="停靠到画布右侧"
                aria-label="右侧停靠"
              >
                <PanelRight size={12} />
              </button>
            </div>
          )}
          <button
            type="button"
            className="fp-close-btn"
            onClick={() => setPaletteOpen(false)}
            title="关闭元素库 (A / Esc)"
            aria-label="关闭元素库"
          >
            <X size={14} />
          </button>
        </div>

        {isTopBar ? (
          <div className="fp-top-body">
            <div className="fp-top-strip">
              {filteredGroups.map((grp, gIdx) => (
                <div key={grp.key} className="fp-top-group">
                  {gIdx > 0 && <span className="fp-top-sep" />}
                  {grp.items.map((item) => {
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.type}
                        type="button"
                        className="fp-top-item"
                        draggable
                        onDragStart={(e) => onDragStartNode(item.type, e)}
                        onDragEnd={onDragEndNode}
                        onClick={() => addNode(item.type)}
                        title={`${item.label}：${item.hint}（点击或拖拽放置）`}
                      >
                        <span className={`vsm-node-badge-v2 is-sm ${item.tone}`}>
                          <Icon size={13} />
                        </span>
                        <span className="fp-top-lbl">{item.shortLabel}</span>
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>
            <div className="fp-top-controls">
              <div className="fp-search-box is-compact">
                <Search size={12} color="var(--color-text-subtle)" />
                <input
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="搜索…"
                />
              </div>
              <select
                className="fp-top-edge-select"
                value={defaultEdgeFlowKind}
                onChange={(e) => setDefaultEdgeFlowKind(e.target.value as FlowKind)}
                title="默认连线类型"
              >
                {Object.entries(FLOW_STYLE_META).map(([k, m]) => (
                  <option key={k} value={k}>
                    {m.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="fp-dock-btn"
                onClick={() => handleQuickDock('left')}
                title="还原左侧面板"
                aria-label="还原左侧停靠"
              >
                <PanelLeft size={13} />
              </button>
              <button
                type="button"
                className="fp-close-btn"
                onClick={() => setPaletteOpen(false)}
                title="关闭元素库 (A / Esc)"
                aria-label="关闭元素库"
              >
                <X size={14} />
              </button>
            </div>
          </div>
        ) : (
          <>
            {!isMini && (
              <div className="fp-search-wrap">
                <div className="fp-search-box">
                  <Search size={13} color="var(--color-text-subtle)" />
                  <input
                    type="text"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={isNarrow ? '搜索…' : '搜索元素（如：工序、超市…）'}
                  />
                  {query && (
                    <button
                      type="button"
                      className="fp-close-btn"
                      style={{ width: 18, height: 18 }}
                      onClick={() => setQuery('')}
                      aria-label="清空搜索"
                    >
                      <X size={11} />
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="fp-body">
              {filteredGroups.length === 0 ? (
                <div className="insp-empty-box" style={{ margin: 8 }}>
                  <span>无匹配元素</span>
                </div>
              ) : (
                filteredGroups.map((grp, gIdx) => (
                  <div key={grp.key}>
                    {isMini ? (
                      gIdx > 0 && <div className="fp-mini-divider" />
                    ) : (
                      <div className="fp-group-title">{grp.label}</div>
                    )}
                    <div
                      className="fp-grid"
                      style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
                    >
                      {grp.items.map((item) => {
                        const Icon = item.icon;
                        return (
                          <button
                            key={item.type}
                            type="button"
                            className="fp-item"
                            draggable
                            onDragStart={(e) => onDragStartNode(item.type, e)}
                            onDragEnd={onDragEndNode}
                            onClick={() => addNode(item.type)}
                            title={`${item.label}：${item.hint}（点击或拖拽放置）`}
                          >
                            <span className={`vsm-node-badge-v2 ${item.tone}`}>
                              <Icon size={15} />
                            </span>
                            {!isMini && <span className="fp-item-lbl">{item.shortLabel}</span>}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ))
              )}
            </div>

            <div className="fp-footer">
              <div className={`fp-footer-row ${isNarrow || isMini ? 'is-stacked' : ''}`}>
                {!isMini && <span>默认连线</span>}
                <select
                  value={defaultEdgeFlowKind}
                  onChange={(e) => setDefaultEdgeFlowKind(e.target.value as FlowKind)}
                  title="默认连线类型"
                >
                  {Object.entries(FLOW_STYLE_META).map(([k, m]) => (
                    <option key={k} value={k}>
                      {m.label}
                    </option>
                  ))}
                </select>
                {!isMini && (
                  <button
                    type="button"
                    className="fp-legend-toggle"
                    onClick={() => setShowLegend((v) => !v)}
                  >
                    {showLegend ? '收起图例' : '图例'}
                  </button>
                )}
              </div>

              {showLegend && !isMini && (
                <div className="legend-box" style={{ borderTop: 'none', paddingTop: 2 }}>
                  {Object.entries(FLOW_STYLE_META).map(([k, m]) => (
                    <div key={k} className="legend-row">
                      <span
                        className="legend-line"
                        style={{
                          borderTopColor: m.color,
                          borderTopStyle: m.strokeDasharray ? 'dashed' : 'solid',
                        }}
                      />
                      <span>{m.label}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </>
        )}
      </aside>
    </>
  );
}
