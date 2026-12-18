import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  ArrowLeftRight,
  Check,
  ChevronRight,
  Copy,
  Edit3,
  Flag,
  GitBranch,
  GitBranchPlus,
  Layers,
  LayoutGrid,
  Link2,
  Maximize2,
  PlusCircle,
  RefreshCw,
  Scissors,
  Trash2,
  Unlink,
} from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type { EdgeRoutingMode, EdgeRoutingOverride, FlowKind, LayoutPreset, NodeType } from '../types/vsm';
import { EDGE_ROUTING_META, MATERIAL_FLOW_KINDS } from '../utils/edgeGeometry';
import { LAYOUT_PRESET_META } from '../utils/layout';
import { FLOW_STYLE_META } from './edges/VsmEdge';
import { PALETTE_ITEMS } from './nodes/VsmNodes';

export type ContextMenuTarget =
  | { kind: 'node'; nodeId: string; x: number; y: number }
  | { kind: 'edge'; edgeId: string; x: number; y: number }
  | { kind: 'pane'; flowPos: { x: number; y: number }; x: number; y: number }
  | null;

interface Props {
  menu: ContextMenuTarget;
  onClose: () => void;
  onAutoLayout: (preset?: LayoutPreset) => void;
  onFitView: () => void;
}

const NODE_TYPE_ZH: Record<string, string> = {
  supplier: '供应商',
  transport_node: '外部物流',
  internal_transport: '内部运输',
  customer: '客户',
  process: '生产工序',
  assembly_process: '组装工序',
  lead_process: '通过时间工序',
  inventory: '库存 / 缓冲',
  fifo_lane: 'FIFO 通道',
  supermarket: '拉动超市',
  control: '生产控制中心',
  worker_pool: '共享工人池',
  heijunka: '均衡箱 OXOX',
  kaizen: 'Kaizen 改善',
  comment: '注释备注',
};

type SubMenuKind = 'connectTo' | 'edgeSource' | 'edgeTarget' | 'edgeInsert' | 'edgeRouting' | null;

export function CanvasContextMenu({ menu, onClose, onAutoLayout, onFitView }: Props) {
  const menuRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ left: 0, top: 0 });
  const [openSub, setOpenSub] = useState<SubMenuKind>(null);

  const nodes = useVsmStore((s) => s.nodes);
  const edges = useVsmStore((s) => s.edges);
  const setSelectedNode = useVsmStore((s) => s.setSelectedNode);
  const setSelectedEdge = useVsmStore((s) => s.setSelectedEdge);
  const setInspectorCollapsed = useVsmStore((s) => s.setInspectorCollapsed);
  const addNode = useVsmStore((s) => s.addNode);
  const duplicateNode = useVsmStore((s) => s.duplicateNode);
  const deleteNodeById = useVsmStore((s) => s.deleteNodeById);
  const disconnectNodeEdges = useVsmStore((s) => s.disconnectNodeEdges);
  const insertDownstreamNode = useVsmStore((s) => s.insertDownstreamNode);
  const spliceNodeOntoEdge = useVsmStore((s) => s.spliceNodeOntoEdge);
  const cycleMeasurementPoint = useVsmStore((s) => s.cycleMeasurementPoint);
  const convertNodeType = useVsmStore((s) => s.convertNodeType);
  const createEdgeBetween = useVsmStore((s) => s.createEdgeBetween);
  const updateNodeData = useVsmStore((s) => s.updateNodeData);
  const updateEdgeData = useVsmStore((s) => s.updateEdgeData);
  const updateEdgeEndpoints = useVsmStore((s) => s.updateEdgeEndpoints);
  const reverseEdge = useVsmStore((s) => s.reverseEdge);
  const deleteEdgeById = useVsmStore((s) => s.deleteEdgeById);

  useEffect(() => {
    setOpenSub(null);
  }, [menu]);

  useLayoutEffect(() => {
    if (!menu || !menuRef.current) return;
    const rect = menuRef.current.getBoundingClientRect();
    const pad = 10;
    const maxLeft = Math.max(pad, window.innerWidth - rect.width - pad);
    const maxTop = Math.max(pad, window.innerHeight - rect.height - pad);
    setPos({
      left: Math.min(menu.x, maxLeft),
      top: Math.min(menu.y, maxTop),
    });
  }, [menu, openSub]);

  useEffect(() => {
    if (!menu) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const handlePointer = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as globalThis.Node)) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKey);
    window.addEventListener('mousedown', handlePointer);
    return () => {
      window.removeEventListener('keydown', handleKey);
      window.removeEventListener('mousedown', handlePointer);
    };
  }, [menu, onClose]);

  if (!menu) return null;

  const nodeLabel = (id: string) => {
    const n = nodes.find((item) => item.id === id);
    return n ? `${n.data.label ?? id} (${NODE_TYPE_ZH[n.type ?? ''] ?? n.type})` : id;
  };

  if (menu.kind === 'node') {
    const node = nodes.find((n) => n.id === menu.nodeId);
    if (!node) return null;
    const relatedEdgeCount = edges.filter(
      (e) => e.source === node.id || e.target === node.id,
    ).length;
    const canInsertDownstream =
      node.type === 'supplier' ||
      node.type === 'process' ||
      node.type === 'assembly_process' ||
      node.type === 'lead_process' ||
      node.type === 'inventory' ||
      node.type === 'fifo_lane' ||
      node.type === 'supermarket';
    const canSetMeasurePoint =
      node.type === 'process' ||
      node.type === 'assembly_process' ||
      node.type === 'lead_process' ||
      node.type === 'inventory' ||
      node.type === 'fifo_lane' ||
      node.type === 'supermarket' ||
      node.type === 'transport_node' ||
      node.type === 'internal_transport';
    const inMatCount = edges.filter(
      (e) => e.target === node.id && MATERIAL_FLOW_KINDS.has((e.data?.flowKind ?? 'push') as FlowKind),
    ).length;
    const outMatCount = edges.filter(
      (e) => e.source === node.id && MATERIAL_FLOW_KINDS.has((e.data?.flowKind ?? 'push') as FlowKind),
    ).length;
    const canBridge = inMatCount === 1 && outMatCount === 1;
    const otherNodes = nodes.filter((n) => n.id !== node.id);

    return (
      <div
        ref={menuRef}
        className="ctx-menu"
        style={{ left: pos.left, top: pos.top }}
        onContextMenu={(e) => e.preventDefault()}
      >
        <div className="ctx-header">
          <span className="ctx-type-tag">{NODE_TYPE_ZH[node.type ?? ''] ?? node.type}</span>
          <span className="ctx-title-text">{node.data.label ?? node.id}</span>
        </div>

        <div className="ctx-section-title">编辑与复制</div>
        <button
          type="button"
          className="ctx-item"
          onClick={() => {
            setSelectedNode(node.id);
            setInspectorCollapsed(false);
            onClose();
          }}
        >
          <Edit3 size={14} /> 编辑参数（打开属性栏）
        </button>
        <button
          type="button"
          className="ctx-item"
          onClick={() => {
            const next = window.prompt('请输入新名称：', String(node.data.label ?? ''));
            if (next !== null && next.trim()) {
              updateNodeData(node.id, { label: next.trim() });
            }
            onClose();
          }}
        >
          <Edit3 size={14} /> 快捷重命名
        </button>
        <button
          type="button"
          className="ctx-item"
          onClick={() => {
            duplicateNode(node.id);
            onClose();
          }}
        >
          <Copy size={14} /> 复制节点
        </button>

        <div className="ctx-divider" />
        <div className="ctx-section-title">连接与结构</div>
        <button
          type="button"
          className={`ctx-item ${openSub === 'connectTo' ? 'is-expanded' : ''}`}
          onClick={() => setOpenSub((s) => (s === 'connectTo' ? null : 'connectTo'))}
          disabled={otherNodes.length === 0}
        >
          <Link2 size={14} /> <span>发起连线到…</span>
          <ChevronRight size={13} className="ctx-chevron" />
        </button>
        {openSub === 'connectTo' && (
          <div className="ctx-submenu">
            {otherNodes.map((target) => (
              <button
                key={target.id}
                type="button"
                className="ctx-item ctx-subitem"
                onClick={() => {
                  createEdgeBetween(node.id, target.id);
                  onClose();
                }}
              >
                <span>{target.data.label ?? target.id}</span>
                <span className="ctx-sub-tag">{NODE_TYPE_ZH[target.type ?? ''] ?? target.type}</span>
              </button>
            ))}
          </div>
        )}

        {canInsertDownstream && (
          <>
            <button
              type="button"
              className="ctx-item"
              onClick={() => {
                insertDownstreamNode(node.id, 'process');
                onClose();
              }}
            >
              <GitBranchPlus size={14} /> 插入下游工序
            </button>
            <button
              type="button"
              className="ctx-item"
              onClick={() => {
                insertDownstreamNode(node.id, 'inventory');
                onClose();
              }}
            >
              <PlusCircle size={14} /> 插入下游库存/缓冲
            </button>
          </>
        )}

        {node.type === 'inventory' && (
          <button
            type="button"
            className="ctx-item"
            onClick={() => {
              convertNodeType(node.id, 'supermarket');
              onClose();
            }}
          >
            <RefreshCw size={14} /> 转为拉动超市
          </button>
        )}
        {node.type === 'supermarket' && (
          <button
            type="button"
            className="ctx-item"
            onClick={() => {
              convertNodeType(node.id, 'inventory');
              onClose();
            }}
          >
            <RefreshCw size={14} /> 转为普通库存/缓冲
          </button>
        )}

        {canSetMeasurePoint && (
          <button
            type="button"
            className="ctx-item"
            onClick={() => {
              cycleMeasurementPoint(node.id);
              onClose();
            }}
          >
            <Flag size={14} /> 切换度量点（起点▶ / 终点◀ / 清除）
          </button>
        )}

        <button
          type="button"
          className="ctx-item"
          disabled={relatedEdgeCount === 0}
          onClick={() => {
            disconnectNodeEdges(node.id);
            onClose();
          }}
        >
          <Unlink size={14} /> 断开关联连线 ({relatedEdgeCount})
        </button>

        <div className="ctx-divider" />
        <div className="ctx-section-title">危险操作</div>
        {canBridge ? (
          <>
            <button
              type="button"
              className="ctx-item is-danger"
              onClick={() => {
                deleteNodeById(node.id, true);
                onClose();
              }}
            >
              <Trash2 size={14} /> 删除并自动重连上下游
            </button>
            <button
              type="button"
              className="ctx-item"
              onClick={() => {
                deleteNodeById(node.id, false);
                onClose();
              }}
            >
              <Trash2 size={14} /> 仅删除节点（不重连）
            </button>
          </>
        ) : (
          <button
            type="button"
            className="ctx-item is-danger"
            onClick={() => {
              deleteNodeById(node.id, false);
              onClose();
            }}
          >
            <Trash2 size={14} /> 删除节点
          </button>
        )}
      </div>
    );
  }

  if (menu.kind === 'edge') {
    const edge = edges.find((e) => e.id === menu.edgeId);
    if (!edge) return null;
    const currentKind: FlowKind = edge.data?.flowKind ?? 'push';
    const srcNode = nodes.find((n) => n.id === edge.source);
    const tgtNode = nodes.find((n) => n.id === edge.target);

    return (
      <div
        ref={menuRef}
        className="ctx-menu"
        style={{ left: pos.left, top: pos.top }}
        onContextMenu={(e) => e.preventDefault()}
      >
        <div className="ctx-header">
          <span className="ctx-type-tag">{FLOW_STYLE_META[currentKind]?.label ?? '连线'}</span>
          <span className="ctx-title-text">
            {srcNode?.data.label ?? edge.source} → {tgtNode?.data.label ?? edge.target}
          </span>
        </div>

        <div className="ctx-section-title">编辑</div>
        <button
          type="button"
          className="ctx-item"
          onClick={() => {
            setSelectedEdge(edge.id);
            setInspectorCollapsed(false);
            onClose();
          }}
        >
          <Edit3 size={14} /> 编辑连线属性（打开属性栏）
        </button>
        <button
          type="button"
          className="ctx-item"
          onClick={() => {
            const next = window.prompt('请输入连线标注：', String(edge.data?.label ?? ''));
            if (next !== null) {
              updateEdgeData(edge.id, { label: next.trim() });
            }
            onClose();
          }}
        >
          <Edit3 size={14} /> 修改连线标注
        </button>

        <div className="ctx-divider" />
        <div className="ctx-section-title">端点与方向</div>
        <button
          type="button"
          className="ctx-item"
          onClick={() => {
            reverseEdge(edge.id);
            onClose();
          }}
        >
          <ArrowLeftRight size={14} /> 反转连线方向（交换源/尾）
        </button>

        <button
          type="button"
          className={`ctx-item ${openSub === 'edgeSource' ? 'is-expanded' : ''}`}
          onClick={() => setOpenSub((s) => (s === 'edgeSource' ? null : 'edgeSource'))}
        >
          <Scissors size={14} /> <span>调整连线源头 (Source)</span>
          <ChevronRight size={13} className="ctx-chevron" />
        </button>
        {openSub === 'edgeSource' && (
          <div className="ctx-submenu">
            {nodes.map((n) => {
              const isCurr = n.id === edge.source;
              const isTgt = n.id === edge.target;
              return (
                <button
                  key={n.id}
                  type="button"
                  className="ctx-item ctx-subitem"
                  disabled={isTgt}
                  onClick={() => {
                    updateEdgeEndpoints(edge.id, { source: n.id });
                    onClose();
                  }}
                >
                  <span className="ctx-check">{isCurr ? <Check size={12} /> : null}</span>
                  <span>{nodeLabel(n.id)}</span>
                </button>
              );
            })}
          </div>
        )}

        <button
          type="button"
          className={`ctx-item ${openSub === 'edgeTarget' ? 'is-expanded' : ''}`}
          onClick={() => setOpenSub((s) => (s === 'edgeTarget' ? null : 'edgeTarget'))}
        >
          <Scissors size={14} /> <span>调整连线尾部 (Target)</span>
          <ChevronRight size={13} className="ctx-chevron" />
        </button>
        {openSub === 'edgeTarget' && (
          <div className="ctx-submenu">
            {nodes.map((n) => {
              const isCurr = n.id === edge.target;
              const isSrc = n.id === edge.source;
              return (
                <button
                  key={n.id}
                  type="button"
                  className="ctx-item ctx-subitem"
                  disabled={isSrc}
                  onClick={() => {
                    updateEdgeEndpoints(edge.id, { target: n.id });
                    onClose();
                  }}
                >
                  <span className="ctx-check">{isCurr ? <Check size={12} /> : null}</span>
                  <span>{nodeLabel(n.id)}</span>
                </button>
              );
            })}
          </div>
        )}

        <div className="ctx-divider" />
        <div className="ctx-section-title">流向类型</div>
        {MATERIAL_FLOW_KINDS.has(currentKind) && srcNode && tgtNode && (
          <>
            <button
              type="button"
              className={`ctx-item ${openSub === 'edgeInsert' ? 'is-expanded' : ''}`}
              onClick={() => setOpenSub((s) => (s === 'edgeInsert' ? null : 'edgeInsert'))}
            >
              <PlusCircle size={14} /> <span>在连线上插入节点</span>
              <ChevronRight size={13} className="ctx-chevron" />
            </button>
            {openSub === 'edgeInsert' && (
              <div className="ctx-submenu">
                {(
                  [
                    'transport_node',
                    'internal_transport',
                    'process',
                    'assembly_process',
                    'lead_process',
                    'inventory',
                    'fifo_lane',
                    'supermarket',
                  ] as NodeType[]
                ).map(
                  (t) => (
                    <button
                      key={t}
                      type="button"
                      className="ctx-item ctx-subitem"
                      onClick={() => {
                        const mid = {
                          x: (srcNode.position.x + tgtNode.position.x) / 2 + 80,
                          y: (srcNode.position.y + tgtNode.position.y) / 2 + 50,
                        };
                        spliceNodeOntoEdge(t, edge.id, mid, false);
                        onClose();
                      }}
                    >
                      <span>插入{NODE_TYPE_ZH[t] ?? t}</span>
                    </button>
                  ),
                )}
              </div>
            )}
          </>
        )}
        {Object.entries(FLOW_STYLE_META).map(([k, meta]) => (
          <button
            key={k}
            type="button"
            className="ctx-item"
            onClick={() => {
              updateEdgeData(edge.id, { flowKind: k as FlowKind });
              onClose();
            }}
          >
            <span className="ctx-check">{currentKind === k ? <Check size={12} /> : null}</span>
            <span
              className="ctx-color-dot"
              style={{ backgroundColor: meta.color }}
              aria-hidden="true"
            />
            <span>{meta.label}</span>
          </button>
        ))}

        <button
          type="button"
          className={`ctx-item ${openSub === 'edgeRouting' ? 'is-expanded' : ''}`}
          onClick={() => setOpenSub((s) => (s === 'edgeRouting' ? null : 'edgeRouting'))}
        >
          <GitBranch size={14} /> <span>单独设置走线样式</span>
          <ChevronRight size={13} className="ctx-chevron" />
        </button>
        {openSub === 'edgeRouting' && (
          <div className="ctx-submenu">
            {(
              [
                ['inherit', '跟随画布默认'],
                ...(Object.entries(EDGE_ROUTING_META).map(([m, meta]) => [m, meta.label]) as Array<
                  [EdgeRoutingMode, string]
                >),
              ] as Array<[EdgeRoutingOverride, string]>
            ).map(([mode, lbl]) => {
              const curRoute = (edge.data?.routing ?? 'inherit') as EdgeRoutingOverride;
              return (
                <button
                  key={mode}
                  type="button"
                  className="ctx-item ctx-subitem"
                  onClick={() => {
                    updateEdgeData(edge.id, { routing: mode });
                    onClose();
                  }}
                >
                  <span className="ctx-check">{curRoute === mode ? <Check size={12} /> : null}</span>
                  <span>{lbl}</span>
                </button>
              );
            })}
          </div>
        )}

        <div className="ctx-divider" />
        <div className="ctx-section-title">危险操作</div>
        <button
          type="button"
          className="ctx-item is-danger"
          onClick={() => {
            deleteEdgeById(edge.id);
            onClose();
          }}
        >
          <Trash2 size={14} /> 删除连线
        </button>
      </div>
    );
  }

  // 画布空白处右键
  return (
    <div
      ref={menuRef}
      className="ctx-menu"
      style={{ left: pos.left, top: pos.top }}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div className="ctx-header">
        <Layers size={13} />
        <span className="ctx-title-text">画布操作</span>
      </div>

      <div className="ctx-section-title">在此处添加图元</div>
      {PALETTE_ITEMS.map((item) => {
        const Icon = item.icon;
        return (
          <button
            key={item.type}
            type="button"
            className="ctx-item"
            onClick={() => {
              addNode((item.type ?? 'process') as NodeType, menu.flowPos);
              onClose();
            }}
          >
            <Icon size={14} /> 添加{item.label}
          </button>
        );
      })}

      <div className="ctx-divider" />
      <div className="ctx-section-title">自动排版与视图</div>
      {(Object.entries(LAYOUT_PRESET_META) as Array<[LayoutPreset, (typeof LAYOUT_PRESET_META)[LayoutPreset]]>).map(
        ([preset, meta]) => (
          <button
            key={preset}
            type="button"
            className="ctx-item"
            onClick={() => {
              onAutoLayout(preset);
              onClose();
            }}
          >
            <LayoutGrid size={14} /> {meta.label}
          </button>
        ),
      )}
      <button
        type="button"
        className="ctx-item"
        onClick={() => {
          onFitView();
          onClose();
        }}
      >
        <Maximize2 size={14} /> 适应画布视图
      </button>
    </div>
  );
}
