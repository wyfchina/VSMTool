import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import * as Tooltip from '@radix-ui/react-tooltip';
import {
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Copy,
  Download,
  Eye,
  FileJson,
  FileSpreadsheet,
  FolderOpen,
  Image as ImageIcon,
  Redo2,
  Save,
  Smartphone,
  Star,
  Trash2,
  Undo2,
  Upload,
} from 'lucide-react';
import { api } from '../../api/client';
import { useUiStore } from '../../store/useUiStore';
import { useVsmStore } from '../../store/useVsmStore';
import type { EdgeRoutingMode } from '../../types/vsm';
import { EDGE_ROUTING_META } from '../../utils/edgeGeometry';
import { exportVsmToPng, exportVsmToSvg } from '../../utils/exportCanvas';
import type { ActiveTab } from './NavRail';

interface TopHeaderProps {
  activeTab: ActiveTab;
  onOpenProjects: () => void;
  onTriggerJsonImport: () => void;
  onTriggerExcelImport: () => void;
  onTriggerFieldImport: () => void;
}

export function TopHeader({
  activeTab,
  onOpenProjects,
  onTriggerJsonImport,
  onTriggerExcelImport,
  onTriggerFieldImport,
}: TopHeaderProps) {
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const selectAlternative = useVsmStore((s) => s.selectAlternative);
  const cloneCurrentAlternative = useVsmStore((s) => s.cloneCurrentAlternative);
  const deleteCurrentAlternative = useVsmStore((s) => s.deleteCurrentAlternative);
  const saveCurrentAlternative = useVsmStore((s) => s.saveCurrentAlternative);
  const undo = useVsmStore((s) => s.undo);
  const redo = useVsmStore((s) => s.redo);
  const past = useVsmStore((s) => s.past);
  const future = useVsmStore((s) => s.future);
  const dirty = useVsmStore((s) => s.dirty);
  const saving = useVsmStore((s) => s.saving);
  const nodes = useVsmStore((s) => s.nodes);
  const edges = useVsmStore((s) => s.edges);
  const kpis = useVsmStore((s) => s.kpis);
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
  const verificationChecklist = useVsmStore((s) => s.verificationChecklist);

  const openConfirm = useUiStore((s) => s.openConfirm);
  const openPrompt = useUiStore((s) => s.openPrompt);
  const openUnsavedGuard = useUiStore((s) => s.openUnsavedGuard);
  const fieldChecklistOpen = useUiStore((s) => s.fieldChecklistOpen);
  const toggleFieldChecklist = useUiStore((s) => s.toggleFieldChecklist);

  const currentProject = projects.find((p) => p.id === currentProjectId);

  const handleSelectAlt = async (altId: string) => {
    if (!currentAlternative || altId === currentAlternative.id) return;
    if (dirty) {
      const choice = await openUnsavedGuard({ actionLabel: '切换方案' });
      if (choice === 'cancel') return;
      if (choice === 'save') {
        await saveCurrentAlternative();
        if (useVsmStore.getState().dirty) return;
      }
    }
    await selectAlternative(altId);
  };

  const handleCloneAlt = async () => {
    if (!currentAlternative) return;
    const name = await openPrompt({
      title: '派生新方案',
      description: `基于「${currentAlternative.name}」复制出一个新方案场景：`,
      defaultValue: `${currentAlternative.name} - 改善版`,
      placeholder: '请输入方案名称',
      confirmLabel: '创建派生方案',
    });
    if (!name?.trim()) return;
    await cloneCurrentAlternative(name.trim());
  };

  const handleDeleteAlt = async () => {
    if (!currentAlternative) return;
    const confirmed = await openConfirm({
      title: '删除方案',
      description: `确认永久删除方案「${currentAlternative.name}」？删除后无法恢复。`,
      confirmLabel: '确认删除',
      destructive: true,
    });
    if (!confirmed) return;
    await deleteCurrentAlternative();
  };

  const canDiff =
    Boolean(currentProject && currentProject.alternatives.length > 1 && !currentAlternative?.is_main);
  const hasSim = Boolean(currentSimulation);
  const hasActiveViewOption =
    showNodeParamTable || (canDiff && showParamDiff) || (hasSim && showSimOverlay);

  return (
    <header className="top-header">
      {/* 左侧面包屑：项目 › 方案 */}
      <div className="header-breadcrumbs">
        <button
          type="button"
          className="crumb-proj-btn pm-open-trigger"
          onClick={onOpenProjects}
          title="打开项目管理器"
        >
          <FolderOpen size={14} />
          <span>{currentProject ? currentProject.name : '打开项目'}</span>
        </button>

        {currentProject && currentAlternative && (
          <>
            <ChevronRight size={14} className="crumb-sep" />
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button type="button" className="crumb-alt-btn" title="切换或管理方案">
                  <span>{currentAlternative.name}</span>
                  <ChevronDown size={14} />
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content className="rdx-menu" align="start" sideOffset={6}>
                  <DropdownMenu.Label className="rdx-menu-label">切换方案</DropdownMenu.Label>
                  {currentProject.alternatives.map((alt) => (
                    <DropdownMenu.Item
                      key={alt.id}
                      className="rdx-menu-item"
                      onSelect={() => void handleSelectAlt(alt.id)}
                    >
                      {alt.is_main ? (
                        <Star size={14} color="#2563eb" fill="#2563eb" />
                      ) : (
                        <span style={{ width: 14, display: 'inline-block' }} />
                      )}
                      <span style={{ flex: 1 }}>{alt.name}</span>
                      {alt.id === currentAlternative.id && <Check size={14} color="#2563eb" />}
                    </DropdownMenu.Item>
                  ))}
                  <DropdownMenu.Separator className="rdx-menu-sep" />
                  <DropdownMenu.Item className="rdx-menu-item" onSelect={() => void handleCloneAlt()}>
                    <Copy size={14} />
                    <span>基于当前方案派生…</span>
                  </DropdownMenu.Item>
                  {currentProject.alternatives.length > 1 && (
                    <DropdownMenu.Item
                      className="rdx-menu-item is-danger"
                      onSelect={() => void handleDeleteAlt()}
                    >
                      <Trash2 size={14} />
                      <span>删除当前方案</span>
                    </DropdownMenu.Item>
                  )}
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>

            {currentAlternative.is_main && <span className="main-badge">主基线</span>}
          </>
        )}
      </div>

      {/* 右侧操作区 */}
      <div className="header-actions">
        <div className="save-state">
          <span
            className={`save-dot ${saving ? 'is-saving' : dirty ? 'is-dirty' : ''}`}
            aria-hidden="true"
          />
          <span>{saving ? '保存中…' : dirty ? '未保存修改' : '已保存'}</span>
        </div>

        <Tooltip.Root>
          <Tooltip.Trigger asChild>
            <button
              type="button"
              className="hdr-icon-btn"
              onClick={undo}
              disabled={past.length === 0}
              aria-label="撤销"
            >
              <Undo2 size={16} />
            </button>
          </Tooltip.Trigger>
          <Tooltip.Portal>
            <Tooltip.Content className="rdx-tooltip" sideOffset={6}>
              撤销 (Ctrl+Z)
              <Tooltip.Arrow fill="#0f172a" />
            </Tooltip.Content>
          </Tooltip.Portal>
        </Tooltip.Root>

        <Tooltip.Root>
          <Tooltip.Trigger asChild>
            <button
              type="button"
              className="hdr-icon-btn"
              onClick={redo}
              disabled={future.length === 0}
              aria-label="重做"
            >
              <Redo2 size={16} />
            </button>
          </Tooltip.Trigger>
          <Tooltip.Portal>
            <Tooltip.Content className="rdx-tooltip" sideOffset={6}>
              重做 (Ctrl+Y)
              <Tooltip.Arrow fill="#0f172a" />
            </Tooltip.Content>
          </Tooltip.Portal>
        </Tooltip.Root>

        <div className="hdr-divider" />

        {activeTab === 'canvas' && (
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                className={`hdr-btn ${hasActiveViewOption ? 'is-active-soft' : ''}`}
              >
                <Eye size={14} />
                <span>视图</span>
                <ChevronDown size={13} />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="rdx-menu" align="end" sideOffset={6}>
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
                <DropdownMenu.Label className="rdx-menu-label">连线走线方式</DropdownMenu.Label>
                {(Object.entries(EDGE_ROUTING_META) as Array<[EdgeRoutingMode, (typeof EDGE_ROUTING_META)[EdgeRoutingMode]]>).map(
                  ([mode, meta]) => (
                    <DropdownMenu.Item
                      key={mode}
                      className="rdx-menu-item"
                      onSelect={() => setEdgeRouting(mode)}
                    >
                      <span style={{ width: 14, display: 'inline-flex', alignItems: 'center' }}>
                        {edgeRouting === mode ? <Check size={12} color="#2563eb" /> : null}
                      </span>
                      <span>{meta.label}</span>
                    </DropdownMenu.Item>
                  ),
                )}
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
        )}

        {currentAlternative && (
          <button
            type="button"
            className={`hdr-btn ${fieldChecklistOpen ? 'is-active-soft' : ''}`}
            onClick={toggleFieldChecklist}
            title="打开现场待核实清单与补录表导出"
          >
            <ClipboardCheck size={14} />
            <span>
              待核实
              {verificationChecklist && verificationChecklist.total_items > 0
                ? ` (${verificationChecklist.total_items})`
                : ''}
            </span>
          </button>
        )}

        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button type="button" className="hdr-btn">
              <Download size={14} />
              <span>导入 / 导出</span>
              <ChevronDown size={13} />
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content className="rdx-menu" align="end" sideOffset={6}>
              {currentAlternative && (
                <>
                  <DropdownMenu.Label className="rdx-menu-label">导出</DropdownMenu.Label>
                  <DropdownMenu.Item asChild className="rdx-menu-item">
                    <a href={api.exportExcelUrl(currentAlternative.id)}>
                      <FileSpreadsheet size={14} />
                      <span>Excel 参数与 KPI</span>
                    </a>
                  </DropdownMenu.Item>
                  <DropdownMenu.Item asChild className="rdx-menu-item">
                    <a href={api.exportVerificationXlsxUrl(currentAlternative.id)}>
                      <ClipboardCheck size={14} />
                      <span>导出待核实补录表 (.xlsx)</span>
                    </a>
                  </DropdownMenu.Item>
                  <DropdownMenu.Item asChild className="rdx-menu-item">
                    <a href={api.exportJsonUrl(currentAlternative.id)}>
                      <FileJson size={14} />
                      <span>导出方案 JSON</span>
                    </a>
                  </DropdownMenu.Item>
                  <DropdownMenu.Item
                    className="rdx-menu-item"
                    onSelect={() =>
                      exportVsmToPng(
                        nodes,
                        edges,
                        kpis,
                        currentAlternative.name || 'vsm',
                        showNodeParamTable,
                        edgeRouting,
                        infoEdgeRouting,
                      )
                    }
                  >
                    <ImageIcon size={14} />
                    <span>导出高清 PNG</span>
                  </DropdownMenu.Item>
                  <DropdownMenu.Item
                    className="rdx-menu-item"
                    onSelect={() =>
                      exportVsmToSvg(
                        nodes,
                        edges,
                        kpis,
                        currentAlternative.name || 'vsm',
                        showNodeParamTable,
                        edgeRouting,
                        infoEdgeRouting,
                      )
                    }
                  >
                    <Download size={14} />
                    <span>导出矢量 SVG</span>
                  </DropdownMenu.Item>
                  <DropdownMenu.Separator className="rdx-menu-sep" />
                  <DropdownMenu.Label className="rdx-menu-label">导入</DropdownMenu.Label>
                  <DropdownMenu.Item className="rdx-menu-item" onSelect={onTriggerExcelImport}>
                    <Upload size={14} />
                    <span>从 Excel 更新参数</span>
                  </DropdownMenu.Item>
                  <DropdownMenu.Item className="rdx-menu-item" onSelect={onTriggerJsonImport}>
                    <Upload size={14} />
                    <span>导入方案 JSON</span>
                  </DropdownMenu.Item>
                </>
              )}
              <DropdownMenu.Item className="rdx-menu-item" onSelect={onTriggerFieldImport}>
                <Smartphone size={14} />
                <span>导入现场采集包 (.vsmfield.zip)</span>
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>

        <button
          type="button"
          className="hdr-btn-primary"
          onClick={() => void saveCurrentAlternative()}
          disabled={saving || !currentAlternative}
        >
          <Save size={14} />
          <span>{saving ? '保存中…' : '保存'}</span>
        </button>
      </div>
    </header>
  );
}
