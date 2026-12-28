import { useState } from 'react';
import * as Tabs from '@radix-ui/react-tabs';
import type { Node } from '@xyflow/react';
import { useVsmStore } from '../../store/useVsmStore';
import type { VsmNodeData } from '../../types/vsm';
import {
  DataSourceFields,
  ExitStrategySelect,
  MeasurementPointSelect,
  NumField,
  ProductEntriesEditor,
  RECORD_ONLY_TITLE,
  RecordOnlyTag,
  ShiftCalendarSelect,
  TimeNumField,
} from './InspectorFields';

function BufferWaitSummaryCard({ nodeId, qty }: { nodeId: string; qty: number }) {
  const kpis = useVsmStore((s) => s.kpis);
  const demand = useVsmStore((s) => s.currentAlternative?.customer_demand_per_day ?? 400);

  let days: number | null = null;
  if (kpis?.stream_timelines) {
    for (const st of kpis.stream_timelines) {
      const seg = st.segments.find((s) => s.id === nodeId);
      if (seg) {
        days = seg.duration_days;
        break;
      }
    }
  }
  if (days === null && kpis) {
    const seg = kpis.timeline_segments.find((s) => s.id === nodeId);
    if (seg) days = seg.duration_days;
  }
  const effectiveDays = days ?? (demand > 0 ? qty / demand : 0);
  const effDailyConsume = effectiveDays > 0 && qty > 0 ? qty / effectiveDays : demand;

  return (
    <div className="insp-calc-card">
      <div>
        <div className="insp-calc-lbl">库存等待天数</div>
        <div className="insp-calc-val">{effectiveDays.toFixed(2)} 天</div>
      </div>
      <div>
        <div className="insp-calc-lbl">折算日消耗口径</div>
        <div className="insp-calc-val" style={{ fontSize: 13 }}>
          {qty.toLocaleString('zh-CN')} ÷ {Math.round(effDailyConsume).toLocaleString('zh-CN')}
        </div>
      </div>
    </div>
  );
}

export function NodeSubInspector({
  node,
  nodes,
}: {
  node: Node<VsmNodeData>;
  nodes: Node<VsmNodeData>[];
}) {
  const [tab, setTab] = useState<'base' | 'ext'>('base');
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const updateAlternativeParams = useVsmStore((s) => s.updateAlternativeParams);
  const kpis = useVsmStore((s) => s.kpis);

  const d = node.data;
  const type = node.type ?? '';

  if (type === 'inventory' || type === 'fifo_lane') {
    const qty = Number(d.quantity ?? 0);
    return (
      <>
        <BufferWaitSummaryCard nodeId={node.id} qty={qty} />
        <Tabs.Root value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="insp-tabs-root">
          <Tabs.List className="insp-tabs-list">
            <Tabs.Trigger value="base" className="insp-tab-trigger">
              基本参数
            </Tabs.Trigger>
            <Tabs.Trigger value="ext" className="insp-tab-trigger">
              多产品与来源
            </Tabs.Trigger>
          </Tabs.List>

          <Tabs.Content value="base" className="insp-tab-content">
            <label className="field-row">
              <span>名称</span>
              <input
                type="text"
                className="text-input"
                value={d.label ?? ''}
                onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
              />
            </label>
            <label className="field-row">
              <span>存储产品</span>
              <input
                type="text"
                className="text-input"
                list="vsm-product-list"
                value={d.productName ?? ''}
                onChange={(e) => updateNodeData(node.id, { productName: e.target.value })}
              />
            </label>
            <div className="insp-grid-2">
              <NumField
                label="当前库存 (件)"
                value={d.quantity}
                onChange={(v) => updateNodeData(node.id, { quantity: Math.max(0, v) })}
              />
              <NumField
                label="容量上限 (-1 无限)"
                value={d.maxCapacity ?? -1}
                onChange={(v) => updateNodeData(node.id, { maxCapacity: v })}
                step={50}
                min={-1}
              />
            </div>
            <TimeNumField
              label="存储前的延期时间"
              fieldKey="delayTimeSec"
              value={d.delayTimeSec ?? 0}
              onChange={(v) => updateNodeData(node.id, { delayTimeSec: Math.max(0, v) })}
              step={60}
            />
            <label className="field-check">
              <input
                type="checkbox"
                checked={Boolean(d.isFifo)}
                onChange={(e) => updateNodeData(node.id, { isFifo: e.target.checked })}
              />
              <span>FIFO 先进先出通道</span>
            </label>
            <ExitStrategySelect nodeId={node.id} val={d.exitStrategy} />
            <MeasurementPointSelect nodeId={node.id} val={d.measurementPoint} />
          </Tabs.Content>

          <Tabs.Content value="ext" className="insp-tab-content">
            <ProductEntriesEditor nodeId={node.id} entries={d.productEntries} mode="buffer" />
            <DataSourceFields nodeId={node.id} data={d} />
          </Tabs.Content>
        </Tabs.Root>
      </>
    );
  }

  if (type === 'supermarket') {
    const qty = Number(d.quantity ?? 0);
    return (
      <>
        <BufferWaitSummaryCard nodeId={node.id} qty={qty} />
        <Tabs.Root value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="insp-tabs-root">
          <Tabs.List className="insp-tabs-list">
            <Tabs.Trigger value="base" className="insp-tab-trigger">
              基本与看板
            </Tabs.Trigger>
            <Tabs.Trigger value="ext" className="insp-tab-trigger">
              多产品与来源
            </Tabs.Trigger>
          </Tabs.List>

          <Tabs.Content value="base" className="insp-tab-content">
            <label className="field-row">
              <span>名称</span>
              <input
                type="text"
                className="text-input"
                value={d.label ?? ''}
                onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
              />
            </label>
            <label className="field-row">
              <span>存储产品</span>
              <input
                type="text"
                className="text-input"
                list="vsm-product-list"
                value={d.productName ?? ''}
                onChange={(e) => updateNodeData(node.id, { productName: e.target.value })}
              />
            </label>
            <div className="insp-grid-2">
              <NumField
                label="当前库存 (件)"
                value={d.quantity}
                onChange={(v) => updateNodeData(node.id, { quantity: Math.max(0, v) })}
              />
              <NumField
                label="最大容量 (件)"
                value={d.maxCapacity}
                onChange={(v) => updateNodeData(node.id, { maxCapacity: v, maxStock: v })}
                step={50}
                min={-1}
              />
              <NumField
                label="安全库存 (件)"
                value={d.safetyStock}
                onChange={(v) => updateNodeData(node.id, { safetyStock: Math.max(0, v) })}
              />
              <NumField
                label="补货触发点 (件)"
                value={d.reorderPoint}
                onChange={(v) => updateNodeData(node.id, { reorderPoint: Math.max(0, v) })}
              />
              <NumField
                label="看板张数"
                value={d.kanbanCards}
                onChange={(v) => updateNodeData(node.id, { kanbanCards: Math.max(0, Math.round(v)) })}
              />
              <TimeNumField
                label="检查间隔"
                fieldKey="stockCheckIntervalSec"
                value={d.stockCheckIntervalSec ?? 0}
                onChange={(v) => updateNodeData(node.id, { stockCheckIntervalSec: Math.max(0, v) })}
              />
            </div>
            <TimeNumField
              label="存储前延期时间"
              fieldKey="delayTimeSec"
              value={d.delayTimeSec ?? 0}
              onChange={(v) => updateNodeData(node.id, { delayTimeSec: Math.max(0, v) })}
            />
            <ExitStrategySelect nodeId={node.id} val={d.exitStrategy} />
            <MeasurementPointSelect nodeId={node.id} val={d.measurementPoint} />
          </Tabs.Content>

          <Tabs.Content value="ext" className="insp-tab-content">
            <ProductEntriesEditor nodeId={node.id} entries={d.productEntries} mode="buffer" />
            <DataSourceFields nodeId={node.id} data={d} />
          </Tabs.Content>
        </Tabs.Root>
      </>
    );
  }

  if (type === 'supplier') {
    return (
      <Tabs.Root value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="insp-tabs-root">
        <Tabs.List className="insp-tabs-list">
          <Tabs.Trigger value="base" className="insp-tab-trigger">
            供货参数
          </Tabs.Trigger>
          <Tabs.Trigger value="ext" className="insp-tab-trigger">
            台账与来源
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="base" className="insp-tab-content">
          <label className="field-row">
            <span>名称</span>
            <input
              type="text"
              className="text-input"
              value={d.label ?? ''}
              onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
            />
          </label>
          <label className="field-row">
            <span>供应产品</span>
            <input
              type="text"
              className="text-input"
              list="vsm-product-list"
              value={d.productName ?? ''}
              onChange={(e) => updateNodeData(node.id, { productName: e.target.value })}
            />
          </label>
          <div className="insp-grid-2">
            <NumField
              label="送货频次 (天/次)"
              value={d.deliveryFrequencyDays}
              onChange={(v) =>
                updateNodeData(node.id, { deliveryFrequencyDays: Math.max(0.1, v) })
              }
              step={0.5}
            />
            <NumField
              label="送货批量 (件)"
              value={d.batchSize}
              onChange={(v) => updateNodeData(node.id, { batchSize: Math.max(1, v) })}
            />
          </div>
          <ShiftCalendarSelect nodeId={node.id} calId={d.shiftCalendarId} />
        </Tabs.Content>

        <Tabs.Content value="ext" className="insp-tab-content">
          <div className="insp-grid-2">
            <NumField
              label="包装批量 (件)"
              value={d.packagingSize ?? d.batchSize ?? 500}
              onChange={(v) => updateNodeData(node.id, { packagingSize: Math.max(1, v) })}
              step={1}
              min={0}
              recordOnly
            />
            <NumField
              label="准交率 (%)"
              value={d.reliabilityPct}
              onChange={(v) =>
                updateNodeData(node.id, { reliabilityPct: Math.min(100, Math.max(0, v)) })
              }
              step={1}
              min={0}
              recordOnly
            />
          </div>
          <TimeNumField
            label="补货时间"
            fieldKey="restockingTimeSec"
            value={d.restockingTimeSec ?? 3600}
            onChange={(v) => updateNodeData(node.id, { restockingTimeSec: Math.max(0, v) })}
            step={60}
            min={0}
            recordOnly
          />
          <label className="field-check field-record-only" title={RECORD_ONLY_TITLE}>
            <input
              type="checkbox"
              checked={Boolean(d.restockingTimePerOrder)}
              onChange={(e) =>
                updateNodeData(node.id, { restockingTimePerOrder: e.target.checked })
              }
            />
            <span>
              按订单计算的补货时间
              <RecordOnlyTag />
            </span>
          </label>
          <DataSourceFields nodeId={node.id} data={d} />
        </Tabs.Content>
      </Tabs.Root>
    );
  }

  if (type === 'customer') {
    const customerCount = nodes.filter((n) => n.type === 'customer').length;
    return (
      <Tabs.Root value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="insp-tabs-root">
        <Tabs.List className="insp-tabs-list">
          <Tabs.Trigger value="base" className="insp-tab-trigger">
            需求与交付
          </Tabs.Trigger>
          <Tabs.Trigger value="ext" className="insp-tab-trigger">
            数据来源
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="base" className="insp-tab-content">
          <label className="field-row">
            <span>名称</span>
            <input
              type="text"
              className="text-input"
              value={d.label ?? ''}
              onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
            />
          </label>
          <NumField
            label="日需求量 (件/天)"
            value={d.dailyDemand ?? currentAlternative?.customer_demand_per_day ?? 400}
            onChange={(v) => {
              const nextVal = Math.max(1, v);
              updateNodeData(node.id, { dailyDemand: nextVal });
              const totalCustomerDemand = nodes.reduce((acc, n) => {
                if (n.type !== 'customer') return acc;
                return (
                  acc +
                  (n.id === node.id ? nextVal : Math.max(0, Number(n.data.dailyDemand ?? 0)))
                );
              }, 0);
              updateAlternativeParams({
                customer_demand_per_day: Math.max(1, totalCustomerDemand),
              });
            }}
            step="any"
            min={1}
          />
          {customerCount > 1 && (
            <div className="inspector-tip">
              当前画布有多个客户节点，方案总日需求将自动汇总全部客户节点。
            </div>
          )}
          <div className="insp-grid-2">
            <NumField
              label="客户包装批量 (件)"
              value={d.packSize}
              onChange={(v) => updateNodeData(node.id, { packSize: Math.max(1, v) })}
              step={1}
              min={0}
              recordOnly
            />
            <NumField
              label="客户班次数"
              value={d.shiftCount}
              onChange={(v) => updateNodeData(node.id, { shiftCount: Math.max(1, Math.round(v)) })}
              step={1}
              min={0}
              recordOnly
            />
          </div>
          <NumField
            label="订单交付超时阈值 (小时, 0=不启用)"
            value={d.leadTimeThresholdHours ?? 0}
            onChange={(v) => updateNodeData(node.id, { leadTimeThresholdHours: Math.max(0, v) })}
            step={1}
          />
          <ShiftCalendarSelect nodeId={node.id} calId={d.shiftCalendarId} />
        </Tabs.Content>

        <Tabs.Content value="ext" className="insp-tab-content">
          <DataSourceFields nodeId={node.id} data={d} />
        </Tabs.Content>
      </Tabs.Root>
    );
  }

  if (type === 'transport_node' || type === 'internal_transport') {
    return (
      <Tabs.Root value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="insp-tabs-root">
        <Tabs.List className="insp-tabs-list">
          <Tabs.Trigger value="base" className="insp-tab-trigger">
            运输时效
          </Tabs.Trigger>
          <Tabs.Trigger value="ext" className="insp-tab-trigger">
            载具与来源
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="base" className="insp-tab-content">
          <label className="field-row">
            <span>名称</span>
            <input
              type="text"
              className="text-input"
              value={d.label ?? ''}
              onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
            />
          </label>
          <NumField
            label="运输时间 (分钟)"
            value={d.transportationTimeMin ?? 30}
            onChange={(v) =>
              updateNodeData(node.id, {
                transportationTimeMin: Math.max(0, v),
                transitDays: Number((Math.max(0, v) / 1440).toFixed(4)),
              })
            }
            step={5}
          />
          <ExitStrategySelect nodeId={node.id} val={d.exitStrategy} />
          <ShiftCalendarSelect nodeId={node.id} calId={d.shiftCalendarId} />
          <MeasurementPointSelect nodeId={node.id} val={d.measurementPoint} />
        </Tabs.Content>

        <Tabs.Content value="ext" className="insp-tab-content">
          <div className="insp-grid-2">
            <NumField
              label="回程时间 (分钟)"
              value={d.wayBackTimeMin ?? 30}
              onChange={(v) => updateNodeData(node.id, { wayBackTimeMin: Math.max(0, v) })}
              step={5}
              min={0}
              recordOnly
            />
            <NumField
              label="运输设备数 (辆)"
              value={d.numberOfTransporters ?? 1}
              onChange={(v) =>
                updateNodeData(node.id, {
                  numberOfTransporters: Math.max(1, Math.round(v)),
                })
              }
              step={1}
              min={1}
              recordOnly
            />
            <NumField
              label="单车载具容量"
              value={d.vehicleCapacity ?? 1}
              onChange={(v) => updateNodeData(node.id, { vehicleCapacity: Math.max(1, v) })}
              step={1}
              min={1}
              recordOnly
            />
            <NumField
              label="最少发车载具 (-1无)"
              value={d.minCarriersForDeparture ?? -1}
              onChange={(v) => updateNodeData(node.id, { minCarriersForDeparture: Math.round(v) })}
              step={1}
              min={-1}
              recordOnly
            />
          </div>
          <label className="field-check field-record-only" title={RECORD_ONLY_TITLE}>
            <input
              type="checkbox"
              checked={d.useLoadingTimeout !== false}
              onChange={(e) => updateNodeData(node.id, { useLoadingTimeout: e.target.checked })}
            />
            <span>
              使用装载超时
              <RecordOnlyTag />
            </span>
          </label>
          {d.useLoadingTimeout !== false && (
            <NumField
              label="首次装载后超时 (分钟)"
              value={d.loadingTimeoutMin ?? 0}
              onChange={(v) => updateNodeData(node.id, { loadingTimeoutMin: Math.max(0, v) })}
              step={1}
              min={0}
              recordOnly
            />
          )}
          <DataSourceFields nodeId={node.id} data={d} />
        </Tabs.Content>
      </Tabs.Root>
    );
  }

  if (type === 'lead_process') {
    return (
      <Tabs.Root value={tab} onValueChange={(v) => setTab(v as typeof tab)} className="insp-tabs-root">
        <Tabs.List className="insp-tabs-list">
          <Tabs.Trigger value="base" className="insp-tab-trigger">
            基本参数
          </Tabs.Trigger>
          <Tabs.Trigger value="ext" className="insp-tab-trigger">
            多产品与来源
          </Tabs.Trigger>
        </Tabs.List>

        <Tabs.Content value="base" className="insp-tab-content">
          <label className="field-row">
            <span>名称</span>
            <input
              type="text"
              className="text-input"
              value={d.label ?? ''}
              onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
            />
          </label>
          <div className="insp-grid-2">
            <NumField
              label="固定通过时间 (分)"
              value={d.leadTimeMin ?? 60}
              onChange={(v) => updateNodeData(node.id, { leadTimeMin: Math.max(0, v) })}
              step={5}
            />
            <NumField
              label="最大并行批次数"
              value={d.maxConcurrency ?? 20}
              onChange={(v) => updateNodeData(node.id, { maxConcurrency: Math.max(1, Math.round(v)) })}
              step={1}
              min={1}
            />
          </div>
          <label className="field-check">
            <input
              type="checkbox"
              checked={d.isValueAdding !== false}
              onChange={(e) => updateNodeData(node.id, { isValueAdding: e.target.checked })}
            />
            <span>计入增值时间 (VA)</span>
          </label>
          <ExitStrategySelect nodeId={node.id} val={d.exitStrategy} />
          <MeasurementPointSelect nodeId={node.id} val={d.measurementPoint} />
        </Tabs.Content>

        <Tabs.Content value="ext" className="insp-tab-content">
          <ProductEntriesEditor nodeId={node.id} entries={d.productEntries} mode="process" />
          <DataSourceFields nodeId={node.id} data={d} />
        </Tabs.Content>
      </Tabs.Root>
    );
  }

  return (
    <div className="insp-scroll-body">
      <label className="field-row">
        <span>名称</span>
        <input
          type="text"
          className="text-input"
          value={d.label ?? ''}
          onChange={(e) => updateNodeData(node.id, { label: e.target.value })}
        />
      </label>

      {type === 'control' && (
        <>
          <label className="field-row">
            <span>系统类型</span>
            <select
              className="select-input"
              value={d.systemType ?? 'ERP'}
              onChange={(e) => updateNodeData(node.id, { systemType: e.target.value })}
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
              onChange={(e) => updateNodeData(node.id, { planningHorizon: e.target.value })}
            />
          </label>
          <NumField
            label="排程间隔 (小时, 0=实时)"
            value={d.dispositionIntervalHours ?? 0}
            onChange={(v) => updateNodeData(node.id, { dispositionIntervalHours: Math.max(0, v) })}
            step={4}
          />
          <NumField
            label="额外计划批量 (件)"
            value={d.extraLotSize ?? 0}
            onChange={(v) => updateNodeData(node.id, { extraLotSize: Math.max(0, Math.round(v)) })}
          />
        </>
      )}

      {type === 'heijunka' && (
        <>
          <label className="field-row">
            <span>均衡间隔模式</span>
            <input
              type="text"
              className="text-input"
              value={d.intervalText ?? ''}
              onChange={(e) => updateNodeData(node.id, { intervalText: e.target.value })}
            />
          </label>
          <TimeNumField
            label="节拍间隔 Pitch"
            fieldKey="pitchSec"
            value={d.pitchSec}
            onChange={(v) => updateNodeData(node.id, { pitchSec: Math.max(10, v) })}
            step={60}
          />
        </>
      )}

      {type === 'kaizen' && (
        <>
          <label className="field-row">
            <span>优先级</span>
            <select
              className="select-input"
              value={d.priority ?? '高'}
              onChange={(e) => updateNodeData(node.id, { priority: e.target.value })}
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
              onChange={(e) => updateNodeData(node.id, { owner: e.target.value })}
            />
          </label>
          <label className="field-row">
            <span>改善动作说明</span>
            <textarea
              className="textarea-input"
              rows={3}
              value={d.text ?? ''}
              onChange={(e) => updateNodeData(node.id, { text: e.target.value })}
            />
          </label>
        </>
      )}

      {type === 'comment' && (
        <label className="field-row">
          <span>批注内容</span>
          <textarea
            className="textarea-input"
            rows={4}
            value={d.text ?? ''}
            onChange={(e) => updateNodeData(node.id, { text: e.target.value })}
          />
        </label>
      )}

      {type === 'worker_pool' && (() => {
        const pm = kpis?.worker_pool_metrics?.find((w) => w.pool_id === node.id);
        return (
          <>
            <NumField
              label="共享池配置人数"
              value={d.totalWorkers ?? 1}
              onChange={(v) => updateNodeData(node.id, { totalWorkers: Math.max(1, Math.round(v)) })}
              step={1}
              min={1}
            />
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
  );
}
