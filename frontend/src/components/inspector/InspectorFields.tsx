import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowRightLeft,
  Building2,
  CalendarRange,
  Cpu,
  Factory,
  GitMerge,
  Layers,
  MessageSquare,
  MoveHorizontal,
  Plus,
  Sparkles,
  Timer,
  Trash2,
  Truck,
  UserCheck,
  Users,
} from 'lucide-react';
import { useVsmStore } from '../../store/useVsmStore';
import type {
  DataSourceKind,
  ExitStrategy,
  ForeignOrderEntry,
  MeasurementPointKind,
  ProductEntry,
  VsmNodeData,
} from '../../types/vsm';
import {
  TIME_UNITS,
  readTimeUnit,
  secToUnit,
  unitLabel,
  unitToSec,
  writeTimeUnit,
} from '../../utils/timeUnits';
import type { TimeUnit } from '../../utils/timeUnits';

export const RECORD_ONLY_TITLE =
  '该字段仅作台账记录保存，暂不参与静态 KPI、离散仿真或韧性计算';

export const NODE_TYPE_META: Record<
  string,
  { name: string; tone: string; icon: typeof Factory }
> = {
  process: { name: '生产工序', tone: 'is-process', icon: Factory },
  assembly_process: { name: '组装工序', tone: 'is-process', icon: GitMerge },
  lead_process: { name: '通过时间工序', tone: 'is-process', icon: Timer },
  inventory: { name: '库存 / 缓冲', tone: 'is-inventory', icon: AlertTriangle },
  fifo_lane: { name: 'FIFO 通道', tone: 'is-fifo', icon: ArrowRightLeft },
  supermarket: { name: '拉动超市', tone: 'is-supermarket', icon: Layers },
  supplier: { name: '供应商', tone: 'is-supplier', icon: Building2 },
  customer: { name: '客户', tone: 'is-customer', icon: Users },
  control: { name: '生产控制中心', tone: 'is-control', icon: Cpu },
  transport_node: { name: '外部物流运输', tone: 'is-transport', icon: Truck },
  internal_transport: { name: '内部搬运', tone: 'is-transport', icon: MoveHorizontal },
  heijunka: { name: '均衡箱 OXOX', tone: 'is-control', icon: CalendarRange },
  kaizen: { name: 'Kaizen 改善贴', tone: 'is-kaizen', icon: Sparkles },
  comment: { name: '现场批注', tone: 'is-annotation', icon: MessageSquare },
  worker_pool: { name: '共享工人池', tone: 'is-customer', icon: UserCheck },
};

export function RecordOnlyTag() {
  return (
    <span className="record-only-tag" title={RECORD_ONLY_TITLE}>
      仅记录
    </span>
  );
}

export function NumField({
  label,
  value,
  onChange,
  step = 'any',
  min = 0,
  recordOnly = false,
}: {
  label: string;
  value: number | undefined;
  onChange: (v: number) => void;
  step?: number | 'any';
  min?: number;
  recordOnly?: boolean;
}) {
  const [draft, setDraft] = useState<string>(String(value ?? 0));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) {
      setDraft(String(value ?? 0));
    }
  }, [value, focused]);

  const effectiveStep =
    typeof step === 'number' && min > 0 && step > 1 && min % step !== 0 ? 'any' : step;

  return (
    <label
      className={`field-row ${recordOnly ? 'field-record-only' : ''}`}
      title={recordOnly ? RECORD_ONLY_TITLE : undefined}
    >
      <span>
        {label}
        {recordOnly && <RecordOnlyTag />}
      </span>
      <input
        type="number"
        className="text-input tabular-nums"
        value={focused ? draft : (value ?? 0)}
        step={effectiveStep}
        min={min}
        onFocus={() => {
          setFocused(true);
          setDraft(String(value ?? 0));
        }}
        onChange={(e) => {
          const raw = e.target.value;
          setDraft(raw);
          if (raw.trim() === '') return;
          const parsed = Number(raw);
          if (!Number.isNaN(parsed)) {
            onChange(parsed);
          }
        }}
        onBlur={() => {
          setFocused(false);
          const parsed = Number(draft);
          if (draft.trim() === '' || Number.isNaN(parsed)) {
            const fallback = Math.max(min, value ?? min);
            setDraft(String(fallback));
            onChange(fallback);
          } else {
            const clamped = Math.max(min, parsed);
            setDraft(String(clamped));
            if (clamped !== parsed) {
              onChange(clamped);
            }
          }
        }}
      />
    </label>
  );
}

/**
 * 秒族时间字段（#36 阶段 1）：录入与展示单位可选（秒 / 分钟 / 小时 / 天），存储始终为秒。
 * 默认单位为秒，此时标签与 `NumField` 完全一致（如「周期 CT (秒)」），既有选择器与断言不受影响；
 * 单位偏好只写本地存储，不落库。失焦时只按存储值重算展示，不把四舍五入后的显示值写回。
 */
export function TimeNumField({
  label,
  fieldKey,
  value,
  onChange,
  step = 'any',
  min = 0,
  recordOnly = false,
}: {
  label: string;
  fieldKey: string;
  value: number | undefined;
  onChange: (sec: number) => void;
  step?: number | 'any';
  min?: number;
  recordOnly?: boolean;
}) {
  const [unit, setUnit] = useState<TimeUnit>(() => readTimeUnit(fieldKey));
  const [draft, setDraft] = useState('');
  const [focused, setFocused] = useState(false);

  const shown = secToUnit(value ?? 0, unit);

  return (
    <div className="time-field">
      <label
        className={`field-row ${recordOnly ? 'field-record-only' : ''}`}
        title={recordOnly ? RECORD_ONLY_TITLE : undefined}
      >
        <span>
          {label} ({unitLabel(unit)})
          {recordOnly && <RecordOnlyTag />}
        </span>
        <input
          type="number"
          className="text-input tabular-nums"
          value={focused ? draft : shown}
          step={unit === 'sec' ? step : 'any'}
          min={min}
          onFocus={() => {
            setFocused(true);
            setDraft(String(shown));
          }}
          onChange={(e) => {
            const raw = e.target.value;
            setDraft(raw);
            if (raw.trim() === '') return;
            const parsed = Number(raw);
            if (!Number.isNaN(parsed)) onChange(unitToSec(parsed, unit));
          }}
          onBlur={() => {
            setFocused(false);
            const parsed = Number(draft);
            if (draft.trim() !== '' && !Number.isNaN(parsed)) {
              const clamped = Math.max(min, parsed);
              if (clamped !== parsed) onChange(unitToSec(clamped, unit));
            }
          }}
        />
      </label>
      <select
        className="select-input time-unit-select"
        aria-label={`${label} 单位`}
        value={unit}
        onChange={(e) => {
          const next = e.target.value as TimeUnit;
          setUnit(next);
          writeTimeUnit(fieldKey, next);
        }}
      >
        {TIME_UNITS.map((u) => (
          <option key={u.value} value={u.value}>
            {u.label}
          </option>
        ))}
      </select>
    </div>
  );
}

export function ShiftCalendarSelect({
  nodeId,
  calId,
}: {
  nodeId: string;
  calId?: string;
}) {
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const shiftCalendars =
    projects.find((p) => p.id === currentProjectId)?.shift_calendars ?? [];

  return (
    <label className="field-row">
      <span>班次日历</span>
      <select
        className="select-input"
        value={calId ?? ''}
        onChange={(e) =>
          updateNodeData(nodeId, { shiftCalendarId: e.target.value || undefined })
        }
      >
        <option value="">默认继承方案日历</option>
        {shiftCalendars.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name} ({(c.daily_working_sec / 3600).toFixed(1)}h/天)
          </option>
        ))}
      </select>
    </label>
  );
}

export function MeasurementPointSelect({
  nodeId,
  val,
}: {
  nodeId: string;
  val?: MeasurementPointKind;
}) {
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  return (
    <label className="field-row">
      <span>度量起终点标记</span>
      <select
        className="select-input"
        value={val ?? 'none'}
        onChange={(e) =>
          updateNodeData(nodeId, { measurementPoint: e.target.value as MeasurementPointKind })
        }
      >
        <option value="none">未标记（全线默认）</option>
        <option value="start">度量起点 ▶</option>
        <option value="end">度量终点 ◀</option>
        <option value="both">单点起终点 ▶◀</option>
      </select>
    </label>
  );
}

export function ExitStrategySelect({
  nodeId,
  val,
}: {
  nodeId: string;
  val?: ExitStrategy;
}) {
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  return (
    <label className="field-row">
      <span>退出策略</span>
      <select
        className="select-input"
        value={val ?? 'first_free'}
        onChange={(e) =>
          updateNodeData(nodeId, { exitStrategy: e.target.value as ExitStrategy })
        }
      >
        <option value="first_free">第一个空闲继承者</option>
        <option value="cyclic">循环轮询</option>
        <option value="lowest_usage">最低占用率</option>
        <option value="start_with_1">从继承者 1 开始</option>
      </select>
    </label>
  );
}

export function DataSourceFields({
  nodeId,
  data,
}: {
  nodeId: string;
  data: VsmNodeData;
}) {
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  return (
    <div className="inspector-ds-box">
      <label className="field-row">
        <span>参数来源</span>
        <select
          className="select-input"
          value={data.dataSource ?? ''}
          onChange={(e) =>
            updateNodeData(nodeId, {
              dataSource: (e.target.value || undefined) as DataSourceKind | undefined,
            })
          }
        >
          <option value="">未标注</option>
          <option value="system_export">系统导出 (ERP/MES)</option>
          <option value="stopwatch">现场秒表实测</option>
          <option value="estimate">经验估算</option>
        </select>
      </label>
      <label className="field-row">
        <span>来源备注</span>
        <input
          type="text"
          className="text-input"
          placeholder="如：MES 30天均值 / 现场测10模"
          value={data.dataSourceNote ?? ''}
          onChange={(e) => updateNodeData(nodeId, { dataSourceNote: e.target.value })}
        />
      </label>
    </div>
  );
}

export function ProductEntriesEditor({
  nodeId,
  entries,
  mode,
}: {
  nodeId: string;
  entries: ProductEntry[] | undefined;
  mode: 'process' | 'buffer';
}) {
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const products = projects.find((p) => p.id === currentProjectId)?.products ?? [];

  const list = entries ?? [];
  const defaultName = products[0]?.name ?? '产品 A';
  // #36 阶段 2：多产品明细 CT 的录入 / 展示单位（存储仍为秒，偏好只存本地）
  const [ctUnit, setCtUnit] = useState<TimeUnit>(() =>
    readTimeUnit('productEntries.cycleTimeSec')
  );

  const addEntry = () => {
    const next: ProductEntry =
      mode === 'process'
        ? { productName: defaultName, cycleTimeSec: 45, yieldPct: 98 }
        : { productName: defaultName, quantity: 100 };
    updateNodeData(nodeId, { productEntries: [...list, next] });
  };

  const updateAt = (idx: number, patch: Partial<ProductEntry>) => {
    const next = list.map((row, i) => (i === idx ? { ...row, ...patch } : row));
    if (mode === 'buffer') {
      const sumQty = next.reduce((acc, r) => acc + Math.max(0, Number(r.quantity ?? 0)), 0);
      updateNodeData(nodeId, { productEntries: next, quantity: sumQty });
    } else {
      updateNodeData(nodeId, { productEntries: next });
    }
  };

  const removeAt = (idx: number) => {
    updateNodeData(nodeId, { productEntries: list.filter((_, i) => i !== idx) });
  };

  if (list.length === 0) {
    return (
      <div className="insp-empty-box">
        <strong>单一产品模式</strong>
        <span>添加多产品明细后，可按产品维护独立周期 CT 或分品库存数量。</span>
        <button type="button" className="btn-secondary prod-add-btn" onClick={addEntry}>
          <Plus size={12} /> 添加产品行
        </button>
      </div>
    );
  }

  return (
    <div className="prod-entries-box">
      <div className="prod-entries-head">
        <span>多产品明细表 ({list.length})</span>
        {mode === 'process' && (
          <select
            className="select-input time-unit-select"
            aria-label="多产品明细 CT 单位"
            value={ctUnit}
            onChange={(e) => {
              const next = e.target.value as TimeUnit;
              setCtUnit(next);
              writeTimeUnit('productEntries.cycleTimeSec', next);
            }}
          >
            {TIME_UNITS.map((u) => (
              <option key={u.value} value={u.value}>
                {u.label}
              </option>
            ))}
          </select>
        )}
        <button type="button" className="btn-secondary prod-add-btn" onClick={addEntry}>
          <Plus size={12} /> 添加行
        </button>
      </div>
      <div className="prod-entries-list">
        {list.map((row, idx) => (
          <div key={idx} className="prod-entry-row">
            <input
              type="text"
              list="vsm-product-list"
              value={row.productName}
              onChange={(e) => updateAt(idx, { productName: e.target.value })}
              placeholder="产品名"
            />
            {mode === 'process' ? (
              <>
                <input
                  type="number"
                  min={0}
                  value={secToUnit(row.cycleTimeSec ?? 45, ctUnit)}
                  onChange={(e) =>
                    updateAt(idx, {
                      cycleTimeSec: unitToSec(Number(e.target.value) || 0, ctUnit),
                    })
                  }
                  title={`该产品周期 CT (${unitLabel(ctUnit)})`}
                />
                <span className="prod-unit">{unitLabel(ctUnit)}</span>
              </>
            ) : (
              <>
                <input
                  type="number"
                  min={0}
                  value={row.quantity ?? 0}
                  onChange={(e) => updateAt(idx, { quantity: Number(e.target.value) || 0 })}
                  title="该产品库存数量 (件)"
                />
                <span className="prod-unit">件</span>
              </>
            )}
            <button type="button" className="icon-btn-sm" onClick={() => removeAt(idx)}>
              <Trash2 size={12} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ForeignOrdersEditor({
  nodeId,
  orders,
}: {
  nodeId: string;
  orders: ForeignOrderEntry[] | undefined;
}) {
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const list = orders ?? [];
  // #36 阶段 2 收尾：外部订单 CT 的录入 / 展示单位（存储仍为秒，偏好只存本地）
  const [ctUnit, setCtUnit] = useState<TimeUnit>(() => readTimeUnit('foreignOrders.cycleTimeSec'));
  const hasDemandCt = list.some((row) => (row.mode ?? 'demand_ct') === 'demand_ct');

  const addOrder = () => {
    const next: ForeignOrderEntry = {
      name: `外部订单 ${list.length + 1}`,
      mode: 'time_share',
      occupiedPct: 20,
    };
    updateNodeData(nodeId, { foreignOrders: [...list, next] });
  };

  const updateAt = (idx: number, patch: Partial<ForeignOrderEntry>) => {
    const next = list.map((row, i) => (i === idx ? { ...row, ...patch } : row));
    updateNodeData(nodeId, { foreignOrders: next });
  };

  const removeAt = (idx: number) => {
    updateNodeData(nodeId, { foreignOrders: list.filter((_, i) => i !== idx) });
  };

  return (
    <div className="prod-entries-box">
      <div className="prod-entries-head">
        <span>外部订单占用（共享机台 {list.length}）</span>
        {hasDemandCt && (
          <select
            className="select-input time-unit-select"
            aria-label="外部订单 CT 单位"
            value={ctUnit}
            onChange={(e) => {
              const next = e.target.value as TimeUnit;
              setCtUnit(next);
              writeTimeUnit('foreignOrders.cycleTimeSec', next);
            }}
          >
            {TIME_UNITS.map((u) => (
              <option key={u.value} value={u.value}>
                {u.label}
              </option>
            ))}
          </select>
        )}
        <button type="button" className="btn-secondary prod-add-btn" onClick={addOrder}>
          <Plus size={12} /> 添加占用
        </button>
      </div>
      {list.length === 0 ? (
        <div style={{ fontSize: 11, color: 'var(--color-text-muted)' }}>
          暂无外部订单占用；如该设备同时加工其它不纳入本图的产品族，可在此扣除日工时比例。
        </div>
      ) : (
        <div className="foreign-orders-list">
          {list.map((row, idx) => (
            <div key={idx} className="foreign-order-row">
              <div className="foreign-order-top">
                <input
                  type="text"
                  value={row.name}
                  onChange={(e) => updateAt(idx, { name: e.target.value })}
                  placeholder="外来工单名称"
                />
                <select
                  value={row.mode ?? 'demand_ct'}
                  onChange={(e) =>
                    updateAt(idx, {
                      mode: e.target.value as ForeignOrderEntry['mode'],
                      ...(e.target.value === 'time_share'
                        ? { occupiedPct: row.occupiedPct ?? 20 }
                        : {
                            dailyDemand: row.dailyDemand ?? 100,
                            cycleTimeSec: row.cycleTimeSec ?? 30,
                          }),
                    })
                  }
                >
                  <option value="time_share">按日占用%</option>
                  <option value="demand_ct">按日需+CT</option>
                </select>
                <button type="button" className="icon-btn-sm" onClick={() => removeAt(idx)}>
                  <Trash2 size={12} />
                </button>
              </div>
              <div className="foreign-order-params">
                {row.mode === 'time_share' ? (
                  <label>
                    <span>日占工时 %</span>
                    <input
                      type="number"
                      min={0}
                      max={99}
                      step="any"
                      value={row.occupiedPct ?? 0}
                      onChange={(e) =>
                        updateAt(idx, {
                          occupiedPct: Math.min(99, Math.max(0, Number(e.target.value) || 0)),
                        })
                      }
                    />
                  </label>
                ) : (
                  <>
                    <label>
                      <span>日需件数</span>
                      <input
                        type="number"
                        min={0}
                        step="any"
                        value={row.dailyDemand ?? 0}
                        onChange={(e) =>
                          updateAt(idx, { dailyDemand: Math.max(0, Number(e.target.value) || 0) })
                        }
                      />
                    </label>
                    <label>
                      <span>CT({unitLabel(ctUnit)})</span>
                      <input
                        type="number"
                        min={0}
                        step="any"
                        value={secToUnit(row.cycleTimeSec ?? 0, ctUnit)}
                        onChange={(e) =>
                          updateAt(idx, {
                            cycleTimeSec: Math.max(
                              0,
                              unitToSec(Number(e.target.value) || 0, ctUnit)
                            ),
                          })
                        }
                      />
                    </label>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
