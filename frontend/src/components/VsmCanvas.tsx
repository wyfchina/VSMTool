import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Background,
  BackgroundVariant,
  ConnectionMode,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  SelectionMode,
  useNodesInitialized,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { Layers, Plus } from 'lucide-react';
import { useUiStore } from '../store/useUiStore';
import { useVsmStore } from '../store/useVsmStore';
import type { FlowKind, LayoutPreset, NodeType, VsmEdgeData, VsmNodeData } from '../types/vsm';
import {
  findNearestMaterialEdge,
  getNodeFallbackSize,
  MATERIAL_FLOW_KINDS,
  MATERIAL_NODE_TYPES,
} from '../utils/edgeGeometry';
import { CanvasContextMenu, type ContextMenuTarget } from './CanvasContextMenu';
import { FloatingPalette } from './canvas/FloatingPalette';
import { FloatingToolbar } from './canvas/FloatingToolbar';
import { FLOW_STYLE_META, vsmEdgeTypes } from './edges/VsmEdge';
import { vsmNodeTypes } from './nodes/VsmNodes';
import { KpiFloatingBar } from './shell/KpiFloatingBar';

function CanvasInner() {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const draggingPaletteTypeRef = useRef<NodeType | null>(null);
  const [contextMenu, setContextMenu] = useState<ContextMenuTarget>(null);
  const [showMiniMap, setShowMiniMap] = useState(true);
  const { screenToFlowPosition, fitView } = useReactFlow();
  const nodesInitialized = useNodesInitialized();

  const canvasTool = useUiStore((s) => s.canvasTool);
  const setCanvasTool = useUiStore((s) => s.setCanvasTool);
  const paletteOpen = useUiStore((s) => s.paletteOpen);
  const setPaletteOpen = useUiStore((s) => s.setPaletteOpen);
  const togglePalette = useUiStore((s) => s.togglePalette);

  const loading = useVsmStore((s) => s.loading);
  const graphLoadSeq = useVsmStore((s) => s.graphLoadSeq);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const nodes = useVsmStore((s) => s.nodes);
  const edges = useVsmStore((s) => s.edges);
  const onNodesChange = useVsmStore((s) => s.onNodesChange);
  const onEdgesChange = useVsmStore((s) => s.onEdgesChange);
  const onConnect = useVsmStore((s) => s.onConnect);
  const onReconnect = useVsmStore((s) => s.onReconnect);
  const setSelectedNode = useVsmStore((s) => s.setSelectedNode);
  const setSelectedEdge = useVsmStore((s) => s.setSelectedEdge);
  const addNode = useVsmStore((s) => s.addNode);
  const spliceNodeOntoEdge = useVsmStore((s) => s.spliceNodeOntoEdge);
  const setHighlightedEdge = useVsmStore((s) => s.setHighlightedEdge);
  const deleteSelected = useVsmStore((s) => s.deleteSelected);
  const runAutoLayout = useVsmStore((s) => s.runAutoLayout);
  const undo = useVsmStore((s) => s.undo);
  const redo = useVsmStore((s) => s.redo);
  const recordDragHistory = useVsmStore((s) => s.recordDragHistory);

  const handleAutoLayout = useCallback(
    async (preset?: LayoutPreset) => {
      await runAutoLayout(preset);
      window.setTimeout(() => fitView({ padding: 0.14, duration: 300 }), 60);
    },
    [fitView, runAutoLayout],
  );

  const handleFitView = useCallback(() => {
    void fitView({ padding: 0.14, duration: 250 });
  }, [fitView]);

  // 整图加载完成后适配一次画布。这里不用 <ReactFlow fitView>：以空画布启动时它会一直排队，
  // 等用户放下第一个节点才触发，把画布放大到最大缩放并把节点居中。
  // 规则：仅当加载动作替换了整图、图非空且节点已测量时适配；空图与用户手动加节点不缩放。
  const handledLoadSeqRef = useRef(-1);
  const didInitialFitRef = useRef(false);
  useEffect(() => {
    if (didInitialFitRef.current || loading) return;
    if (graphLoadSeq === handledLoadSeqRef.current) return;
    if (nodes.length === 0) {
      handledLoadSeqRef.current = graphLoadSeq;
      return;
    }
    if (!nodesInitialized) return;
    handledLoadSeqRef.current = graphLoadSeq;
    didInitialFitRef.current = true;
    void fitView({ padding: 0.14 });
  }, [fitView, graphLoadSeq, loading, nodes.length, nodesInitialized]);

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

      const key = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && key === 'z') {
        e.preventDefault();
        if (e.shiftKey) {
          redo();
        } else {
          undo();
        }
      } else if ((e.ctrlKey || e.metaKey) && key === 'y') {
        e.preventDefault();
        redo();
      } else if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault();
        deleteSelected();
      } else if (!e.ctrlKey && !e.metaKey && !e.altKey) {
        if (e.shiftKey && key === 'l') {
          e.preventDefault();
          void handleAutoLayout();
        } else if (e.shiftKey && (e.code === 'Digit1' || e.key === '!')) {
          e.preventDefault();
          handleFitView();
        } else if (!e.shiftKey && key === 'v') {
          e.preventDefault();
          setCanvasTool('select');
        } else if (!e.shiftKey && key === 'h') {
          e.preventDefault();
          setCanvasTool('pan');
        } else if (!e.shiftKey && key === 'a') {
          e.preventDefault();
          togglePalette();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [undo, redo, deleteSelected, handleAutoLayout, handleFitView, setCanvasTool, togglePalette]);

  const onDragStartNode = useCallback((type: NodeType, e: React.DragEvent) => {
    draggingPaletteTypeRef.current = type;
    e.dataTransfer.setData('application/vsm-node-type', type);
    e.dataTransfer.effectAllowed = 'move';
  }, []);

  const onDragEndNode = useCallback(() => {
    draggingPaletteTypeRef.current = null;
    setHighlightedEdge(null);
  }, [setHighlightedEdge]);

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

  return (
    <div className="canvas-shell">
      <div
        className="canvas-viewport"
        ref={wrapperRef}
        id="vsm-canvas-capture"
        style={{ cursor: canvasTool === 'pan' ? 'grab' : 'default' }}
      >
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
          panOnDrag={canvasTool === 'pan' ? true : [1, 2]}
          selectionOnDrag={canvasTool === 'select'}
          selectionMode={SelectionMode.Partial}
          multiSelectionKeyCode="Shift"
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
          deleteKeyCode={null}
        >
          <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#cbd5e1" />
          {showMiniMap && (
            <MiniMap
              zoomable
              pannable
              nodeColor={(n) => {
                if (n.type === 'process' || n.type === 'assembly_process' || n.type === 'lead_process')
                  return '#2563eb';
                if (n.type === 'inventory') return '#d97706';
                if (n.type === 'fifo_lane') return '#0284c7';
                if (n.type === 'supermarket') return '#059669';
                if (n.type === 'control' || n.type === 'heijunka') return '#4f46e5';
                if (n.type === 'transport_node' || n.type === 'internal_transport') return '#475569';
                if (n.type === 'kaizen') return '#eab308';
                if (n.type === 'customer' || n.type === 'worker_pool') return '#0d9488';
                if (n.type === 'comment') return '#94a3b8';
                return '#7c3aed';
              }}
            />
          )}
        </ReactFlow>

        <CanvasContextMenu
          menu={contextMenu}
          onClose={() => setContextMenu(null)}
          onAutoLayout={(preset) => void handleAutoLayout(preset)}
          onFitView={handleFitView}
        />

        <KpiFloatingBar />
        <FloatingPalette onDragStartNode={onDragStartNode} onDragEndNode={onDragEndNode} />
        {!loading && currentAlternative && nodes.length === 0 && (
          <div className="empty-canvas-overlay">
            <div className="empty-canvas-card">
              <div className="empty-canvas-badge">
                <Layers size={20} />
              </div>
              <h3>从元素库拖入供应商、工序与客户</h3>
              <p>
                在左侧元素库拖拽节点到画布，或直接点击图标放置；拖放到已有物料连线上可自动插线连接。
              </p>
              <div className="empty-canvas-hints">
                {!paletteOpen && (
                  <button
                    type="button"
                    className="hdr-btn-primary"
                    onClick={() => setPaletteOpen(true)}
                  >
                    <Plus size={14} /> 打开元素库 (A)
                  </button>
                )}
                <span className="empty-canvas-keys">
                  <span className="rdx-kbd">A</span> 开关元素库 · <span className="rdx-kbd">T</span>{' '}
                  时间梯 · <span className="rdx-kbd">?</span> 快捷键
                </span>
              </div>
            </div>
          </div>
        )}
        <FloatingToolbar
          onAutoLayout={(preset) => void handleAutoLayout(preset)}
          onFitView={handleFitView}
          showMiniMap={showMiniMap}
          onToggleMiniMap={() => setShowMiniMap((v) => !v)}
        />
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
