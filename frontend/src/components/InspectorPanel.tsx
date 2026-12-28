import { useState } from 'react';
import {
  ArrowLeftRight,
  PanelRightClose,
  PanelRightOpen,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type { EdgeRoutingMode, EdgeRoutingOverride, FlowKind, SetupMatrix } from '../types/vsm';
import { EDGE_ROUTING_META } from '../utils/edgeGeometry';
import { FLOW_STYLE_META } from './edges/VsmEdge';
import { NodeEvidenceSection } from './inspector/NodeEvidenceSection';
import { NODE_TYPE_META, NumField } from './inspector/InspectorFields';
import { NodeSubInspector } from './inspector/NodeSubInspectors';
import { ProcessInspector } from './inspector/ProcessInspector';
import { SetupMatrixModal } from './SetupMatrixModal';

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
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const updateEdgeData = useVsmStore((s) => s.updateEdgeData);
  const updateEdgeEndpoints = useVsmStore((s) => s.updateEdgeEndpoints);
  const reverseEdge = useVsmStore((s) => s.reverseEdge);
  const deleteSelected = useVsmStore((s) => s.deleteSelected);

  const selectedNode = nodes.find((n) => n.id === selectedNodeId);
  const selectedEdge = edges.find((e) => e.id === selectedEdgeId);
  const products = projects.find((p) => p.id === currentProjectId)?.products ?? [];
  const projectDefaultAvailSec =
    projects.find((p) => p.id === currentProjectId)?.available_time_sec_per_day ?? null;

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
    const meta = NODE_TYPE_META[selectedNode.type ?? ''] ?? {
      name: selectedNode.type ?? '节点',
      tone: 'is-annotation',
      icon: SlidersHorizontal,
    };
    const Icon = meta.icon;
    const isProcess =
      selectedNode.type === 'process' || selectedNode.type === 'assembly_process';

    return (
      <aside className="inspector-v2" aria-label="节点属性检查器">
        <div className="insp-head-v2">
          <span className={`vsm-node-badge-v2 ${meta.tone}`}>
            <Icon size={15} />
          </span>
          <div className="insp-head-text">
            <div className="insp-head-title" title={String(selectedNode.data.label ?? selectedNode.id)}>
              {String(selectedNode.data.label || selectedNode.id)}
            </div>
            <div className="insp-head-sub">
              {meta.name} · {selectedNode.id}
            </div>
          </div>
          <button
            type="button"
            className="ft-btn is-danger"
            onClick={deleteSelected}
            title="删除节点"
            aria-label="删除节点"
          >
            <Trash2 size={14} />
          </button>
          <button
            type="button"
            className="ft-btn"
            onClick={() => setCollapsed(true)}
            title="收起属性栏"
            aria-label="收起属性栏"
          >
            <PanelRightClose size={14} />
          </button>
        </div>

        {isProcess ? (
          <ProcessInspector
            node={selectedNode}
            nodes={nodes}
            edges={edges}
            onOpenSetupMatrix={() => setShowMatrixModal(true)}
          />
        ) : (
          <NodeSubInspector node={selectedNode} nodes={nodes} />
        )}

        <NodeEvidenceSection node={selectedNode} />

        <datalist id="vsm-product-list">
          {products.map((p) => (
            <option key={p.id} value={p.name} />
          ))}
        </datalist>

        {showMatrixModal && isProcess && (
          <SetupMatrixModal
            nodeLabel={String(selectedNode.data.label ?? selectedNode.id)}
            products={products}
            initialMatrix={(selectedNode.data.setupMatrix as SetupMatrix | undefined) ?? {}}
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
      <aside className="inspector-v2" aria-label="连线属性检查器">
        <div className="insp-head-v2">
          <span className="vsm-node-badge-v2 is-transport">
            <ArrowLeftRight size={15} />
          </span>
          <div className="insp-head-text">
            <div className="insp-head-title">连线参数</div>
            <div className="insp-head-sub">
              {selectedEdge.source} → {selectedEdge.target}
            </div>
          </div>
          <button
            type="button"
            className="ft-btn is-danger"
            onClick={deleteSelected}
            title="删除连线"
            aria-label="删除连线"
          >
            <Trash2 size={14} />
          </button>
          <button
            type="button"
            className="ft-btn"
            onClick={() => setCollapsed(true)}
            title="收起属性栏"
            aria-label="收起属性栏"
          >
            <PanelRightClose size={14} />
          </button>
        </div>

        <div className="insp-scroll-body">
          <label className="field-row">
            <span>连线源头 (Source)</span>
            <select
              className="select-input"
              value={selectedEdge.source}
              onChange={(e) => updateEdgeEndpoints(selectedEdge.id, { source: e.target.value })}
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
              onChange={(e) => updateEdgeEndpoints(selectedEdge.id, { target: e.target.value })}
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
            <span>走线方式（覆盖画布默认）</span>
            <select
              className="select-input"
              value={d.routing ?? 'inherit'}
              onChange={(e) =>
                updateEdgeData(selectedEdge.id, {
                  routing: e.target.value as EdgeRoutingOverride,
                })
              }
            >
              <option value="inherit">跟随画布默认</option>
              {(Object.entries(EDGE_ROUTING_META) as Array<[EdgeRoutingMode, (typeof EDGE_ROUTING_META)[EdgeRoutingMode]]>).map(
                ([mode, meta]) => (
                  <option key={mode} value={mode}>
                    {meta.label}
                  </option>
                ),
              )}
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
          {d.flowKind === 'transport' && (
            <NumField
              label="运输在途天数 (天)"
              value={d.transitDays}
              onChange={(v) => updateEdgeData(selectedEdge.id, { transitDays: Math.max(0, v) })}
              step={0.25}
            />
          )}
          {(d.flowKind === 'push' || d.flowKind === 'pull' || d.flowKind === 'fifo') && (
            <label className="field-row">
              <span>支线 BOM 倍率 (空则继承下游)</span>
              <input
                type="number"
                className="num-input tabular-nums"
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

  return (
    <aside className="inspector-v2" aria-label="方案全局参数">
      <div className="insp-head-v2">
        <span className="vsm-node-badge-v2 is-control">
          <SlidersHorizontal size={15} />
        </span>
        <div className="insp-head-text">
          <div className="insp-head-title">方案全局参数</div>
          <div className="insp-head-sub">点击画布节点或连线可编辑明细</div>
        </div>
        <button
          type="button"
          className="ft-btn"
          onClick={() => setCollapsed(true)}
          title="收起属性栏"
          aria-label="收起属性栏"
        >
          <PanelRightClose size={14} />
        </button>
      </div>
      {currentAlternative && (
        <div className="insp-scroll-body">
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
          <NumField
            label="日客户需求量 (件/天)"
            value={currentAlternative.customer_demand_per_day}
            onChange={(v) =>
              updateAlternativeParams({ customer_demand_per_day: Math.max(1, v) })
            }
            step="any"
            min={1}
          />
          <NumField
            label="日有效工时 (秒/天)"
            value={currentAlternative.available_time_sec_per_day}
            onChange={(v) =>
              updateAlternativeParams({ available_time_sec_per_day: Math.max(60, v) })
            }
            step={600}
            min={60}
          />
          <div className="inspector-tip">
            当前日有效工时折合{' '}
            <strong>{(currentAlternative.available_time_sec_per_day / 3600).toFixed(2)} 小时</strong>
            ；修改任意参数后，顶部 KPI、底部时间阶梯线与山积图均实时重算。
          </div>
          {projectDefaultAvailSec !== null &&
            Math.abs(projectDefaultAvailSec - currentAlternative.available_time_sec_per_day) > 1 && (
              <div className="inspector-tip">
                提示：当前生效的是<strong>方案级</strong>工时（
                {currentAlternative.available_time_sec_per_day.toLocaleString()} 秒/天）；项目默认工时为{' '}
                {projectDefaultAvailSec.toLocaleString()} 秒/天，仅用于新建方案。客户节点绑定班次日历时，顶层节拍优先按该日历。
              </div>
            )}
        </div>
      )}
    </aside>
  );
}
