import { useEffect, useMemo, useState } from 'react';
import { Plus, Search, X } from 'lucide-react';
import type { Vsm4DiagramModel, Vsm4Lane, Vsm4LaneGroup, Vsm4Link } from '../types/vsm';

interface Props {
  open: boolean;
  initialLaneId: string | null;
  model: Vsm4DiagramModel;
  laneGroups: Vsm4LaneGroup[];
  onApply: (nextLanes: Vsm4Lane[], nextLinks: Vsm4Link[]) => void;
  onClose: () => void;
}

export function Vsm4MatrixDialog({
  open,
  initialLaneId,
  model,
  laneGroups,
  onApply,
  onClose,
}: Props) {
  const [draftLanes, setDraftLanes] = useState<Vsm4Lane[]>([]);
  const [draftLinks, setDraftLinks] = useState<Vsm4Link[]>([]);
  const [activeLaneId, setActiveLaneId] = useState<string>('');
  const [activatedCells, setActivatedCells] = useState<Set<string>>(new Set());
  const [searchQuery, setSearchQuery] = useState('');
  const [addingName, setAddingName] = useState('');
  const [showAddForm, setShowAddForm] = useState(false);

  useEffect(() => {
    if (!open) return;
    setDraftLanes(model.lanes.map((l) => ({ ...l })));
    setDraftLinks(model.links.map((lk) => ({ ...lk })));
    setActiveLaneId(initialLaneId ?? model.lanes[0]?.id ?? '');
    setActivatedCells(new Set());
    setSearchQuery('');
    setShowAddForm(false);
    setAddingName('');
  }, [open, initialLaneId, model.lanes, model.links]);

  const activeLane = draftLanes.find((l) => l.id === activeLaneId) ?? draftLanes[0] ?? null;
  const groupStyleMap = useMemo(
    () => new Map(laneGroups.map((g) => [g.id, g.line_style])),
    [laneGroups],
  );

  if (!open || !activeLane) return null;

  const cellKey = (nodeId: string, attrKey: string, laneId: string) =>
    `${nodeId}::${attrKey}::${laneId}`;

  const toggleDirection = (
    nodeId: string,
    attrKey: string,
    direction: 'input' | 'output',
    checked: boolean,
  ) => {
    const laneStyle = groupStyleMap.get(activeLane.group) ?? 'solid';
    setDraftLinks((prev) => {
      const rest = prev.filter(
        (l) =>
          !(
            l.node_id === nodeId &&
            l.attr_key === attrKey &&
            l.lane_id === activeLane.id &&
            l.direction === direction
          ),
      );
      if (!checked) return rest;
      return [
        ...rest,
        {
          id: `v4_${Date.now()}_${direction}_${Math.random().toString(36).slice(2, 6)}`,
          node_id: nodeId,
          attr_key: attrKey,
          lane_id: activeLane.id,
          direction,
          style: laneStyle,
        },
      ];
    });
  };

  const activateCell = (nodeId: string, attrKey: string) => {
    setActivatedCells((prev) => {
      const next = new Set(prev);
      next.add(cellKey(nodeId, attrKey, activeLane.id));
      return next;
    });
  };

  const activateAllForColumn = (nodeId: string, attrKeys: string[]) => {
    setActivatedCells((prev) => {
      const next = new Set(prev);
      for (const ak of attrKeys) {
        next.add(cellKey(nodeId, ak, activeLane.id));
      }
      return next;
    });
  };

  const handleAddLaneInGroup = () => {
    const trimmed = addingName.trim();
    if (!trimmed) return;
    const newLane: Vsm4Lane = {
      id: `lane_custom_${Date.now().toString(36)}`,
      group: activeLane.group,
      name: trimmed,
      description: '',
      color: groupStyleMap.get(activeLane.group) === 'dashed' ? '#e59a24' : '#ffffff',
      is_analog_waste: false,
    };
    setDraftLanes((prev) => [...prev, newLane]);
    setActiveLaneId(newLane.id);
    setAddingName('');
    setShowAddForm(false);
  };

  const q = searchQuery.trim().toLowerCase();
  const visibleCols = model.columns.filter((col) => {
    if (!q) return true;
    if (col.label.toLowerCase().includes(q)) return true;
    return col.attributes.some((a) => !a.hidden && a.label.toLowerCase().includes(q));
  });

  const handleApply = () => {
    const laneGrpMap = new Map(draftLanes.map((l) => [l.id, l.group]));
    const normalizedLinks = draftLinks.map((lk) => {
      const grp = laneGrpMap.get(lk.lane_id) ?? 'storage';
      return { ...lk, style: groupStyleMap.get(grp) ?? lk.style };
    });
    onApply(draftLanes, normalizedLinks);
    onClose();
  };

  return (
    <div className="vsm4-matrix-overlay" onClick={onClose}>
      <div
        className="vsm4-matrix-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="对话框矩阵编辑模式"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="vsm4-matrix-head">
          <div>
            <h3>对话框矩阵批量编辑 · {activeLane.name}</h3>
            <span>
              同组连线样式：{groupStyleMap.get(activeLane.group) === 'dashed' ? '虚线（用途）' : '实线（存储介质）'} · 支持按对象×属性同时勾选读取(▲)与输出(▼)
            </span>
          </div>
          <button type="button" className="vsm4-sb-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="vsm4-matrix-body">
          {/* 左侧：按分组切换泳道元素 */}
          <aside className="vsm4-matrix-left">
            <div className="vsm4-matrix-left-head">
              <strong>泳道元素列表</strong>
              <button
                type="button"
                className="btn-secondary vsm4-sb-mini-btn"
                onClick={() => setShowAddForm((v) => !v)}
              >
                <Plus size={12} /> 新增
              </button>
            </div>

            {showAddForm && (
              <div className="vsm4-sb-inline-form">
                <input
                  type="text"
                  placeholder="新元素名称..."
                  value={addingName}
                  onChange={(e) => setAddingName(e.target.value)}
                />
                <div className="vsm4-sb-form-actions">
                  <button type="button" className="btn-primary" onClick={handleAddLaneInGroup}>
                    添加到当前组
                  </button>
                </div>
              </div>
            )}

            <div className="vsm4-matrix-lane-list">
              {laneGroups.map((grp) => {
                const grpLanes = draftLanes.filter((l) => l.group === grp.id);
                if (grpLanes.length === 0) return null;
                return (
                  <div key={grp.id} className="vsm4-ml-group">
                    <div className="vsm4-ml-group-title">{grp.name}</div>
                    {grpLanes.map((ln) => {
                      const count = draftLinks.filter((lk) => lk.lane_id === ln.id).length;
                      return (
                        <button
                          key={ln.id}
                          type="button"
                          className={`vsm4-ml-item ${ln.id === activeLane.id ? 'is-active' : ''}`}
                          onClick={() => setActiveLaneId(ln.id)}
                        >
                          <span
                            className="vsm4-sb-swatch"
                            style={{
                              backgroundColor: ln.is_analog_waste ? '#a82c20' : ln.color,
                            }}
                          />
                          <span className="vsm4-ml-name">{ln.name}</span>
                          <small>{count}</small>
                        </button>
                      );
                    })}
                  </div>
                );
              })}
            </div>

            <div className="vsm4-matrix-lane-edit">
              <div className="vsm4-sb-sec-title">编辑当前泳道</div>
              <input
                type="text"
                value={activeLane.name}
                onChange={(e) =>
                  setDraftLanes((prev) =>
                    prev.map((l) =>
                      l.id === activeLane.id ? { ...l, name: e.target.value } : l,
                    ),
                  )
                }
              />
              <input
                type="text"
                placeholder="描述说明（可选）"
                value={activeLane.description ?? ''}
                onChange={(e) =>
                  setDraftLanes((prev) =>
                    prev.map((l) =>
                      l.id === activeLane.id ? { ...l, description: e.target.value } : l,
                    ),
                  )
                }
              />
            </div>
          </aside>

          {/* 右侧：全对象 × 属性双复选框矩阵 */}
          <div className="vsm4-matrix-right">
            <div className="vsm4-matrix-search">
              <Search size={14} />
              <input
                type="text"
                placeholder="筛选对象节点或属性名称..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
            </div>

            <div className="vsm4-matrix-grid">
              {visibleCols.map((col) => {
                const attrs = col.attributes.filter(
                  (a) =>
                    !a.hidden &&
                    (!q ||
                      col.label.toLowerCase().includes(q) ||
                      a.label.toLowerCase().includes(q)),
                );
                if (attrs.length === 0) return null;
                return (
                  <div key={col.node_id} className="vsm4-matrix-card">
                    <div className="vsm4-mc-head">
                      <strong>{col.label}</strong>
                      <button
                        type="button"
                        className="vsm4-mc-expand"
                        onClick={() =>
                          activateAllForColumn(
                            col.node_id,
                            attrs.map((a) => a.key),
                          )
                        }
                      >
                        全部展开
                      </button>
                    </div>
                    <div className="vsm4-mc-rows">
                      {attrs.map((attr) => {
                        const cellLinks = draftLinks.filter(
                          (l) =>
                            l.node_id === col.node_id &&
                            l.attr_key === attr.key &&
                            l.lane_id === activeLane.id,
                        );
                        const hasIn = cellLinks.some((l) => l.direction === 'input');
                        const hasOut = cellLinks.some((l) => l.direction === 'output');
                        const isActivated =
                          hasIn ||
                          hasOut ||
                          activatedCells.has(cellKey(col.node_id, attr.key, activeLane.id));
                        return (
                          <div key={attr.key} className="vsm4-mc-row">
                            <span className="vsm4-mc-attr" title={attr.label}>
                              {attr.label}
                            </span>
                            {isActivated ? (
                              <div className="vsm4-mc-checks">
                                <label title="读取 ▲ (input)">
                                  <input
                                    type="checkbox"
                                    checked={hasIn}
                                    onChange={(e) =>
                                      toggleDirection(
                                        col.node_id,
                                        attr.key,
                                        'input',
                                        e.target.checked,
                                      )
                                    }
                                  />
                                  <span>读取▲</span>
                                </label>
                                <label title="输出 ▼ (output)">
                                  <input
                                    type="checkbox"
                                    checked={hasOut}
                                    onChange={(e) =>
                                      toggleDirection(
                                        col.node_id,
                                        attr.key,
                                        'output',
                                        e.target.checked,
                                      )
                                    }
                                  />
                                  <span>输出▼</span>
                                </label>
                              </div>
                            ) : (
                              <button
                                type="button"
                                className="vsm4-activate-btn"
                                title="激活该属性的入/出连线复选框"
                                onClick={() => activateCell(col.node_id, attr.key)}
                              >
                                <Plus size={12} />
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        <div className="vsm4-matrix-foot">
          <button type="button" className="btn-secondary" onClick={onClose}>
            取消
          </button>
          <button type="button" className="btn-primary" onClick={handleApply}>
            确定应用
          </button>
        </div>
      </div>
    </div>
  );
}
