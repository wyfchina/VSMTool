import { useState } from 'react';
import * as Tabs from '@radix-ui/react-tabs';
import type { Edge, Node } from '@xyflow/react';
import { Grid3x3 } from 'lucide-react';
import { useVsmStore } from '../../store/useVsmStore';
import type { AvailabilityBasis, VsmEdgeData, VsmNodeData } from '../../types/vsm';
import {
  DataSourceFields,
  ExitStrategySelect,
  ForeignOrdersEditor,
  MeasurementPointSelect,
  NumField,
  ProductEntriesEditor,
  RECORD_ONLY_TITLE,
  RecordOnlyTag,
  ShiftCalendarSelect,
} from './InspectorFields';

interface ProcessInspectorProps {
  node: Node<VsmNodeData>;
  nodes: Node<VsmNodeData>[];
  edges: Edge<VsmEdgeData>[];
  onOpenSetupMatrix: () => void;
}

export function ProcessInspector({
  node,
  nodes,
  edges,
  onOpenSetupMatrix,
}: ProcessInspectorProps) {
  const [tab, setTab] = useState<'base' | 'cap' | 'multi' | 'src'>('cap');
  const kpis = useVsmStore((s) => s.kpis);
  const updateNodeData = useVsmStore((s) => s.updateNodeData);

  const d = node.data;
  const metric = kpis?.process_metrics.find((m) => m.node_id === node.id);
  const loadPct = metric?.load_ratio_pct ?? 0;
  const loadCls = loadPct > 100 ? 'is-bad' : loadPct >= 85 ? 'is-warn' : 'is-ok';

  const hasEdgeBomOverride = edges.some(
    (edge) =>
      edge.target === node.id &&
      typeof edge.data?.bomMultiplier === 'number' &&
      edge.data.bomMultiplier > 0,
  );

  return (
    <>
      <div className="insp-calc-card">
        <div className="insp-calc-head">
          <span>实时计算结果</span>
          {metric ? (
            <span className="tabular-nums">
              节点节拍 {(metric.node_takt_time_sec ?? kpis?.takt_time_sec ?? 0).toFixed(1)} s
              {(metric.bom_multiplier ?? 1) > 1
                ? ` · BOM ×${(metric.bom_multiplier ?? 1).toFixed(1)}`
                : ''}
            </span>
          ) : (
            <span>未连入物料流</span>
          )}
        </div>
        <div>
          <div className="insp-calc-lbl">有效周期</div>
          <div className="insp-calc-val">{metric ? `${metric.effective_cycle_sec.toFixed(2)} s` : '-'}</div>
        </div>
        <div>
          <div className="insp-calc-lbl">负荷率</div>
          <div className={`insp-calc-val ${metric ? loadCls : ''}`}>
            {metric ? `${loadPct.toFixed(1)}%` : '-'}
          </div>
        </div>
        <div>
          <div className="insp-calc-lbl">日产能（折成品）</div>
          <div className="insp-calc-val">{metric ? `${metric.daily_capacity.toFixed(1)} 件` : '-'}</div>
        </div>
        <div>
          <div className="insp-calc-lbl">换型周期 EPEI</div>
          <div className="insp-calc-val">
            {metric ? `${(metric.epei_days ?? 0).toFixed(2)} 天` : '-'}
          </div>
        </div>
      </div>

      <Tabs.Root
        value={tab}
        onValueChange={(v) => setTab(v as typeof tab)}
        className="insp-tabs-root"
      >
        <Tabs.List className="insp-tabs-list" aria-label="工序属性分页">
          <Tabs.Trigger value="base" className="insp-tab-trigger">
            基本
          </Tabs.Trigger>
          <Tabs.Trigger value="cap" className="insp-tab-trigger">
            产能与换型
          </Tabs.Trigger>
          <Tabs.Trigger value="multi" className="insp-tab-trigger">
            多产品
          </Tabs.Trigger>
          <Tabs.Trigger value="src" className="insp-tab-trigger">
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
          <label className="field-row">
            <span>加工产品</span>
            <input
              type="text"
              className="text-input"
              list="vsm-product-list"
              value={d.productName ?? ''}
              onChange={(e) => updateNodeData(node.id, { productName: e.target.value })}
            />
          </label>
          <label className="field-check">
            <input
              type="checkbox"
              checked={d.isValueAdding !== false}
              onChange={(e) => updateNodeData(node.id, { isValueAdding: e.target.checked })}
            />
            <span>增值的（不勾选则计入 NVA，如收发货）</span>
          </label>
          <NumField
            label="工人数量"
            value={d.operators}
            onChange={(v) => updateNodeData(node.id, { operators: Math.max(0, Math.round(v)) })}
            step={1}
            min={0}
          />
          {nodes.some((n) => n.type === 'worker_pool') && (
            <div className="insp-section-card">
              <label className="field-row">
                <span>所属共享工人池</span>
                <select
                  className="select-input"
                  value={d.sharedWorkerGroup ?? ''}
                  onChange={(e) =>
                    updateNodeData(node.id, {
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
              {d.sharedWorkerGroup && (
                <NumField
                  label="占工人池时间比例 (%)"
                  value={d.workingTimePortionPct ?? 50}
                  onChange={(v) =>
                    updateNodeData(node.id, {
                      workingTimePortionPct: Math.min(1000, Math.max(1, v)),
                    })
                  }
                  step={5}
                  min={1}
                />
              )}
            </div>
          )}
          <ShiftCalendarSelect nodeId={node.id} calId={d.shiftCalendarId} />
          <ExitStrategySelect nodeId={node.id} val={d.exitStrategy} />
          <MeasurementPointSelect nodeId={node.id} val={d.measurementPoint} />
          <label className="field-check">
            <input
              type="checkbox"
              checked={Boolean(d.allBaseProdInStorageNecessary)}
              onChange={(e) =>
                updateNodeData(node.id, {
                  allBaseProdInStorageNecessary: e.target.checked,
                })
              }
            />
            <span>为订单开始的基础产品齐套存储</span>
          </label>
        </Tabs.Content>

        <Tabs.Content value="cap" className="insp-tab-content">
          <div className="insp-grid-2">
            <NumField
              label="周期 CT (秒)"
              value={d.cycleTimeSec}
              onChange={(v) => updateNodeData(node.id, { cycleTimeSec: v })}
            />
            <NumField
              label="生产批量 (件)"
              value={d.batchSize}
              onChange={(v) => updateNodeData(node.id, { batchSize: Math.max(1, v) })}
              step={10}
              min={1}
            />
            <NumField
              label="并行机台数"
              value={d.machines}
              onChange={(v) => updateNodeData(node.id, { machines: Math.max(1, Math.round(v)) })}
              step={1}
              min={1}
            />
            <NumField
              label="BOM 消耗倍率"
              value={d.bomMultiplier ?? (node.type === 'assembly_process' ? 2 : 1)}
              onChange={(v) => updateNodeData(node.id, { bomMultiplier: Math.max(0.1, v) })}
              step={1}
              min={0.1}
            />
            <NumField
              label="设备可用率 (%)"
              value={d.uptimePct}
              onChange={(v) =>
                updateNodeData(node.id, { uptimePct: Math.min(100, Math.max(1, v)) })
              }
              step={1}
              min={1}
            />
            <NumField
              label="一次良率 (%)"
              value={d.yieldPct}
              onChange={(v) =>
                updateNodeData(node.id, { yieldPct: Math.min(100, Math.max(1, v)) })
              }
              step={0.5}
              min={1}
            />
          </div>

          {hasEdgeBomOverride && (
            <div className="inspector-tip">
              上游入线已单独配置支线 BOM 倍率，连线设置优先于节点倍率。
            </div>
          )}

          <div className="insp-section-card">
            <label className="field-row">
              <span>换型时间模式</span>
              <select
                className="select-input"
                value={d.setupMode ?? 'simple'}
                onChange={(e) =>
                  updateNodeData(node.id, {
                    setupMode: e.target.value as 'simple' | 'matrix',
                  })
                }
              >
                <option value="simple">单一固定换型时间</option>
                <option value="matrix">产品二维换型矩阵</option>
              </select>
            </label>
            {d.setupMode === 'matrix' ? (
              <button type="button" className="action-btn" onClick={onOpenSetupMatrix}>
                <Grid3x3 size={14} /> 编辑换型矩阵 ({Object.keys(d.setupMatrix ?? {}).length} 项)
              </button>
            ) : (
              <NumField
                label="换型时间 CO (秒)"
                value={d.changeoverTimeSec}
                onChange={(v) => updateNodeData(node.id, { changeoverTimeSec: v })}
              />
            )}
          </div>

          <div className="insp-grid-2">
            <NumField
              label="MTTR (秒)"
              value={d.mttrSec ?? 1200}
              onChange={(v) => updateNodeData(node.id, { mttrSec: Math.max(0, v) })}
              step={60}
            />
            <NumField
              label="报废率 SR (%)"
              value={d.scrapRatePct ?? 0}
              onChange={(v) =>
                updateNodeData(node.id, { scrapRatePct: Math.min(95, Math.max(0, v)) })
              }
              step={0.5}
            />
            <NumField
              label="返工率 RR (%)"
              value={d.reworkRatePct ?? 0}
              onChange={(v) =>
                updateNodeData(node.id, { reworkRatePct: Math.min(95, Math.max(0, v)) })
              }
              step={0.5}
            />
            <NumField
              label="转移批量 (件)"
              value={d.transferQuantity ?? 1}
              onChange={(v) => updateNodeData(node.id, { transferQuantity: Math.max(1, v) })}
              step={1}
              min={1}
              recordOnly
            />
          </div>

          <label className="field-row field-record-only" title={RECORD_ONLY_TITLE}>
            <span>
              可用率基准
              <RecordOnlyTag />
            </span>
            <select
              className="select-input"
              value={d.availabilityBasis ?? 'processing_time'}
              onChange={(e) =>
                updateNodeData(node.id, {
                  availabilityBasis: e.target.value as AvailabilityBasis,
                })
              }
            >
              <option value="processing_time">加工时间 (ProcessingTime)</option>
              <option value="operating_time">运行时间 (OperatingTime)</option>
            </select>
          </label>

          <label className="field-check">
            <input
              type="checkbox"
              checked={Boolean(d.reworkAtStation)}
              onChange={(e) => updateNodeData(node.id, { reworkAtStation: e.target.checked })}
            />
            <span>在当工站返工</span>
          </label>
          {d.reworkAtStation && (
            <div className="insp-grid-2">
              <NumField
                label="最小返工时间 (秒)"
                value={d.minReworkSec ?? 30}
                onChange={(v) => updateNodeData(node.id, { minReworkSec: Math.max(0, v) })}
              />
              <NumField
                label="最大返工时间 (秒)"
                value={d.maxReworkSec ?? 40}
                onChange={(v) => updateNodeData(node.id, { maxReworkSec: Math.max(0, v) })}
              />
            </div>
          )}

          <ForeignOrdersEditor nodeId={node.id} orders={d.foreignOrders} />
        </Tabs.Content>

        <Tabs.Content value="multi" className="insp-tab-content">
          <ProductEntriesEditor nodeId={node.id} entries={d.productEntries} mode="process" />
        </Tabs.Content>

        <Tabs.Content value="src" className="insp-tab-content">
          <DataSourceFields nodeId={node.id} data={d} />
        </Tabs.Content>
      </Tabs.Root>
    </>
  );
}
