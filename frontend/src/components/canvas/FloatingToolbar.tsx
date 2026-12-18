import type { ReactNode } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import * as Tooltip from '@radix-ui/react-tooltip';
import { useReactFlow, useViewport } from '@xyflow/react';
import {
  AlignCenterHorizontal,
  Check,
  Eye,
  GitBranch,
  Hand,
  LayoutGrid,
  Maximize2,
  Minus,
  MousePointer2,
  Plus,
  Redo2,
  Trash2,
  Undo2,
} from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';
import type { EdgeRoutingMode, LayoutPreset } from '../../types/vsm';
import { EDGE_ROUTING_META } from '../../utils/edgeGeometry';
import { LAYOUT_PRESET_META } from '../../utils/layout';

interface FloatingToolbarProps {
  onAutoLayout: (preset?: LayoutPreset) => void;
  onFitView: () => void;
  showMiniMap: boolean;
  onToggleMiniMap: () => void;
}

function ToolIconBtn({
  tip,
  active = false,
  danger = false,
  disabled = false,
  onClick,
  children,
}: {
  tip: string;
  active?: boolean;
  danger?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <button
          type="button"
          className={`ft-btn ${active ? 'is-on' : ''} ${danger ? 'is-danger' : ''}`}
          disabled={disabled}
          onClick={onClick}
          aria-label={tip}
        >
          {children}
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content className="rdx-tooltip" side="top" sideOffset={8}>
          {tip}
          <Tooltip.Arrow fill="#0f172a" />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

export function FloatingToolbar({
  onAutoLayout,
  onFitView,
  showMiniMap,
  onToggleMiniMap,
}: FloatingToolbarProps) {
  const { zoomIn, zoomOut, zoomTo } = useReactFlow();
  const { zoom } = useViewport();

  const canvasTool = useUiStore((s) => s.canvasTool);
  const setCanvasTool = useUiStore((s) => s.setCanvasTool);
  const paletteOpen = useUiStore((s) => s.paletteOpen);
  const togglePalette = useUiStore((s) => s.togglePalette);
  const pushToast = useUiStore((s) => s.pushToast);

  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const selectedNodeId = useVsmStore((s) => s.selectedNodeId);
  const selectedEdgeId = useVsmStore((s) => s.selectedEdgeId);
  const deleteSelected = useVsmStore((s) => s.deleteSelected);
  const alignSelectedNodesHorizontally = useVsmStore((s) => s.alignSelectedNodesHorizontally);
  const undo = useVsmStore((s) => s.undo);
  const redo = useVsmStore((s) => s.redo);
  const past = useVsmStore((s) => s.past);
  const future = useVsmStore((s) => s.future);
  const showNodeParamTable = useVsmStore((s) => s.showNodeParamTable);
  const setShowNodeParamTable = useVsmStore((s) => s.setShowNodeParamTable);
  const showParamDiff = useVsmStore((s) => s.showParamDiff);
  const setShowParamDiff = useVsmStore((s) => s.setShowParamDiff);
  const currentSimulation = useVsmStore((s) => s.currentSimulation);
  const showSimOverlay = useVsmStore((s) => s.showSimOverlay);
  const setShowSimOverlay = useVsmStore((s) => s.setShowSimOverlay);
  const edgeRouting = useVsmStore((s) => s.edgeRouting);
  const setEdgeRouting = useVsmStore((s) => s.setEdgeRouting);
  const infoEdgeRouting = useVsmStore((s) => s.infoEdgeRouting);
  const setInfoEdgeRouting = useVsmStore((s) => s.setInfoEdgeRouting);
  const layoutPreset = useVsmStore((s) => s.layoutPreset);

  const currentProject = projects.find((p) => p.id === currentProjectId);
  const canDiff = Boolean(
    currentProject && currentProject.alternatives.length > 1 && !currentAlternative?.is_main,
  );
  const hasSim = Boolean(currentSimulation);
  const hasViewActive =
    showNodeParamTable || (canDiff && showParamDiff) || (hasSim && showSimOverlay);

  const handleAlign = () => {
    const ok = alignSelectedNodesHorizontally();
    if (!ok) {
      pushToast('请先框选或按住 Shift 多选至少 2 个节点后再水平对齐', 'info');
    }
  };

  return (
    <div className="floating-toolbar" role="toolbar" aria-label="画布工具条">
      <ToolIconBtn
        tip="选择与框选 (V)"
        active={canvasTool === 'select'}
        onClick={() => setCanvasTool('select')}
      >
        <MousePointer2 size={16} />
      </ToolIconBtn>
      <ToolIconBtn
        tip="平移画布 (H)"
        active={canvasTool === 'pan'}
        onClick={() => setCanvasTool('pan')}
      >
        <Hand size={16} />
      </ToolIconBtn>
      <ToolIconBtn
        tip="展开 / 收起元素库 (A)"
        active={paletteOpen}
        onClick={togglePalette}
      >
        <Plus size={16} />
      </ToolIconBtn>

      <div className="ft-sep" />

      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button
            type="button"
            className="ft-btn"
            title={`自动排版：${LAYOUT_PRESET_META[layoutPreset].shortLabel} (Shift+L)`}
            aria-label="自动排版方式"
          >
            <LayoutGrid size={16} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="rdx-menu" side="top" align="center" sideOffset={8}>
            <DropdownMenu.Label className="rdx-menu-label">自动排版方式 (Shift+L)</DropdownMenu.Label>
            {(Object.entries(LAYOUT_PRESET_META) as Array<[LayoutPreset, (typeof LAYOUT_PRESET_META)[LayoutPreset]]>).map(
              ([key, meta]) => (
                <DropdownMenu.Item
                  key={key}
                  className="rdx-menu-item"
                  onSelect={() => onAutoLayout(key)}
                  title={meta.description}
                >
                  <span style={{ width: 14, display: 'inline-flex', alignItems: 'center' }}>
                    {layoutPreset === key ? <Check size={13} color="#2563eb" /> : null}
                  </span>
                  <span style={{ flex: 1 }}>{meta.label}</span>
                  <span style={{ fontSize: 11, color: '#64748b', marginLeft: 8 }}>
                    {EDGE_ROUTING_META[meta.recommendedRouting].shortLabel}
                  </span>
                </DropdownMenu.Item>
              ),
            )}
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>

      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button
            type="button"
            className="ft-btn"
            title={`连线样式：${EDGE_ROUTING_META[edgeRouting].shortLabel}`}
            aria-label="画布连线样式"
          >
            <GitBranch size={16} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="rdx-menu" side="top" align="center" sideOffset={8}>
            <DropdownMenu.Label className="rdx-menu-label">连线走线方式</DropdownMenu.Label>
            {(Object.entries(EDGE_ROUTING_META) as Array<[EdgeRoutingMode, (typeof EDGE_ROUTING_META)[EdgeRoutingMode]]>).map(
              ([mode, meta]) => (
                <DropdownMenu.Item
                  key={mode}
                  className="rdx-menu-item"
                  onSelect={() => setEdgeRouting(mode)}
                  title={meta.hint}
                >
                  <span style={{ width: 14, display: 'inline-flex', alignItems: 'center' }}>
                    {edgeRouting === mode ? <Check size={13} color="#2563eb" /> : null}
                  </span>
                  <span style={{ flex: 1 }}>{meta.label}</span>
                </DropdownMenu.Item>
              ),
            )}
            <DropdownMenu.Separator className="rdx-menu-sep" />
            <DropdownMenu.CheckboxItem
              className="rdx-menu-check"
              checked={infoEdgeRouting === 'straight'}
              onCheckedChange={(checked) => setInfoEdgeRouting(checked ? 'straight' : 'follow')}
            >
              <span className="rdx-check-box">
                <DropdownMenu.ItemIndicator>
                  <Check size={12} strokeWidth={2.5} />
                </DropdownMenu.ItemIndicator>
              </span>
              <span>信息流保持直线/闪电</span>
            </DropdownMenu.CheckboxItem>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>

      <ToolIconBtn tip="选中节点水平对齐" onClick={handleAlign}>
        <AlignCenterHorizontal size={16} />
      </ToolIconBtn>

      <div className="ft-sep" />

      <ToolIconBtn tip="缩小" onClick={() => void zoomOut({ duration: 150 })}>
        <Minus size={16} />
      </ToolIconBtn>
      <button
        type="button"
        className="ft-zoom-btn"
        onClick={() => void zoomTo(1, { duration: 180 })}
        title="点击重置缩放至 100%"
      >
        {Math.round(zoom * 100)}%
      </button>
      <ToolIconBtn tip="放大" onClick={() => void zoomIn({ duration: 150 })}>
        <Plus size={16} />
      </ToolIconBtn>
      <ToolIconBtn tip="适应画布 (Shift+1)" onClick={onFitView}>
        <Maximize2 size={16} />
      </ToolIconBtn>

      <div className="ft-sep" />

      <ToolIconBtn tip="撤销 (Ctrl+Z)" disabled={past.length === 0} onClick={undo}>
        <Undo2 size={16} />
      </ToolIconBtn>
      <ToolIconBtn tip="重做 (Ctrl+Y)" disabled={future.length === 0} onClick={redo}>
        <Redo2 size={16} />
      </ToolIconBtn>

      {(selectedNodeId || selectedEdgeId) && (
        <ToolIconBtn tip="删除选中元素 (Delete)" danger onClick={deleteSelected}>
          <Trash2 size={16} />
        </ToolIconBtn>
      )}

      <div className="ft-sep" />

      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button
            type="button"
            className={`ft-btn ${hasViewActive ? 'is-on' : ''}`}
            title="视图开关：参数明细 / 差异高亮 / 仿真徽章 / 缩略图"
            aria-label="画布视图选项"
          >
            <Eye size={16} />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="rdx-menu" side="top" align="end" sideOffset={8}>
            <DropdownMenu.Label className="rdx-menu-label">画布叠加显示</DropdownMenu.Label>
            <DropdownMenu.CheckboxItem
              className="rdx-menu-check"
              checked={showNodeParamTable}
              onCheckedChange={(checked) => setShowNodeParamTable(Boolean(checked))}
            >
              <span className="rdx-check-box">
                <DropdownMenu.ItemIndicator>
                  <Check size={12} strokeWidth={2.5} />
                </DropdownMenu.ItemIndicator>
              </span>
              <span>参数明细表</span>
            </DropdownMenu.CheckboxItem>
            <DropdownMenu.CheckboxItem
              className="rdx-menu-check"
              checked={canDiff && showParamDiff}
              disabled={!canDiff}
              onCheckedChange={(checked) => setShowParamDiff(Boolean(checked))}
            >
              <span className="rdx-check-box">
                <DropdownMenu.ItemIndicator>
                  <Check size={12} strokeWidth={2.5} />
                </DropdownMenu.ItemIndicator>
              </span>
              <span>方案差异高亮</span>
            </DropdownMenu.CheckboxItem>
            <DropdownMenu.CheckboxItem
              className="rdx-menu-check"
              checked={hasSim && showSimOverlay}
              disabled={!hasSim}
              onCheckedChange={(checked) => setShowSimOverlay(Boolean(checked))}
            >
              <span className="rdx-check-box">
                <DropdownMenu.ItemIndicator>
                  <Check size={12} strokeWidth={2.5} />
                </DropdownMenu.ItemIndicator>
              </span>
              <span>仿真结果徽章</span>
            </DropdownMenu.CheckboxItem>
            <DropdownMenu.Separator className="rdx-menu-sep" />
            <DropdownMenu.CheckboxItem
              className="rdx-menu-check"
              checked={showMiniMap}
              onCheckedChange={onToggleMiniMap}
            >
              <span className="rdx-check-box">
                <DropdownMenu.ItemIndicator>
                  <Check size={12} strokeWidth={2.5} />
                </DropdownMenu.ItemIndicator>
              </span>
              <span>显示缩略图 (MiniMap)</span>
            </DropdownMenu.CheckboxItem>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </div>
  );
}
