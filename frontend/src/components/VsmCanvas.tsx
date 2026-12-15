import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Background,
  BackgroundVariant,
  ConnectionMode,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  LayoutGrid,
  Maximize2,
  PanelLeftClose,
  PanelLeftOpen,
  Redo2,
  Trash2,
  Undo2,
} from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type { FlowKind, NodeType, VsmEdgeData, VsmNodeData } from '../types/vsm';
import { PALETTE_ITEMS, vsmNodeTypes } from './nodes/VsmNodes';
import { FLOW_STYLE_META, vsmEdgeTypes } from './edges/VsmEdge';
import { CanvasContextMenu, type ContextMenuTarget } from './CanvasContextMenu';
import { KpiFloatingBar } from './shell/KpiFloatingBar';
import {
  findNearestMaterialEdge,
  getNodeFallbackSize,
  MATERIAL_FLOW_KINDS,
  MATERIAL_NODE_TYPES,
} from '../utils/edgeGeometry';

function CanvasInner() {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const draggingPaletteTypeRef = useRef<NodeType | null>(null);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [contextMenu, setContextMenu] = useState<ContextMenuTarget>(null);
  const { screenToFlowPosition, fitView } = useReactFlow();

  const nodes = useVsmStore((s) => s.nodes);
  const edges = useVsmStore((s) => s.edges);
  const onNodesChange = useVsmStore((s) => s.onNodesChange);
  const onEdgesChange = useVsmStore((s) => s.onEdgesChange);
  const onConnect = useVsmStore((s) => s.onConnect);
  const onReconnect = useVsmStore((s) => s.onReconnect);
  const setSelectedNode = useVsmStore((s) => s.setSelectedNode);
  const setSelectedEdge = useVsmStore((s) => s.setSelectedEdge);
  const selectedNodeId = useVsmStore((s) => s.selectedNodeId);
  const selectedEdgeId = useVsmStore((s) => s.selectedEdgeId);
  const addNode = useVsmStore((s) => s.addNode);
  const spliceNodeOntoEdge = useVsmStore((s) => s.spliceNodeOntoEdge);
  const setHighlightedEdge = useVsmStore((s) => s.setHighlightedEdge);
  const deleteSelected = useVsmStore((s) => s.deleteSelected);
  const runAutoLayout = useVsmStore((s) => s.runAutoLayout);
  const defaultEdgeFlowKind = useVsmStore((s) => s.defaultEdgeFlowKind);
  const setDefaultEdgeFlowKind = useVsmStore((s) => s.setDefaultEdgeFlowKind);
  const undo = useVsmStore((s) => s.undo);
  const redo = useVsmStore((s) => s.redo);
  const recordDragHistory = useVsmStore((s) => s.recordDragHistory);
  const past = useVsmStore((s) => s.past);
  const future = useVsmStore((s) => s.future);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        if (e.shiftKey) {
          redo();
        } else {
          undo();
        }
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault();
        redo();
      } else if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault();
        deleteSelected();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [undo, redo, deleteSelected]);

  const onDragOver = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      const dragType = draggingPaletteTypeRef.current;
      if (dragType && MATERIAL_NODE_TYPES.has(dragType)) {
        const pt = screenToFlowPosition({ x: event.clientX, y: event.clientY });
        const hit = findNearestMaterialEdge(pt, nodes, edges);
        setHighlightedEdge(hit?.id ?? null);
      } else {
        setHighlightedEdge(null);
      }
    },
    [edges, nodes, screenToFlowPosition, setHighlightedEdge],
  );

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault();
      const type = event.dataTransfer.getData('application/vsm-node-type') as NodeType | '';
      draggingPaletteTypeRef.current = null;
      if (!type) {
        setHighlightedEdge(null);
        return;
      }
      const position = screenToFlowPosition({ x: event.clientX, y: event.clientY });
      if (MATERIAL_NODE_TYPES.has(type)) {
        const hit = findNearestMaterialEdge(position, nodes, edges);
        if (hit) {
          spliceNodeOntoEdge(type, hit.id, position, false);
          return;
        }
      }
      setHighlightedEdge(null);
      addNode(type, position);
    },
    [addNode, edges, nodes, screenToFlowPosition, setHighlightedEdge, spliceNodeOntoEdge],
  );

  const isIsolatedMaterialNode = useCallback(
    (node: Node<VsmNodeData>) => {
      if (!node.type || !MATERIAL_NODE_TYPES.has(node.type)) return false;
      return !edges.some(
        (e) =>
          (e.source === node.id || e.target === node.id) &&
          MATERIAL_FLOW_KINDS.has((e.data?.flowKind ?? 'push') as FlowKind),
      );
    },
    [edges],
  );

  const onNodeDrag = useCallback(
    (_: React.MouseEvent | TouchEvent | MouseEvent, node: Node<VsmNodeData>) => {
      if (!isIsolatedMaterialNode(node)) {
        setHighlightedEdge(null);
        return;
      }
      const dim = getNodeFallbackSize(node.type);
      const center = {
        x: node.position.x + (node.measured?.width ?? dim.width) / 2,
        y: node.position.y + (node.measured?.height ?? dim.height) / 2,
      };
      const hit = findNearestMaterialEdge(center, nodes, edges, node.id);
      setHighlightedEdge(hit?.id ?? null);
    },
    [edges, isIsolatedMaterialNode, nodes, setHighlightedEdge],
  );

  const onNodeDragStop = useCallback(
    (_: React.MouseEvent | TouchEvent | MouseEvent, node: Node<VsmNodeData>) => {
      if (!isIsolatedMaterialNode(node)) {
        setHighlightedEdge(null);
        return;
      }
      const dim = getNodeFallbackSize(node.type);
      const center = {
        x: node.position.x + (node.measured?.width ?? dim.width) / 2,
        y: node.position.y + (node.measured?.height ?? dim.height) / 2,
      };
      const hit = findNearestMaterialEdge(center, nodes, edges, node.id);
      if (hit) {
        spliceNodeOntoEdge(node.id, hit.id, node.position, true);
      } else {
        setHighlightedEdge(null);
      }
    },
    [edges, isIsolatedMaterialNode, nodes, setHighlightedEdge, spliceNodeOntoEdge],
  );

  const handleAutoLayout = async () => {
    await runAutoLayout();
    window.setTimeout(() => fitView({ padding: 0.14, duration: 300 }), 60);
  };

  return (
    <div className="canvas-shell">
      {/* 左侧 VSM 图元工具箱（支持收拢/展开） */}
      {leftCollapsed ? (
        <button
          type="button"
          className="sidebar-collapsed-strip is-left"
          onClick={() => setLeftCollapsed(false)}
          title="展开左侧图元栏"
        >
          <PanelLeftOpen size={15} />
          <span>图元库</span>
        </button>
      ) : (
        <aside className="palette-rail">
          <div className="rail-header-row">
            <div className="rail-title">图元库</div>
            <button
              type="button"
              className="sidebar-toggle-btn"
              onClick={() => setLeftCollapsed(true)}
              title="收起左侧图元栏"
            >
              <PanelLeftClose size={15} />
            </button>
          </div>
          <div className="rail-section">
            <div className="rail-title">拖拽或点击添加</div>
          <div className="palette-list">
            {PALETTE_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.type}
                  type="button"
                  draggable
                  onDragStart={(e) => {
                    draggingPaletteTypeRef.current = (item.type ?? 'process') as NodeType;
                    e.dataTransfer.setData('application/vsm-node-type', item.type ?? 'process');
                    e.dataTransfer.effectAllowed = 'move';
                  }}
                  onDragEnd={() => {
                    draggingPaletteTypeRef.current = null;
                    setHighlightedEdge(null);
                  }}
                  onClick={() => addNode((item.type ?? 'process') as NodeType)}
                  className="palette-btn"
                  title={`点击或拖拽添加${item.label}`}
                >
                  <Icon size={16} />
                  <div>
                    <div className="palette-btn-title">{item.label}</div>
                    <div className="palette-btn-hint">{item.hint}</div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        <div className="rail-section">
          <div className="rail-title">默认连线类型</div>
          <select
            className="select-input"
            value={defaultEdgeFlowKind}
            onChange={(e) => setDefaultEdgeFlowKind(e.target.value as FlowKind)}
          >
            {Object.entries(FLOW_STYLE_META).map(([k, m]) => (
              <option key={k} value={k}>
                {m.label}
              </option>
            ))}
          </select>
        </div>

        <div className="rail-section">
          <div className="rail-title">画布操作</div>
          <div className="undo-redo-row">
            <button
              type="button"
              className="action-btn"
              onClick={undo}
              disabled={past.length === 0}
              title="撤销 (Ctrl+Z)"
            >
              <Undo2 size={14} /> 撤销
            </button>
            <button
              type="button"
              className="action-btn"
              onClick={redo}
              disabled={future.length === 0}
              title="重做 (Ctrl+Y)"
            >
              <Redo2 size={14} /> 重做
            </button>
          </div>
          <button type="button" className="action-btn" onClick={handleAutoLayout}>
            <LayoutGrid size={14} /> elkjs 自动排版
          </button>
          <button
            type="button"
            className="action-btn"
            onClick={() => fitView({ padding: 0.14, duration: 250 })}
          >
            <Maximize2 size={14} /> 适应画布视图
          </button>
          {(selectedNodeId || selectedEdgeId) && (
            <button type="button" className="action-btn btn-danger-outline" onClick={deleteSelected}>
              <Trash2 size={14} /> 删除选中元素
            </button>
          )}
        </div>

        <div className="rail-section legend-box">
          <div className="rail-title">连线图例</div>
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
      </aside>
      )}

      {/* React Flow 画布主体 */}
      <div className="canvas-viewport" ref={wrapperRef} id="vsm-canvas-capture">
        {/* 各类流向 SVG 箭头定义 */}
        <svg style={{ position: 'absolute', width: 0, height: 0 }}>
          <defs>
            {Object.entries(FLOW_STYLE_META).map(([kind, meta]) => (
              <marker
                key={kind}
                id={`arrow-${kind}`}
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="7"
                markerHeight="7"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill={meta.color} />
              </marker>
            ))}
            <marker
              id="arrow-selected"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#ef4444" />
            </marker>
          </defs>
        </svg>

        <ReactFlow<Node<VsmNodeData>, Edge<VsmEdgeData>>
          nodes={nodes}
          edges={edges}
          nodeTypes={vsmNodeTypes}
          edgeTypes={vsmEdgeTypes}
          connectionMode={ConnectionMode.Loose}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          onReconnect={onReconnect}
          onDrop={onDrop}
          onDragOver={onDragOver}
          onNodeDragStart={() => recordDragHistory()}
          onNodeDrag={onNodeDrag}
          onNodeDragStop={onNodeDragStop}
          onNodeClick={(_, node) => {
            setContextMenu(null);
            setSelectedNode(node.id);
          }}
          onEdgeClick={(_, edge) => {
            setContextMenu(null);
            setSelectedEdge(edge.id);
          }}
          onPaneClick={() => {
            setContextMenu(null);
            setSelectedNode(null);
            setSelectedEdge(null);
          }}
          onNodeContextMenu={(e, node) => {
            e.preventDefault();
            setSelectedNode(node.id);
            setContextMenu({ kind: 'node', nodeId: node.id, x: e.clientX, y: e.clientY });
          }}
          onEdgeContextMenu={(e, edge) => {
            e.preventDefault();
            setSelectedEdge(edge.id);
            setContextMenu({ kind: 'edge', edgeId: edge.id, x: e.clientX, y: e.clientY });
          }}
          onPaneContextMenu={(e) => {
            e.preventDefault();
            const flowPos = screenToFlowPosition({ x: e.clientX, y: e.clientY });
            setContextMenu({ kind: 'pane', flowPos, x: e.clientX, y: e.clientY });
          }}
          onMoveStart={() => setContextMenu(null)}
          fitView
          fitViewOptions={{ padding: 0.14 }}
          deleteKeyCode={null}
        >
          <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#cbd5e1" />
          <Controls showInteractive={false} />
          <MiniMap
            zoomable
            pannable
            nodeColor={(n) => {
              if (n.type === 'process') return '#1d4ed8';
              if (n.type === 'assembly_process') return '#4f46e5';
              if (n.type === 'lead_process') return '#0369a1';
              if (n.type === 'inventory') return '#d97706';
              if (n.type === 'fifo_lane') return '#0284c7';
              if (n.type === 'supermarket') return '#059669';
              if (n.type === 'control') return '#475569';
              if (n.type === 'transport_node' || n.type === 'internal_transport') return '#0f766e';
              if (n.type === 'heijunka') return '#6366f1';
              if (n.type === 'kaizen') return '#eab308';
              if (n.type === 'worker_pool') return '#0d9488';
              if (n.type === 'comment') return '#94a3b8';
              return '#7c3aed';
            }}
          />
        </ReactFlow>

        <CanvasContextMenu
          menu={contextMenu}
          onClose={() => setContextMenu(null)}
          onAutoLayout={handleAutoLayout}
          onFitView={() => fitView({ padding: 0.14, duration: 250 })}
        />

        <KpiFloatingBar />
      </div>
    </div>
  );
}

export function VsmCanvas() {
  return (
    <ReactFlowProvider>
      <CanvasInner />
    </ReactFlowProvider>
  );
}
