import { useState } from 'react';
import { Search, X } from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';
import type { FlowKind, NodeType } from '../../types/vsm';
import { FLOW_STYLE_META } from '../edges/VsmEdge';
import { PALETTE_GROUPS, PALETTE_ITEMS } from '../nodes/VsmNodes';

interface FloatingPaletteProps {
  onDragStartNode: (type: NodeType, e: React.DragEvent) => void;
  onDragEndNode: () => void;
}

export function FloatingPalette({ onDragStartNode, onDragEndNode }: FloatingPaletteProps) {
  const [query, setQuery] = useState('');
  const [showLegend, setShowLegend] = useState(false);

  const paletteOpen = useUiStore((s) => s.paletteOpen);
  const setPaletteOpen = useUiStore((s) => s.setPaletteOpen);

  const addNode = useVsmStore((s) => s.addNode);
  const defaultEdgeFlowKind = useVsmStore((s) => s.defaultEdgeFlowKind);
  const setDefaultEdgeFlowKind = useVsmStore((s) => s.setDefaultEdgeFlowKind);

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

  return (
    <aside className="floating-palette" aria-label="元素库">
      <div className="fp-header">
        <span className="fp-title">元素库</span>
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

      <div className="fp-search-wrap">
        <div className="fp-search-box">
          <Search size={13} color="var(--color-text-subtle)" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索元素（如：工序、超市…）"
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

      <div className="fp-body">
        {filteredGroups.length === 0 ? (
          <div className="insp-empty-box" style={{ margin: 8 }}>
            <span>无匹配元素</span>
          </div>
        ) : (
          filteredGroups.map((grp) => (
            <div key={grp.key}>
              <div className="fp-group-title">{grp.label}</div>
              <div className="fp-grid">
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
                      <span className="fp-item-lbl">{item.shortLabel}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))
        )}
      </div>

      <div className="fp-footer">
        <div className="fp-footer-row">
          <span>默认连线</span>
          <select
            value={defaultEdgeFlowKind}
            onChange={(e) => setDefaultEdgeFlowKind(e.target.value as FlowKind)}
          >
            {Object.entries(FLOW_STYLE_META).map(([k, m]) => (
              <option key={k} value={k}>
                {m.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="fp-legend-toggle"
            onClick={() => setShowLegend((v) => !v)}
          >
            {showLegend ? '收起图例' : '图例'}
          </button>
        </div>

        {showLegend && (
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
    </aside>
  );
}
