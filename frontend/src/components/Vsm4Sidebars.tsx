import { useState } from 'react';
import { useUiStore } from '../store/useUiStore';
import {
  ArrowDown,
  ArrowUp,
  Eye,
  EyeOff,
  GripVertical,
  Pencil,
  Plus,
  Trash2,
  X,
} from 'lucide-react';
import type {
  Vsm4Attribute,
  Vsm4Column,
  Vsm4Frequency,
  Vsm4Lane,
  Vsm4LaneGroup,
  Vsm4RecordingType,
} from '../types/vsm';

const FREQ_OPTIONS: { value: Vsm4Frequency; label: string }[] = [
  { value: 'n', label: 'n - 未定义' },
  { value: 'b', label: 'b - 按订单/需求' },
  { value: '-', label: '- - 每次工序执行' },
  { value: 'a', label: 'a - 每单一次' },
  { value: 'h', label: 'h - 每小时' },
  { value: 'd', label: 'd - 每日' },
  { value: 'w', label: 'w - 每周' },
];

const REC_OPTIONS: { value: Vsm4RecordingType; label: string }[] = [
  { value: 'n', label: 'n - 未定义' },
  { value: 'm', label: 'm - 人工 (manual)' },
  { value: 'a', label: 'a - 模拟 (analog)' },
  { value: 's', label: 's - 自动 (automatic)' },
  { value: 'd', label: 'd - 数字 (digital)' },
];

interface ObjectSidebarProps {
  column: Vsm4Column;
  onChangeColumn: (updated: Vsm4Column) => void;
  onDeleteAttrLinks: (nodeId: string, attrKey: string) => void;
  onClose: () => void;
}

export function Vsm4ObjectSidebar({
  column,
  onChangeColumn,
  onDeleteAttrLinks,
  onClose,
}: ObjectSidebarProps) {
  const [dragAttrKey, setDragAttrKey] = useState<string | null>(null);
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [addingAttr, setAddingAttr] = useState(false);
  const [newLabel, setNewLabel] = useState('');
  const [newLabelEn, setNewLabelEn] = useState('');
  const [newFreq, setNewFreq] = useState<Vsm4Frequency>('d');
  const [newRec, setNewRec] = useState<Vsm4RecordingType>('m');
  const [newVal, setNewVal] = useState('-');

  const moveAttr = (fromIdx: number, toIdx: number) => {
    if (toIdx < 0 || toIdx >= column.attributes.length || fromIdx === toIdx) return;
    const next = [...column.attributes];
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    onChangeColumn({ ...column, attributes: next });
  };

  const handleUpdateAttr = (key: string, patch: Partial<Vsm4Attribute>) => {
    onChangeColumn({
      ...column,
      attributes: column.attributes.map((a) => (a.key === key ? { ...a, ...patch } : a)),
    });
  };

  const handleDeleteAttr = (key: string) => {
    onChangeColumn({
      ...column,
      attributes: column.attributes.filter((a) => a.key !== key),
    });
    onDeleteAttrLinks(column.node_id, key);
    if (editingKey === key) setEditingKey(null);
  };

  const handleAddAttr = () => {
    const label = newLabel.trim();
    if (!label) return;
    const key = `custom_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`;
    onChangeColumn({
      ...column,
      attributes: [
        ...column.attributes,
        {
          key,
          label,
          label_en: newLabelEn.trim(),
          frequency: newFreq,
          recording_type: newRec,
          actual_value: newVal.trim() || '-',
          hidden: false,
        },
      ],
    });
    setNewLabel('');
    setNewLabelEn('');
    setNewVal('-');
    setAddingAttr(false);
  };

  return (
    <aside className="vsm4-sidebar">
      <div className="vsm4-sb-head">
        <div>
          <strong>对象属性设置</strong>
          <small>{column.label}</small>
        </div>
        <button type="button" className="vsm4-sb-close" onClick={onClose} title="关闭侧栏">
          <X size={15} />
        </button>
      </div>

      <div className="vsm4-sb-body">
        <div className="vsm4-sb-section">
          <div className="vsm4-sb-sec-title">人员与班次（列头显示）</div>
          <div className="vsm4-sb-row2">
            <label>
              <span>作业人数</span>
              <input
                type="number"
                min={0}
                value={column.operators}
                onChange={(e) =>
                  onChangeColumn({
                    ...column,
                    operators: Math.max(0, Math.round(Number(e.target.value) || 0)),
                  })
                }
              />
            </label>
            <label>
              <span>班次数</span>
              <input
                type="number"
                min={1}
                max={7}
                value={column.shifts}
                onChange={(e) =>
                  onChangeColumn({
                    ...column,
                    shifts: Math.max(1, Math.round(Number(e.target.value) || 1)),
                  })
                }
              />
            </label>
          </div>
          <label className="vsm4-sb-field">
            <span>节点备注</span>
            <input
              type="text"
              value={column.comment}
              placeholder="数据痛点或改善说明..."
              onChange={(e) => onChangeColumn({ ...column, comment: e.target.value })}
            />
          </label>
        </div>

        <div className="vsm4-sb-section">
          <div className="vsm4-sb-sec-head">
            <span>信息属性 / KPI ({column.attributes.length})</span>
            <button
              type="button"
              className="btn-secondary vsm4-sb-mini-btn"
              onClick={() => setAddingAttr((v) => !v)}
            >
              <Plus size={12} /> 新增
            </button>
          </div>

          {addingAttr && (
            <div className="vsm4-sb-inline-form">
              <input
                type="text"
                placeholder="属性名称（如 刀具寿命）"
                value={newLabel}
                onChange={(e) => setNewLabel(e.target.value)}
              />
              <input
                type="text"
                placeholder="英文/多语言名称（可选，如 Tool Life）"
                value={newLabelEn}
                onChange={(e) => setNewLabelEn(e.target.value)}
              />
              <div className="vsm4-sb-row2">
                <select
                  value={newFreq}
                  onChange={(e) => setNewFreq(e.target.value as Vsm4Frequency)}
                >
                  {FREQ_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <select
                  value={newRec}
                  onChange={(e) => setNewRec(e.target.value as Vsm4RecordingType)}
                >
                  {REC_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
              <input
                type="text"
                placeholder="实测现值（如 500次 / -）"
                value={newVal}
                onChange={(e) => setNewVal(e.target.value)}
              />
              <div className="vsm4-sb-form-actions">
                <button type="button" className="btn-primary" onClick={handleAddAttr}>
                  确定添加
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setAddingAttr(false)}
                >
                  取消
                </button>
              </div>
            </div>
          )}

          <div className="vsm4-sb-list">
            {column.attributes.map((attr, idx) => {
              const isEditing = editingKey === attr.key;
              return (
                <div
                  key={attr.key}
                  className={`vsm4-sb-item ${attr.hidden ? 'is-hidden' : ''}`}
                  draggable
                  onDragStart={() => setDragAttrKey(attr.key)}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={() => {
                    if (!dragAttrKey) return;
                    const fromIdx = column.attributes.findIndex((a) => a.key === dragAttrKey);
                    moveAttr(fromIdx, idx);
                    setDragAttrKey(null);
                  }}
                >
                  <div className="vsm4-sb-item-row">
                    <span className="vsm4-sb-drag" title="拖拽调整属性顺序">
                      <GripVertical size={13} />
                    </span>
                    <div className="vsm4-sb-item-main">
                      <strong>
                        {attr.label}
                        {attr.label_en ? <span className="vsm4-en-sub"> ({attr.label_en})</span> : null}
                      </strong>
                      <small>
                        {attr.frequency}/{attr.recording_type} · {attr.actual_value}
                        {attr.hidden ? ' (已隐藏)' : ''}
                      </small>
                    </div>
                    <div className="vsm4-sb-item-btns">
                      <button
                        type="button"
                        onClick={() => moveAttr(idx, idx - 1)}
                        disabled={idx === 0}
                        title="前移"
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        onClick={() => moveAttr(idx, idx + 1)}
                        disabled={idx === column.attributes.length - 1}
                        title="后移"
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        onClick={() => handleUpdateAttr(attr.key, { hidden: !attr.hidden })}
                        title={attr.hidden ? '显示该属性' : '隐藏该属性'}
                      >
                        {attr.hidden ? <EyeOff size={12} /> : <Eye size={12} />}
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingKey(isEditing ? null : attr.key)}
                        title="编辑属性"
                      >
                        <Pencil size={12} />
                      </button>
                      <button
                        type="button"
                        className="is-del"
                        onClick={() => handleDeleteAttr(attr.key)}
                        title="删除属性"
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>

                  {isEditing && (
                    <div className="vsm4-sb-inline-form">
                      <input
                        type="text"
                        placeholder="属性名称"
                        value={attr.label}
                        onChange={(e) => handleUpdateAttr(attr.key, { label: e.target.value })}
                      />
                      <input
                        type="text"
                        placeholder="英文/多语言名称（可选）"
                        value={attr.label_en ?? ''}
                        onChange={(e) => handleUpdateAttr(attr.key, { label_en: e.target.value })}
                      />
                      <div className="vsm4-sb-row2">
                        <select
                          value={attr.frequency}
                          onChange={(e) =>
                            handleUpdateAttr(attr.key, {
                              frequency: e.target.value as Vsm4Frequency,
                            })
                          }
                        >
                          {FREQ_OPTIONS.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                        <select
                          value={attr.recording_type}
                          onChange={(e) =>
                            handleUpdateAttr(attr.key, {
                              recording_type: e.target.value as Vsm4RecordingType,
                            })
                          }
                        >
                          {REC_OPTIONS.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </div>
                      <input
                        type="text"
                        value={attr.actual_value}
                        onChange={(e) =>
                          handleUpdateAttr(attr.key, { actual_value: e.target.value })
                        }
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </aside>
  );
}

interface GroupSidebarProps {
  group: Vsm4LaneGroup;
  allGroups: Vsm4LaneGroup[];
  lanes: Vsm4Lane[];
  onUpdateGroup: (updated: Vsm4LaneGroup) => void;
  onMoveGroup: (groupId: string, dir: -1 | 1) => void;
  onDeleteGroup: (groupId: string) => void;
  onReorderGroupLanes: (groupId: string, reordered: Vsm4Lane[]) => void;
  onUpdateLane: (laneId: string, patch: Partial<Vsm4Lane>) => void;
  onDeleteLane: (laneId: string) => void;
  onAddLaneToGroup: (lane: Vsm4Lane) => void;
  onClose: () => void;
}

export function Vsm4GroupSidebar({
  group,
  allGroups,
  lanes,
  onUpdateGroup,
  onMoveGroup,
  onDeleteGroup,
  onReorderGroupLanes,
  onUpdateLane,
  onDeleteLane,
  onAddLaneToGroup,
  onClose,
}: GroupSidebarProps) {
  const [dragLaneId, setDragLaneId] = useState<string | null>(null);
  const [editingLaneId, setEditingLaneId] = useState<string | null>(null);
  const [addingLane, setAddingLane] = useState(false);
  const [newName, setNewName] = useState('');
  const [newDesc, setNewDesc] = useState('');
  const [newColor, setNewColor] = useState(group.line_style === 'dashed' ? '#e59a24' : '#ffffff');
  const [newWaste, setNewWaste] = useState(false);

  const groupLanes = lanes.filter((l) => l.group === group.id);
  const groupIdx = allGroups.findIndex((g) => g.id === group.id);

  const moveLane = (fromIdx: number, toIdx: number) => {
    if (toIdx < 0 || toIdx >= groupLanes.length || fromIdx === toIdx) return;
    const next = [...groupLanes];
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    onReorderGroupLanes(group.id, next);
  };

  const handleAddLane = () => {
    const name = newName.trim();
    if (!name) return;
    onAddLaneToGroup({
      id: `lane_custom_${Date.now().toString(36)}`,
      group: group.id,
      name,
      description: newDesc.trim(),
      color: newWaste ? '#a63a2a' : newColor,
      is_analog_waste: newWaste,
    });
    setNewName('');
    setNewDesc('');
    setNewWaste(false);
    setAddingLane(false);
  };

  return (
    <aside className="vsm4-sidebar">
      <div className="vsm4-sb-head">
        <div>
          <strong>泳道分组管理</strong>
          <small>{group.name}</small>
        </div>
        <button type="button" className="vsm4-sb-close" onClick={onClose} title="关闭侧栏">
          <X size={15} />
        </button>
      </div>

      <div className="vsm4-sb-body">
        <div className="vsm4-sb-section">
          <div className="vsm4-sb-sec-title">分组样式与位置</div>
          <label className="vsm4-sb-field">
            <span>分组名称</span>
            <input
              type="text"
              value={group.name}
              onChange={(e) => onUpdateGroup({ ...group, name: e.target.value })}
            />
          </label>
          <div className="vsm4-sb-row2">
            <label>
              <span>连线样式</span>
              <select
                value={group.line_style}
                onChange={(e) =>
                  onUpdateGroup({
                    ...group,
                    line_style: e.target.value as 'solid' | 'dashed',
                  })
                }
              >
                <option value="solid">实线 (介质类)</option>
                <option value="dashed">虚线 (用途类)</option>
              </select>
            </label>
            <label>
              <span>端点形状</span>
              <select
                value={group.connector_shape ?? 'dot'}
                onChange={(e) =>
                  onUpdateGroup({
                    ...group,
                    connector_shape: e.target.value as 'dot' | 'square' | 'diamond',
                  })
                }
              >
                <option value="dot">圆形 ●</option>
                <option value="square">方形 ■</option>
                <option value="diamond">菱形 ◆</option>
              </select>
            </label>
          </div>
          <label className="vsm4-sb-color-pick">
            <span>分组底色</span>
            <input
              type="color"
              value={group.color}
              onChange={(e) => onUpdateGroup({ ...group, color: e.target.value })}
            />
          </label>
          <div className="vsm4-sb-group-actions">
            <button
              type="button"
              className="btn-secondary"
              disabled={groupIdx <= 0}
              onClick={() => onMoveGroup(group.id, -1)}
            >
              <ArrowUp size={12} /> 上移分组
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={groupIdx < 0 || groupIdx >= allGroups.length - 1}
              onClick={() => onMoveGroup(group.id, 1)}
            >
              <ArrowDown size={12} /> 下移分组
            </button>
            <button
              type="button"
              className="btn-danger-outline"
              disabled={allGroups.length <= 1}
              title={allGroups.length <= 1 ? '至少保留一个泳道分组' : '删除该分组及其泳道'}
              onClick={() => {
                void useUiStore
                  .getState()
                  .openConfirm({
                    title: '删除泳道分组',
                    description: `确认删除分组「${group.name}」及其包含的 ${groupLanes.length} 条泳道？`,
                    confirmLabel: '确认删除',
                    destructive: true,
                  })
                  .then((ok) => {
                    if (ok) onDeleteGroup(group.id);
                  });
              }}
            >
              <Trash2 size={12} /> 删除分组
            </button>
          </div>
        </div>

        <div className="vsm4-sb-section">
          <div className="vsm4-sb-sec-head">
            <span>组内泳道元素 ({groupLanes.length})</span>
            <button
              type="button"
              className="btn-secondary vsm4-sb-mini-btn"
              onClick={() => setAddingLane((v) => !v)}
            >
              <Plus size={12} /> 新增泳道
            </button>
          </div>

          {addingLane && (
            <div className="vsm4-sb-inline-form">
              <input
                type="text"
                placeholder="泳道名称（如 WMS 看板）"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
              />
              <input
                type="text"
                placeholder="用途或介质说明（可选）"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
              />
              <div className="vsm4-sb-row2">
                <label className="vsm4-sb-color-pick">
                  <span>颜色</span>
                  <input
                    type="color"
                    value={newColor}
                    onChange={(e) => setNewColor(e.target.value)}
                  />
                </label>
                <label className="vsm4-waste-check">
                  <input
                    type="checkbox"
                    checked={newWaste}
                    onChange={(e) => setNewWaste(e.target.checked)}
                  />
                  纸面/人工浪费
                </label>
              </div>
              <div className="vsm4-sb-form-actions">
                <button type="button" className="btn-primary" onClick={handleAddLane}>
                  添加
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setAddingLane(false)}
                >
                  取消
                </button>
              </div>
            </div>
          )}

          <div className="vsm4-sb-list">
            {groupLanes.map((lane, idx) => {
              const isEditing = editingLaneId === lane.id;
              const isLast = groupLanes.length <= 1;
              return (
                <div
                  key={lane.id}
                  className="vsm4-sb-item"
                  draggable
                  onDragStart={() => setDragLaneId(lane.id)}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={() => {
                    if (!dragLaneId) return;
                    const fromIdx = groupLanes.findIndex((l) => l.id === dragLaneId);
                    moveLane(fromIdx, idx);
                    setDragLaneId(null);
                  }}
                >
                  <div className="vsm4-sb-item-row">
                    <span className="vsm4-sb-drag" title="拖拽调整泳道顺序">
                      <GripVertical size={13} />
                    </span>
                    <span
                      className="vsm4-sb-swatch"
                      style={{
                        backgroundColor: lane.is_analog_waste ? '#a82c20' : lane.color,
                      }}
                    />
                    <div className="vsm4-sb-item-main">
                      <strong>{lane.name}</strong>
                      {lane.description ? <small>{lane.description}</small> : null}
                    </div>
                    <div className="vsm4-sb-item-btns">
                      <button
                        type="button"
                        onClick={() => moveLane(idx, idx - 1)}
                        disabled={idx === 0}
                        title="上移"
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        onClick={() => moveLane(idx, idx + 1)}
                        disabled={idx === groupLanes.length - 1}
                        title="下移"
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingLaneId(isEditing ? null : lane.id)}
                        title="编辑泳道元素"
                      >
                        <Pencil size={12} />
                      </button>
                      <button
                        type="button"
                        className="is-del"
                        disabled={isLast}
                        title={isLast ? '每组至少保留 1 条泳道' : '删除泳道'}
                        onClick={() => onDeleteLane(lane.id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>

                  {isEditing && (
                    <div className="vsm4-sb-inline-form">
                      <input
                        type="text"
                        value={lane.name}
                        onChange={(e) => onUpdateLane(lane.id, { name: e.target.value })}
                      />
                      <input
                        type="text"
                        placeholder="说明备注"
                        value={lane.description ?? ''}
                        onChange={(e) =>
                          onUpdateLane(lane.id, { description: e.target.value })
                        }
                      />
                      <div className="vsm4-sb-row2">
                        <label className="vsm4-sb-color-pick">
                          <span>背景色</span>
                          <input
                            type="color"
                            value={lane.color}
                            onChange={(e) => onUpdateLane(lane.id, { color: e.target.value })}
                          />
                        </label>
                        <label className="vsm4-waste-check">
                          <input
                            type="checkbox"
                            checked={lane.is_analog_waste}
                            onChange={(e) =>
                              onUpdateLane(lane.id, {
                                is_analog_waste: e.target.checked,
                                color: e.target.checked ? '#a63a2a' : '#ffffff',
                              })
                            }
                          />
                          模拟浪费
                        </label>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </aside>
  );
}
