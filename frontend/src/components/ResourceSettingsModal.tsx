import { useState } from 'react';
import { CalendarClock, PackagePlus, Plus, Save, Trash2, X } from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type { ProductDTO, ShiftCalendarDTO, ShiftWindow } from '../types/vsm';

interface Props {
  onClose: () => void;
}

const WEEKDAYS = [
  { num: 1, label: '周一' },
  { num: 2, label: '周二' },
  { num: 3, label: '周三' },
  { num: 4, label: '周四' },
  { num: 5, label: '周五' },
  { num: 6, label: '周六' },
  { num: 7, label: '周日' },
];

export function ResourceSettingsModal({ onClose }: Props) {
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const createShiftCalendar = useVsmStore((s) => s.createShiftCalendar);
  const updateShiftCalendar = useVsmStore((s) => s.updateShiftCalendar);
  const deleteShiftCalendar = useVsmStore((s) => s.deleteShiftCalendar);
  const createProduct = useVsmStore((s) => s.createProduct);
  const updateProduct = useVsmStore((s) => s.updateProduct);
  const deleteProduct = useVsmStore((s) => s.deleteProduct);

  const project = projects.find((p) => p.id === currentProjectId);
  const [tab, setTab] = useState<'shifts' | 'products'>('shifts');

  // 新增班次日历表单
  const [calName, setCalName] = useState('自定义 10h 班制');
  const [activeDays, setActiveDays] = useState<number[]>([1, 2, 3, 4, 5]);
  const [shifts, setShifts] = useState<ShiftWindow[]>([
    { start_hour: 8, end_hour: 18, pause_minutes: 60 },
  ]);

  // 编辑已有班次日历
  const [editingCal, setEditingCal] = useState<ShiftCalendarDTO | null>(null);
  const [editName, setEditName] = useState('');
  const [editDays, setEditDays] = useState<number[]>([]);
  const [editShifts, setEditShifts] = useState<ShiftWindow[]>([]);

  // 新增产品族表单
  const [prodName, setProdName] = useState('');
  const [prodSku, setProdSku] = useState('');
  const [prodDemand, setProdDemand] = useState(200);
  const [prodRatio, setProdRatio] = useState(0.5);

  // 编辑已有产品族
  const [editingProd, setEditingProd] = useState<ProductDTO | null>(null);
  const [editProdName, setEditProdName] = useState('');
  const [editProdSku, setEditProdSku] = useState('');
  const [editProdDemand, setEditProdDemand] = useState(100);
  const [editProdRatio, setEditProdRatio] = useState(0.5);

  if (!project) return null;

  const toggleDay = (arr: number[], d: number) =>
    arr.includes(d) ? arr.filter((x) => x !== d) : [...arr, d].sort((a, b) => a - b);

  const calcHours = (list: ShiftWindow[]) =>
    list.reduce((acc, w) => {
      if (Math.abs(w.end_hour - w.start_hour) < 1e-6) return acc;
      const span =
        w.end_hour > w.start_hour
          ? w.end_hour - w.start_hour
          : 24 - w.start_hour + w.end_hour;
      return acc + Math.max(0, span - (w.pause_minutes ?? 0) / 60);
    }, 0);

  const startEdit = (cal: ShiftCalendarDTO) => {
    setEditingCal(cal);
    setEditName(cal.name);
    setEditDays(cal.active_days ?? [1, 2, 3, 4, 5]);
    setEditShifts(
      cal.shifts.map((w) => ({
        start_hour: w.start_hour,
        end_hour: w.end_hour,
        pause_minutes: w.pause_minutes ?? 0,
      })),
    );
  };

  const handleSaveEdit = async () => {
    if (!editingCal || !editName.trim() || editShifts.length === 0) return;
    await updateShiftCalendar(editingCal.id, {
      name: editName.trim(),
      workdays_per_week: Math.max(1, editDays.length),
      active_days: editDays.length > 0 ? editDays : [1, 2, 3, 4, 5],
      shifts: editShifts,
    });
    setEditingCal(null);
  };

  const handleCreateCal = async () => {
    if (!calName.trim() || shifts.length === 0) return;
    await createShiftCalendar(
      calName.trim(),
      Math.max(1, activeDays.length),
      shifts,
      activeDays.length > 0 ? activeDays : [1, 2, 3, 4, 5],
    );
  };

  const handleCreateProd = async () => {
    if (!prodName.trim()) return;
    await createProduct(prodName.trim(), prodSku.trim(), prodDemand, prodRatio);
    setProdName('');
    setProdSku('');
  };

  const startEditProd = (pr: ProductDTO) => {
    setEditingProd(pr);
    setEditProdName(pr.name);
    setEditProdSku(pr.sku_code);
    setEditProdDemand(pr.daily_demand);
    setEditProdRatio(pr.mix_ratio);
  };

  const handleSaveProd = async () => {
    if (!editingProd || !editProdName.trim()) return;
    await updateProduct(editingProd.id, {
      name: editProdName.trim(),
      sku_code: editProdSku.trim(),
      daily_demand: editProdDemand,
      mix_ratio: editProdRatio,
    });
    setEditingProd(null);
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title-row">
            <CalendarClock size={16} />
            <strong>项目班次日历与产品族管理 — {project.name}</strong>
          </div>
          <button type="button" className="icon-btn-sm" onClick={onClose} title="关闭">
            <X size={16} />
          </button>
        </div>

        <div className="modal-tabs">
          <button
            type="button"
            className={`modal-tab ${tab === 'shifts' ? 'is-active' : ''}`}
            onClick={() => setTab('shifts')}
          >
            <CalendarClock size={14} /> 班次日历 ({project.shift_calendars.length})
          </button>
          <button
            type="button"
            className={`modal-tab ${tab === 'products' ? 'is-active' : ''}`}
            onClick={() => setTab('products')}
          >
            <PackagePlus size={14} /> 产品族与混线占比 ({project.products.length})
          </button>
        </div>

        <div className="modal-body">
          {tab === 'shifts' ? (
            <div className="res-mgr-grid">
              <div className="res-mgr-list">
                <h4>现有班次日历（可在节点属性中直接绑定）</h4>
                {project.shift_calendars.map((cal) => (
                  <div key={cal.id} className="res-mgr-item">
                    <div className="res-mgr-item-top">
                      <strong>{cal.name}</strong>
                      <div className="res-mgr-item-actions">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => startEdit(cal)}
                        >
                          编辑
                        </button>
                        <button
                          type="button"
                          className="icon-btn-sm"
                          onClick={() => void deleteShiftCalendar(cal.id)}
                          title="删除班次日历"
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                    <div className="res-mgr-item-meta">
                      <span>日净工时 {(cal.daily_working_sec / 3600).toFixed(2)} 小时</span>
                      <span>每周 {cal.workdays_per_week} 天</span>
                      <span>
                        时段：
                        {cal.shifts
                          .map(
                            (w) =>
                              `${w.start_hour}:00-${w.end_hour}:00${w.end_hour < w.start_hour ? '(跨夜)' : ''}${
                                (w.pause_minutes ?? 0) > 0 ? `(休${w.pause_minutes}分)` : ''
                              }`,
                          )
                          .join(' / ')}
                      </span>
                    </div>
                  </div>
                ))}

                {editingCal && (
                    <div className="res-mgr-edit-card">
                      <h5>正在编辑：{editingCal.name}</h5>
                      <div className="hint-text">支持跨零点夜班（如 22:00 – 06:00），班次之间不可重叠</div>
                    <label className="field-row">
                      <span>日历名称</span>
                      <input
                        type="text"
                        className="text-input"
                        value={editName}
                        onChange={(e) => setEditName(e.target.value)}
                      />
                    </label>
                    <div className="weekday-chips">
                      {WEEKDAYS.map((wd) => (
                        <button
                          key={wd.num}
                          type="button"
                          className={`day-chip ${editDays.includes(wd.num) ? 'is-on' : ''}`}
                          onClick={() => setEditDays((prev) => toggleDay(prev, wd.num))}
                        >
                          {wd.label}
                        </button>
                      ))}
                    </div>
                    {editShifts.map((sw, idx) => (
                      <div key={idx} className="shift-row-edit">
                        <input
                          type="number"
                          step={0.5}
                          min={0}
                          max={23.5}
                          value={sw.start_hour}
                          onChange={(e) =>
                            setEditShifts((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, start_hour: Number(e.target.value) || 0 } : x,
                              ),
                            )
                          }
                          title="开始小时"
                        />
                        <span>→</span>
                        <input
                          type="number"
                          step={0.5}
                          min={0}
                          max={24}
                          value={sw.end_hour}
                          onChange={(e) =>
                            setEditShifts((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, end_hour: Number(e.target.value) } : x,
                              ),
                            )
                          }
                          title="结束小时"
                        />
                        <input
                          type="number"
                          step={5}
                          min={0}
                          max={300}
                          value={sw.pause_minutes ?? 0}
                          onChange={(e) =>
                            setEditShifts((prev) =>
                              prev.map((x, i) =>
                                i === idx
                                  ? { ...x, pause_minutes: Number(e.target.value) || 0 }
                                  : x,
                              ),
                            )
                          }
                          title="工间休息(分钟)"
                        />
                        <span>分休</span>
                        {editShifts.length > 1 && (
                          <button
                            type="button"
                            className="icon-btn-sm"
                            onClick={() =>
                              setEditShifts((prev) => prev.filter((_, i) => i !== idx))
                            }
                          >
                            <Trash2 size={12} />
                          </button>
                        )}
                      </div>
                    ))}
                    <div className="res-mgr-form-actions">
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() =>
                          setEditShifts((prev) => [
                            ...prev,
                            { start_hour: 14, end_hour: 22, pause_minutes: 30 },
                          ])
                        }
                      >
                        <Plus size={12} /> 增设班段
                      </button>
                      <button type="button" className="btn-primary" onClick={() => void handleSaveEdit()}>
                        <Save size={12} /> 保存修改 ({calcHours(editShifts).toFixed(1)}h/天)
                      </button>
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => setEditingCal(null)}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </div>

              <div className="res-mgr-create">
                <h4>新建班次日历</h4>
                <div className="hint-text">支持跨零点夜班（如 22:00 – 06:00），班次之间不可重叠</div>
                <label className="field-row">
                  <span>名称</span>
                  <input
                    type="text"
                    className="text-input"
                    value={calName}
                    onChange={(e) => setCalName(e.target.value)}
                  />
                </label>
                <div className="weekday-chips">
                  {WEEKDAYS.map((wd) => (
                    <button
                      key={wd.num}
                      type="button"
                      className={`day-chip ${activeDays.includes(wd.num) ? 'is-on' : ''}`}
                      onClick={() => setActiveDays((prev) => toggleDay(prev, wd.num))}
                    >
                      {wd.label}
                    </button>
                  ))}
                </div>
                {shifts.map((sw, idx) => (
                  <div key={idx} className="shift-row-edit">
                    <input
                      type="number"
                      step={0.5}
                      min={0}
                      max={23.5}
                      value={sw.start_hour}
                      onChange={(e) =>
                        setShifts((prev) =>
                          prev.map((x, i) =>
                            i === idx ? { ...x, start_hour: Number(e.target.value) || 0 } : x,
                          ),
                        )
                      }
                    />
                    <span>→</span>
                    <input
                      type="number"
                      step={0.5}
                      min={0}
                      max={24}
                      value={sw.end_hour}
                      onChange={(e) =>
                        setShifts((prev) =>
                          prev.map((x, i) =>
                            i === idx ? { ...x, end_hour: Number(e.target.value) } : x,
                          ),
                        )
                      }
                    />
                    <input
                      type="number"
                      step={5}
                      min={0}
                      max={300}
                      value={sw.pause_minutes ?? 0}
                      onChange={(e) =>
                        setShifts((prev) =>
                          prev.map((x, i) =>
                            i === idx ? { ...x, pause_minutes: Number(e.target.value) || 0 } : x,
                          ),
                        )
                      }
                    />
                    <span>分休</span>
                    {shifts.length > 1 && (
                      <button
                        type="button"
                        className="icon-btn-sm"
                        onClick={() => setShifts((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        <Trash2 size={12} />
                      </button>
                    )}
                  </div>
                ))}
                <div className="res-mgr-form-actions">
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() =>
                      setShifts((prev) => [
                        ...prev,
                        { start_hour: 18, end_hour: 22, pause_minutes: 0 },
                      ])
                    }
                  >
                    <Plus size={12} /> 加班段
                  </button>
                  <button type="button" className="btn-primary" onClick={() => void handleCreateCal()}>
                    <Plus size={12} /> 创建日历 ({calcHours(shifts).toFixed(1)}h/天)
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div className="res-mgr-grid">
              <div className="res-mgr-list">
                <h4>现有产品族（供换型矩阵与混线仿真引用）</h4>
                {project.products.map((pr) => (
                  <div key={pr.id} className="res-mgr-item">
                    <div className="res-mgr-item-top">
                      <strong>
                        {pr.name} {pr.sku_code ? `(${pr.sku_code})` : ''}
                      </strong>
                      <div className="res-mgr-item-actions">
                        <button
                          type="button"
                          className="btn-secondary"
                          onClick={() => startEditProd(pr)}
                        >
                          编辑
                        </button>
                        <button
                          type="button"
                          className="icon-btn-sm"
                          onClick={() => void deleteProduct(pr.id)}
                          title="删除产品族"
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                    <div className="res-mgr-item-meta">
                      <span>日需求 {pr.daily_demand} 件</span>
                      <span>混线权重 {(pr.mix_ratio * 100).toFixed(0)}%</span>
                    </div>
                  </div>
                ))}

                {editingProd && (
                  <div className="res-mgr-edit-card">
                    <h5>正在编辑：{editingProd.name}</h5>
                    <div className="hint-text">
                      改名会影响节点引用（产品名、多产品明细与换型矩阵）；仍被引用时保存会先提示确认，再同步迁移
                    </div>
                    <label className="field-row">
                      <span>产品名称</span>
                      <input
                        type="text"
                        className="text-input"
                        value={editProdName}
                        onChange={(e) => setEditProdName(e.target.value)}
                      />
                    </label>
                    <label className="field-row">
                      <span>SKU 编码</span>
                      <input
                        type="text"
                        className="text-input"
                        value={editProdSku}
                        onChange={(e) => setEditProdSku(e.target.value)}
                      />
                    </label>
                    <label className="field-row">
                      <span>日需求 (件)</span>
                      <input
                        type="number"
                        className="num-input"
                        value={editProdDemand}
                        onChange={(e) => setEditProdDemand(Number(e.target.value) || 100)}
                      />
                    </label>
                    <label className="field-row">
                      <span>混线比例 (0–1)</span>
                      <input
                        type="number"
                        step="any"
                        min={0.01}
                        max={1}
                        className="num-input"
                        value={editProdRatio}
                        onChange={(e) => setEditProdRatio(Number(e.target.value) || 0.5)}
                      />
                    </label>
                    <div className="res-mgr-form-actions">
                      <button
                        type="button"
                        className="btn-primary"
                        onClick={() => void handleSaveProd()}
                      >
                        <Save size={12} /> 保存修改
                      </button>
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => setEditingProd(null)}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </div>
              <div className="res-mgr-create">
                <h4>新建产品族</h4>
                <label className="field-row">
                  <span>产品名称</span>
                  <input
                    type="text"
                    className="text-input"
                    placeholder="如：型号 B"
                    value={prodName}
                    onChange={(e) => setProdName(e.target.value)}
                  />
                </label>
                <label className="field-row">
                  <span>SKU 编码</span>
                  <input
                    type="text"
                    className="text-input"
                    placeholder="如：SKU-B"
                    value={prodSku}
                    onChange={(e) => setProdSku(e.target.value)}
                  />
                </label>
                <label className="field-row">
                  <span>日需求 (件)</span>
                  <input
                    type="number"
                    className="num-input"
                    value={prodDemand}
                    onChange={(e) => setProdDemand(Number(e.target.value) || 100)}
                  />
                </label>
                <label className="field-row">
                  <span>混线比例 (0–1)</span>
                  <input
                    type="number"
                    step="any"
                    min={0.01}
                    max={1}
                    className="num-input"
                    value={prodRatio}
                    onChange={(e) => setProdRatio(Number(e.target.value) || 0.5)}
                  />
                </label>
                <button type="button" className="btn-primary" onClick={() => void handleCreateProd()}>
                  <Plus size={12} /> 添加产品族
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
