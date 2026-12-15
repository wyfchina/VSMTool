import { useEffect, useState } from 'react';
import {
  ArrowLeftRight,
  Grid3x3,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  Trash2,
} from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type {
  AvailabilityBasis,
  DataSourceKind,
  ExitStrategy,
  FlowKind,
  ForeignOrderEntry,
  MeasurementPointKind,
  ProductEntry,
  SetupMatrix,
} from '../types/vsm';
import { FLOW_STYLE_META } from './edges/VsmEdge';
import { SetupMatrixModal } from './SetupMatrixModal';

const RECORD_ONLY_TITLE = '该字段仅作台账记录保存，暂不参与静态 KPI、离散仿真或韧性计算';

function RecordOnlyTag() {
  return (
    <span className="record-only-tag" title={RECORD_ONLY_TITLE}>
      仅记录
    </span>
  );
}

function NumField({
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
        className="text-input"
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

export function InspectorPanel() {
  const [showMatrixModal, setShowMatrixModal] = useState(false);
  const collapsed = useVsmStore((s) => s.inspectorCollapsed);
  const setCollapsed = useVsmStore((s) => s.setInspectorCollapsed);
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const updateAlternativeParams = useVsmStore((s) => s.updateAlternativeParams);
  const nodes = useVsmStore((s) => s.nodes);
  const edges = useVsmStore((s) => s.edges);
  const selectedNodeId = useVsmStore((s) => s.selectedNodeId);
  const selectedEdgeId = useVsmStore((s) => s.selectedEdgeId);
  const kpis = useVsmStore((s) => s.kpis);
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const updateEdgeData = useVsmStore((s) => s.updateEdgeData);
  const updateEdgeEndpoints = useVsmStore((s) => s.updateEdgeEndpoints);
  const reverseEdge = useVsmStore((s) => s.reverseEdge);
  const deleteSelected = useVsmStore((s) => s.deleteSelected);

  const selectedNode = nodes.find((n) => n.id === selectedNodeId);
  const selectedEdge = edges.find((e) => e.id === selectedEdgeId);

  const numInput = (
    label: string,
    value: number | undefined,
    onChange: (v: number) => void,
    step: number | 'any' = 1,
    min = 0,
    recordOnly = false,
  ) => (
    <NumField
      label={label}
      value={value}
      onChange={onChange}
      step={step}
      min={min}
      recordOnly={recordOnly}
    />
  );

  const project = projects.find((p) => p.id === currentProjectId);
  const shiftCalendars = project?.shift_calendars ?? [];
  const products = project?.products ?? [];

  const shiftCalendarSelect = (nodeId: string, calId?: string) => (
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

  const measurementPointSelect = (nodeId: string, val?: MeasurementPointKind) => (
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

  const exitStrategySelect = (nodeId: string, val?: ExitStrategy) => (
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

  const productEntriesEditor = (
    nodeId: string,
    entries: ProductEntry[] | undefined,
    mode: 'process' | 'buffer',
  ) => {
    const list = entries ?? [];
    const defaultName = products[0]?.name ?? '产品 A';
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
      const next = list.filter((_, i) => i !== idx);
      updateNodeData(nodeId, { productEntries: next });
    };

    return (
      <div className="prod-entries-box">
        <div className="prod-entries-head">
          <span>多产品明细表 ({list.length})</span>
          <button type="button" className="btn-secondary prod-add-btn" onClick={addEntry}>
            <Plus size={12} /> 添加行
          </button>
        </div>
        {list.length > 0 && (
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
                      value={row.cycleTimeSec ?? 45}
                      onChange={(e) => updateAt(idx, { cycleTimeSec: Number(e.target.value) || 0 })}
                      title="该产品周期 CT (秒)"
                    />
                    <span className="prod-unit">s</span>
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
        )}
      </div>
    );
  };

  const foreignOrdersEditor = (
    nodeId: string,
    orders: ForeignOrderEntry[] | undefined,
  ) => {
    const list = orders ?? [];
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
      const next = list.filter((_, i) => i !== idx);
      updateNodeData(nodeId, { foreignOrders: next });
    };

    return (
      <div className="prod-entries-box">
        <div className="prod-entries-head">
          <span>外部订单占用（共享机台 {list.length}）</span>
          <button type="button" className="btn-secondary prod-add-btn" onClick={addOrder}>
            <Plus size={12} /> 添加占用
          </button>
        </div>
        {list.length > 0 && (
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
                          : { dailyDemand: row.dailyDemand ?? 100, cycleTimeSec: row.cycleTimeSec ?? 30 }),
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
                          updateAt(idx, { occupiedPct: Math.min(99, Math.max(0, Number(e.target.value) || 0)) })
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
                        <span>CT(秒)</span>
                        <input
                          type="number"
                          min={0}
                          step="any"
                          value={row.cycleTimeSec ?? 0}
                          onChange={(e) =>
                            updateAt(idx, { cycleTimeSec: Math.max(0, Number(e.target.value) || 0) })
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
  };

  if (collapsed) {
    return (
      <button
        type="button"
        className="sidebar-collapsed-strip is-right"
        onClick={() => setCollapsed(false)}
        title="展开右侧属性栏"
      >
        <PanelRightOpen size={15} />
        <span>属性面板</span>
      </button>
    );
  }

  if (selectedNode) {
    const d = selectedNode.data;
    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <div className="inspector-title">节点参数</div>
            <div className="inspector-sub">
              类型：{selectedNode.type} · ID：{selectedNode.id}
            </div>
          </div>
          <div className="inspector-header-actions">
            <button type="button" className="icon-btn-danger" onClick={deleteSelected} title="删除节点">
              <Trash2 size={15} />
            </button>
            <button
              type="button"
              className="sidebar-toggle-btn"
              onClick={() => setCollapsed(true)}
              title="收起右侧属性栏"
            >
              <PanelRightClose size={15} />
            </button>
          </div>
        </div>

        <div className="inspector-body">
          <label className="field-row">
            <span>名称</span>
            <input
              type="text"
              className="text-input"
              value={d.label ?? ''}
              onChange={(e) => updateNodeData(selectedNode.id, { label: e.target.value })}
            />
          </label>

          {!['control', 'heijunka', 'kaizen', 'comment', 'worker_pool'].includes(
            selectedNode.type ?? '',
          ) && (
            <div className="inspector-ds-box">
              <label className="field-row">
                <span>参数来源</span>
                <select
                  className="select-input"
                  value={d.dataSource ?? ''}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, {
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
                  value={d.dataSourceNote ?? ''}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { dataSourceNote: e.target.value })
                  }
                />
              </label>
            </div>
          )}

          {(selectedNode.type === 'process' || selectedNode.type === 'assembly_process') && (
            <>
              <label className="field-row">
                <span>加工产品</span>
                <input
                  type="text"
                  className="text-input"
                  list="vsm-product-list"
                  value={d.productName ?? ''}
                  onChange={(e) => updateNodeData(selectedNode.id, { productName: e.target.value })}
                />
              </label>
              <label className="field-check">
                <input
                  type="checkbox"
                  checked={d.isValueAdding !== false}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { isValueAdding: e.target.checked })
                  }
                />
                <span>增值的（不勾选则计入 NVA，如收发货）</span>
              </label>
              {numInput('周期时间 CT (秒)', d.cycleTimeSec, (v) =>
                updateNodeData(selectedNode.id, { cycleTimeSec: v }),
              )}
              <label className="field-row">
                <span>换型时间模式</span>
                <select
                  className="select-input"
                  value={d.setupMode ?? 'simple'}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, {
                      setupMode: e.target.value as 'simple' | 'matrix',
                    })
                  }
                >
                  <option value="simple">单一固定换型时间</option>
                  <option value="matrix">产品二维换型矩阵</option>
                </select>
              </label>
              {d.setupMode === 'matrix' ? (
                <button
                  type="button"
                  className="action-btn"
                  onClick={() => setShowMatrixModal(true)}
                >
                  <Grid3x3 size={14} /> 编辑换型矩阵 ({Object.keys(d.setupMatrix ?? {}).length} 项)
                </button>
              ) : (
                numInput('换型时间 CO (秒)', d.changeoverTimeSec, (v) =>
                  updateNodeData(selectedNode.id, { changeoverTimeSec: v }),
                )
              )}
              {numInput(
                '生产批量 (件)',
                d.batchSize,
                (v) => updateNodeData(selectedNode.id, { batchSize: Math.max(1, v) }),
                10,
                1,
              )}
              {numInput(
                '转移批量 (件)',
                d.transferQuantity ?? 1,
                (v) => updateNodeData(selectedNode.id, { transferQuantity: Math.max(1, v) }),
                1,
                1,
                true,
              )}
              {numInput(
                'BOM 上游消耗倍率 (如 2:1)',
                d.bomMultiplier ?? (selectedNode.type === 'assembly_process' ? 2 : 1),
                (v) => updateNodeData(selectedNode.id, { bomMultiplier: Math.max(0.1, v) }),
                1,
                0.1,
              )}
              {edges.some(
                (edge) =>
                  edge.target === selectedNode.id &&
                  typeof edge.data?.bomMultiplier === 'number' &&
                  edge.data.bomMultiplier > 0,
              ) && (
                <div className="inspector-tip">
                  上游入线已单独配置支线 BOM 倍率，连线设置优先于此处。
                </div>
              )}
              {numInput(
                '并行机台数',
                d.machines,
                (v) => updateNodeData(selectedNode.id, { machines: Math.max(1, Math.round(v)) }),
                1,
                1,
              )}
              {numInput('工人数量', d.operators, (v) =>
                updateNodeData(selectedNode.id, { operators: Math.max(0, Math.round(v)) }),
              )}
              {numInput(
                '设备可用率 (%)',
                d.uptimePct,
                (v) => updateNodeData(selectedNode.id, { uptimePct: Math.min(100, Math.max(1, v)) }),
                1,
                1,
              )}
              <label className="field-row field-record-only" title={RECORD_ONLY_TITLE}>
                <span>
                  可用率基准
                  <RecordOnlyTag />
                </span>
                <select
                  className="select-input"
                  value={d.availabilityBasis ?? 'processing_time'}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, {
                      availabilityBasis: e.target.value as AvailabilityBasis,
                    })
                  }
                >
                  <option value="processing_time">加工时间 (ProcessingTime)</option>
                  <option value="operating_time">运行时间 (OperatingTime)</option>
                </select>
              </label>
              {numInput('平均修复时间 MTTR (秒)', d.mttrSec ?? 1200, (v) =>
                updateNodeData(selectedNode.id, { mttrSec: Math.max(0, v) }),
                60,
              )}
              {numInput(
                '一次良率 (%)',
                d.yieldPct,
                (v) => updateNodeData(selectedNode.id, { yieldPct: Math.min(100, Math.max(1, v)) }),
                0.5,
                1,
              )}
              {numInput(
                '报废率 SR (%) / 返工率 RR (%)',
                d.scrapRatePct ?? 0,
                (v) =>
                  updateNodeData(selectedNode.id, { scrapRatePct: Math.min(95, Math.max(0, v)) }),
                0.5,
              )}
              {numInput(
                '返工率 RR (%)',
                d.reworkRatePct ?? 0,
                (v) =>
                  updateNodeData(selectedNode.id, { reworkRatePct: Math.min(95, Math.max(0, v)) }),
                0.5,
              )}
              <label className="field-check">
                <input
                  type="checkbox"
                  checked={Boolean(d.reworkAtStation)}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { reworkAtStation: e.target.checked })
                  }
                />
                <span>在当工站返工</span>
              </label>
              {d.reworkAtStation && (
                <>
                  {numInput('最小返工时间 (秒)', d.minReworkSec ?? 30, (v) =>
                    updateNodeData(selectedNode.id, { minReworkSec: Math.max(0, v) }),
                  )}
                  {numInput('最大返工时间 (秒)', d.maxReworkSec ?? 40, (v) =>
                    updateNodeData(selectedNode.id, { maxReworkSec: Math.max(0, v) }),
                  )}
                </>
              )}
              <label className="field-check">
                <input
                  type="checkbox"
                  checked={Boolean(d.allBaseProdInStorageNecessary)}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, {
                      allBaseProdInStorageNecessary: e.target.checked,
                    })
                  }
                />
                <span>为订单开始的基础产品齐套存储</span>
              </label>
              {nodes.some((n) => n.type === 'worker_pool') && (
                <>
                  <label className="field-row">
                    <span>所属共享工人池</span>
                    <select
                      className="select-input"
                      value={d.sharedWorkerGroup ?? ''}
                      onChange={(e) =>
                        updateNodeData(selectedNode.id, {
                          sharedWorkerGroup: e.target.value || undefined,
                        })
                      }
                    >
                      <option value="">独立配人（不使用共享池）</option>
                      {nodes
                        .filter((n) => n.type === 'worker_pool')
                        .map((wp) => (
                          <option key={wp.id} value={wp.id}>
                            {wp.data.label || wp.id} ({wp.data.totalWorkers ?? 1}人)
                          </option>
                        ))}
                    </select>
                  </label>
                  {d.sharedWorkerGroup &&
                    numInput(
                      '占工人池时间比例 (%)',
                      d.workingTimePortionPct ?? 50,
                      (v) =>
                        updateNodeData(selectedNode.id, {
                          workingTimePortionPct: Math.min(1000, Math.max(1, v)),
                        }),
                      5,
                      1,
                    )}
                </>
              )}
              {exitStrategySelect(selectedNode.id, d.exitStrategy)}
              {shiftCalendarSelect(selectedNode.id, d.shiftCalendarId)}
              {measurementPointSelect(selectedNode.id, d.measurementPoint)}
              {productEntriesEditor(selectedNode.id, d.productEntries, 'process')}
              {foreignOrdersEditor(selectedNode.id, d.foreignOrders)}
            </>
          )}

          {selectedNode.type === 'lead_process' && (
            <>
              {numInput('固定通过时间 (分钟)', d.leadTimeMin ?? 60, (v) =>
                updateNodeData(selectedNode.id, { leadTimeMin: Math.max(0, v) }),
                5,
              )}
              {numInput(
                '最大并行批次数',
                d.maxConcurrency ?? 20,
                (v) => updateNodeData(selectedNode.id, { maxConcurrency: Math.max(1, Math.round(v)) }),
                1,
                1,
              )}
              <label className="field-check">
                <input
                  type="checkbox"
                  checked={d.isValueAdding !== false}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { isValueAdding: e.target.checked })
                  }
                />
                <span>计入增值时间 (VA)</span>
              </label>
              {exitStrategySelect(selectedNode.id, d.exitStrategy)}
              {measurementPointSelect(selectedNode.id, d.measurementPoint)}
              {productEntriesEditor(selectedNode.id, d.productEntries, 'process')}
            </>
          )}

          {(selectedNode.type === 'inventory' || selectedNode.type === 'fifo_lane') && (
            <>
              <label className="field-row">
                <span>存储产品</span>
                <input
                  type="text"
                  className="text-input"
                  list="vsm-product-list"
                  value={d.productName ?? ''}
                  onChange={(e) => updateNodeData(selectedNode.id, { productName: e.target.value })}
                />
              </label>
              {numInput('当前库存数量 (件)', d.quantity, (v) =>
                updateNodeData(selectedNode.id, { quantity: Math.max(0, v) }),
              )}
              {numInput('存储前的延期时间 (秒)', d.delayTimeSec ?? 0, (v) =>
                updateNodeData(selectedNode.id, { delayTimeSec: Math.max(0, v) }),
                60,
              )}
              {numInput(
                '运载物容量上限 (-1 表无限)',
                d.maxCapacity ?? -1,
                (v) => updateNodeData(selectedNode.id, { maxCapacity: v }),
                50,
                -1,
              )}
              <label className="field-check">
                <input
                  type="checkbox"
                  checked={Boolean(d.isFifo)}
                  onChange={(e) => updateNodeData(selectedNode.id, { isFifo: e.target.checked })}
                />
                <span>FIFO 先进先出通道</span>
              </label>
              {exitStrategySelect(selectedNode.id, d.exitStrategy)}
              {measurementPointSelect(selectedNode.id, d.measurementPoint)}
              {productEntriesEditor(selectedNode.id, d.productEntries, 'buffer')}
            </>
          )}

          {selectedNode.type === 'supermarket' && (
            <>
              <label className="field-row">
                <span>存储产品</span>
                <input
                  type="text"
                  className="text-input"
                  list="vsm-product-list"
                  value={d.productName ?? ''}
                  onChange={(e) => updateNodeData(selectedNode.id, { productName: e.target.value })}
                />
              </label>
              {numInput('当前库存数量 (件)', d.quantity, (v) =>
                updateNodeData(selectedNode.id, { quantity: Math.max(0, v) }),
              )}
              {numInput('最大库存容量 (件)', d.maxCapacity, (v) =>
                updateNodeData(selectedNode.id, { maxCapacity: v, maxStock: v }),
                50,
                -1,
              )}
              {numInput('安全库存 (件)', d.safetyStock, (v) =>
                updateNodeData(selectedNode.id, { safetyStock: Math.max(0, v) }),
              )}
              {numInput('补货触发点 (件)', d.reorderPoint, (v) =>
                updateNodeData(selectedNode.id, { reorderPoint: Math.max(0, v) }),
              )}
              {numInput('看板张数', d.kanbanCards, (v) =>
                updateNodeData(selectedNode.id, { kanbanCards: Math.max(0, Math.round(v)) }),
              )}
              {numInput('存储前延期时间 (秒)', d.delayTimeSec ?? 0, (v) =>
                updateNodeData(selectedNode.id, { delayTimeSec: Math.max(0, v) }),
              )}
              {numInput('再订购检查间隔 (秒)', d.stockCheckIntervalSec ?? 0, (v) =>
                updateNodeData(selectedNode.id, { stockCheckIntervalSec: Math.max(0, v) }),
              )}
              {exitStrategySelect(selectedNode.id, d.exitStrategy)}
              {measurementPointSelect(selectedNode.id, d.measurementPoint)}
              {productEntriesEditor(selectedNode.id, d.productEntries, 'buffer')}
            </>
          )}

          {selectedNode.type === 'supplier' && (
            <>
              <label className="field-row">
                <span>供应产品</span>
                <input
                  type="text"
                  className="text-input"
                  list="vsm-product-list"
                  value={d.productName ?? ''}
                  onChange={(e) => updateNodeData(selectedNode.id, { productName: e.target.value })}
                />
              </label>
              {numInput(
                '包装批量 (件)',
                d.packagingSize ?? d.batchSize ?? 500,
                (v) => updateNodeData(selectedNode.id, { packagingSize: Math.max(1, v) }),
                1,
                0,
                true,
              )}
              {numInput(
                '补货时间 (秒)',
                d.restockingTimeSec ?? 3600,
                (v) => updateNodeData(selectedNode.id, { restockingTimeSec: Math.max(0, v) }),
                60,
                0,
                true,
              )}
              <label className="field-check field-record-only" title={RECORD_ONLY_TITLE}>
                <input
                  type="checkbox"
                  checked={Boolean(d.restockingTimePerOrder)}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { restockingTimePerOrder: e.target.checked })
                  }
                />
                <span>
                  按订单计算的补货时间
                  <RecordOnlyTag />
                </span>
              </label>
              {numInput('送货频次 (天/次)', d.deliveryFrequencyDays, (v) =>
                updateNodeData(selectedNode.id, { deliveryFrequencyDays: Math.max(0.1, v) }),
                0.5,
              )}
              {numInput('送货批量 (件)', d.batchSize, (v) =>
                updateNodeData(selectedNode.id, { batchSize: Math.max(1, v) }),
              )}
              {numInput(
                '准交率 (%)',
                d.reliabilityPct,
                (v) => updateNodeData(selectedNode.id, { reliabilityPct: Math.min(100, Math.max(0, v)) }),
                1,
                0,
                true,
              )}
              {shiftCalendarSelect(selectedNode.id, d.shiftCalendarId)}
            </>
          )}

          {selectedNode.type === 'customer' && (
            <>
              {numInput(
                '日需求量 (件/天)',
                d.dailyDemand ?? currentAlternative?.customer_demand_per_day ?? 400,
                (v) => {
                  const nextVal = Math.max(1, v);
                  updateNodeData(selectedNode.id, { dailyDemand: nextVal });
                  const totalCustomerDemand = nodes.reduce((acc, n) => {
                    if (n.type !== 'customer') return acc;
                    return (
                      acc +
                      (n.id === selectedNode.id
                        ? nextVal
                        : Math.max(0, Number(n.data.dailyDemand ?? 0)))
                    );
                  }, 0);
                  updateAlternativeParams({
                    customer_demand_per_day: Math.max(1, totalCustomerDemand),
                  });
                },
                'any',
                1,
              )}
              {nodes.filter((n) => n.type === 'customer').length > 1 && (
                <div className="inspector-tip">
                  当前画布有多个客户节点，方案总日需求将自动汇总全部客户节点。
                </div>
              )}
              {numInput(
                '客户包装批量 (件)',
                d.packSize,
                (v) => updateNodeData(selectedNode.id, { packSize: Math.max(1, v) }),
                1,
                0,
                true,
              )}
              {numInput(
                '客户班次数',
                d.shiftCount,
                (v) => updateNodeData(selectedNode.id, { shiftCount: Math.max(1, Math.round(v)) }),
                1,
                0,
                true,
              )}
              {numInput('订单交付超时阈值 (小时, 0=不启用)', d.leadTimeThresholdHours ?? 0, (v) =>
                updateNodeData(selectedNode.id, { leadTimeThresholdHours: Math.max(0, v) }),
                1,
              )}
              {shiftCalendarSelect(selectedNode.id, d.shiftCalendarId)}
            </>
          )}

          {selectedNode.type === 'control' && (
            <>
              <label className="field-row">
                <span>系统类型</span>
                <select
                  className="select-input"
                  value={d.systemType ?? 'ERP'}
                  onChange={(e) => updateNodeData(selectedNode.id, { systemType: e.target.value })}
                >
                  <option value="ERP">ERP / MRP</option>
                  <option value="MES">MES</option>
                  <option value="APS">APS</option>
                  <option value="Manual">人工排程</option>
                </select>
              </label>
              <label className="field-row">
                <span>计划周期</span>
                <input
                  type="text"
                  className="text-input"
                  value={d.planningHorizon ?? ''}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { planningHorizon: e.target.value })
                  }
                />
              </label>
              {numInput('排程间隔 (小时, 0=实时)', d.dispositionIntervalHours ?? 0, (v) =>
                updateNodeData(selectedNode.id, { dispositionIntervalHours: Math.max(0, v) }),
                4,
              )}
              {numInput('额外计划批量 (件)', d.extraLotSize ?? 0, (v) =>
                updateNodeData(selectedNode.id, { extraLotSize: Math.max(0, Math.round(v)) }),
              )}
            </>
          )}

          {(selectedNode.type === 'transport_node' || selectedNode.type === 'internal_transport') && (
            <>
              {numInput('运输时间 (分钟)', d.transportationTimeMin ?? 30, (v) =>
                updateNodeData(selectedNode.id, {
                  transportationTimeMin: Math.max(0, v),
                  transitDays: Number((Math.max(0, v) / 1440).toFixed(4)),
                }),
                5,
              )}
              {numInput(
                '回程时间 (分钟)',
                d.wayBackTimeMin ?? 30,
                (v) => updateNodeData(selectedNode.id, { wayBackTimeMin: Math.max(0, v) }),
                5,
                0,
                true,
              )}
              {numInput(
                '运输设备数量 (辆)',
                d.numberOfTransporters ?? 1,
                (v) =>
                  updateNodeData(selectedNode.id, {
                    numberOfTransporters: Math.max(1, Math.round(v)),
                  }),
                1,
                1,
                true,
              )}
              {numInput(
                '每次运输载具容量 (个)',
                d.vehicleCapacity ?? 1,
                (v) => updateNodeData(selectedNode.id, { vehicleCapacity: Math.max(1, v) }),
                1,
                1,
                true,
              )}
              <label className="field-check field-record-only" title={RECORD_ONLY_TITLE}>
                <input
                  type="checkbox"
                  checked={d.useLoadingTimeout !== false}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { useLoadingTimeout: e.target.checked })
                  }
                />
                <span>
                  使用装载超时
                  <RecordOnlyTag />
                </span>
              </label>
              {d.useLoadingTimeout !== false &&
                numInput(
                  '首次装载后超时 (分钟)',
                  d.loadingTimeoutMin ?? 0,
                  (v) => updateNodeData(selectedNode.id, { loadingTimeoutMin: Math.max(0, v) }),
                  1,
                  0,
                  true,
                )}
              {numInput(
                '出发所需最少载具数 (-1 不起作用)',
                d.minCarriersForDeparture ?? -1,
                (v) => updateNodeData(selectedNode.id, { minCarriersForDeparture: Math.round(v) }),
                1,
                -1,
                true,
              )}
              {exitStrategySelect(selectedNode.id, d.exitStrategy)}
              {shiftCalendarSelect(selectedNode.id, d.shiftCalendarId)}
              {measurementPointSelect(selectedNode.id, d.measurementPoint)}
            </>
          )}

          {selectedNode.type === 'heijunka' && (
            <>
              <label className="field-row">
                <span>均衡间隔模式</span>
                <input
                  type="text"
                  className="text-input"
                  value={d.intervalText ?? ''}
                  onChange={(e) =>
                    updateNodeData(selectedNode.id, { intervalText: e.target.value })
                  }
                />
              </label>
              {numInput('节拍间隔 Pitch (秒)', d.pitchSec, (v) =>
                updateNodeData(selectedNode.id, { pitchSec: Math.max(10, v) }),
                60,
              )}
            </>
          )}

          {selectedNode.type === 'kaizen' && (
            <>
              <label className="field-row">
                <span>优先级</span>
                <select
                  className="select-input"
                  value={d.priority ?? '高'}
                  onChange={(e) => updateNodeData(selectedNode.id, { priority: e.target.value })}
                >
                  <option value="高">高优先级</option>
                  <option value="中">中优先级</option>
                  <option value="低">低优先级</option>
                </select>
              </label>
              <label className="field-row">
                <span>责任人</span>
                <input
                  type="text"
                  className="text-input"
                  value={d.owner ?? ''}
                  onChange={(e) => updateNodeData(selectedNode.id, { owner: e.target.value })}
                />
              </label>
              <label className="field-row">
                <span>改善动作说明</span>
                <textarea
                  className="text-input"
                  rows={3}
                  value={d.text ?? ''}
                  onChange={(e) => updateNodeData(selectedNode.id, { text: e.target.value })}
                />
              </label>
            </>
          )}

          {selectedNode.type === 'comment' && (
            <label className="field-row">
              <span>批注内容</span>
              <textarea
                className="text-input"
                rows={4}
                value={d.text ?? ''}
                onChange={(e) => updateNodeData(selectedNode.id, { text: e.target.value })}
              />
            </label>
          )}

          {selectedNode.type === 'worker_pool' && (() => {
            const pm = kpis?.worker_pool_metrics?.find((w) => w.pool_id === selectedNode.id);
            return (
              <>
                {numInput(
                  '共享池配置人数',
                  d.totalWorkers ?? 1,
                  (v) => updateNodeData(selectedNode.id, { totalWorkers: Math.max(1, Math.round(v)) }),
                  1,
                  1,
                )}
                <div className="worker-pool-summary">
                  <div>
                    <span>已分配总负荷：</span>
                    <strong className={pm?.overloaded ? 'text-danger' : 'text-ok'}>
                      {pm ? `${pm.allocated_pct.toFixed(1)}%` : '0%'}
                    </strong>
                  </div>
                  <div>
                    <span>折合需求人数：</span>
                    <strong>{pm ? `${pm.required_headcount.toFixed(2)} 人` : '0 人'}</strong>
                  </div>
                  <div>
                    <span>关联工序：</span>
                    <span>
                      {pm && pm.assigned_processes.length > 0
                        ? pm.assigned_processes.join('、')
                        : '暂无关联（可在工序属性或连线绑定）'}
                    </span>
                  </div>
                </div>
              </>
            );
          })()}
        </div>
        <datalist id="vsm-product-list">
          {products.map((p) => (
            <option key={p.id} value={p.name} />
          ))}
        </datalist>
        {showMatrixModal &&
          (selectedNode.type === 'process' || selectedNode.type === 'assembly_process') && (
          <SetupMatrixModal
            nodeLabel={String(d.label ?? selectedNode.id)}
            products={products}
            initialMatrix={(d.setupMatrix as SetupMatrix | undefined) ?? {}}
            onSave={(matrix) =>
              updateNodeData(selectedNode.id, { setupMatrix: matrix, setupMode: 'matrix' })
            }
            onClose={() => setShowMatrixModal(false)}
          />
        )}
      </aside>
    );
  }

  if (selectedEdge) {
    const d = selectedEdge.data ?? { flowKind: 'push' as FlowKind };
    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <div className="inspector-title">连线参数</div>
            <div className="inspector-sub">
              {selectedEdge.source} → {selectedEdge.target}
            </div>
          </div>
          <div className="inspector-header-actions">
            <button type="button" className="icon-btn-danger" onClick={deleteSelected} title="删除连线">
              <Trash2 size={15} />
            </button>
            <button
              type="button"
              className="sidebar-toggle-btn"
              onClick={() => setCollapsed(true)}
              title="收起右侧属性栏"
            >
              <PanelRightClose size={15} />
            </button>
          </div>
        </div>

        <div className="inspector-body">
          <label className="field-row">
            <span>连线源头 (Source)</span>
            <select
              className="select-input"
              value={selectedEdge.source}
              onChange={(e) =>
                updateEdgeEndpoints(selectedEdge.id, { source: e.target.value })
              }
            >
              {nodes.map((n) => (
                <option key={n.id} value={n.id} disabled={n.id === selectedEdge.target}>
                  {String(n.data.label ?? n.id)} ({n.type})
                </option>
              ))}
            </select>
          </label>
          <label className="field-row">
            <span>连线尾部 (Target)</span>
            <select
              className="select-input"
              value={selectedEdge.target}
              onChange={(e) =>
                updateEdgeEndpoints(selectedEdge.id, { target: e.target.value })
              }
            >
              {nodes.map((n) => (
                <option key={n.id} value={n.id} disabled={n.id === selectedEdge.source}>
                  {String(n.data.label ?? n.id)} ({n.type})
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="action-btn"
            onClick={() => reverseEdge(selectedEdge.id)}
          >
            <ArrowLeftRight size={14} /> 反转连线方向
          </button>
          <label className="field-row">
            <span>流向类型</span>
            <select
              className="select-input"
              value={d.flowKind ?? 'push'}
              onChange={(e) =>
                updateEdgeData(selectedEdge.id, { flowKind: e.target.value as FlowKind })
              }
            >
              {Object.entries(FLOW_STYLE_META).map(([k, m]) => (
                <option key={k} value={k}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field-row">
            <span>连线标注</span>
            <input
              type="text"
              className="text-input"
              value={d.label ?? ''}
              onChange={(e) => updateEdgeData(selectedEdge.id, { label: e.target.value })}
            />
          </label>
          {d.flowKind === 'transport' &&
            numInput(
              '运输在途天数 (天)',
              d.transitDays,
              (v) => updateEdgeData(selectedEdge.id, { transitDays: Math.max(0, v) }),
              0.25,
            )}
          {(d.flowKind === 'push' || d.flowKind === 'pull' || d.flowKind === 'fifo') && (
            <label className="field-row">
              <span>支线 BOM 倍率 (空则继承下游)</span>
              <input
                type="number"
                className="num-input"
                min={0}
                step="any"
                placeholder="自动继承下游"
                value={d.bomMultiplier ?? ''}
                onChange={(e) => {
                  const raw = e.target.value.trim();
                  if (raw === '') {
                    updateEdgeData(selectedEdge.id, { bomMultiplier: undefined });
                    return;
                  }
                  const parsed = Number(raw);
                  if (!Number.isNaN(parsed)) {
                    updateEdgeData(selectedEdge.id, {
                      bomMultiplier: parsed > 0 ? Math.max(0.1, parsed) : undefined,
                    });
                  }
                }}
              />
            </label>
          )}
        </div>
      </aside>
    );
  }

  // 未选中元素时显示当前方案全局参数
  return (
    <aside className="inspector-panel">
      <div className="inspector-header">
        <div>
          <div className="inspector-title">方案全局参数</div>
          <div className="inspector-sub">点击画布节点或连线可编辑明细</div>
        </div>
        <div className="inspector-header-actions">
          <button
            type="button"
            className="sidebar-toggle-btn"
            onClick={() => setCollapsed(true)}
            title="收起右侧属性栏"
          >
            <PanelRightClose size={15} />
          </button>
        </div>
      </div>
      {currentAlternative && (
        <div className="inspector-body">
          <label className="field-row">
            <span>方案名称</span>
            <input
              type="text"
              className="text-input"
              value={currentAlternative.name}
              onChange={(e) => updateAlternativeParams({ name: e.target.value })}
            />
          </label>
          <label className="field-row">
            <span>方案说明</span>
            <textarea
              className="textarea-input"
              rows={3}
              value={currentAlternative.description}
              onChange={(e) => updateAlternativeParams({ description: e.target.value })}
            />
          </label>
          {numInput(
            '日客户需求量 (件/天)',
            currentAlternative.customer_demand_per_day,
            (v) => updateAlternativeParams({ customer_demand_per_day: Math.max(1, v) }),
            'any',
            1,
          )}
          {numInput(
            '日有效工时 (秒/天)',
            currentAlternative.available_time_sec_per_day,
            (v) => updateAlternativeParams({ available_time_sec_per_day: Math.max(60, v) }),
            600,
            60,
          )}
          <div className="inspector-tip">
            提示：当前日有效工时折合{' '}
            <strong>{(currentAlternative.available_time_sec_per_day / 3600).toFixed(2)} 小时</strong>
            ；修改任意参数后，顶部 KPI、底部时间阶梯线与山积图均实时重算。
          </div>
        </div>
      )}
    </aside>
  );
}
